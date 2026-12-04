"""职业夜校实训课负反馈召回标准库 ThreadingHTTPServer HTTP API 服务。"""

from __future__ import annotations

import json
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

from nighttutor.pipeline import (
    NightCoursePipelineConflictError,
    NightCoursePipelineStaleReceiptError,
    CourseSlatePipeline,
)

NGT_ROUTES: Tuple[Dict[str, str], ...] = (
    {"method": "GET", "path": "/healthz", "summary": "服务健康检查与四维世代快照"},
    {"method": "GET", "path": "/routes", "summary": "列出全部已注册 HTTP 路由"},
    {"method": "GET", "path": "/api/v1/editions", "summary": "查询词典、目录、限制与遥测世代"},
    {"method": "GET", "path": "/api/v1/courses", "summary": "按查询参数执行职业夜校实训课负反馈召回"},
    {"method": "POST", "path": "/api/v1/courses", "summary": "按 JSON 请求体执行职业夜校实训课负反馈召回"},
    {"method": "GET|POST", "path": "/api/v1/protection/compare", "summary": "用同一选课请求返回保护期前/后两份课表对比"},
    {"method": "GET", "path": "/api/v1/lexicon", "summary": "列出当前词典规则"},
    {"method": "POST", "path": "/api/v1/lexicon", "summary": "新增或更新词典规则并推进世代"},
    {"method": "GET", "path": "/api/v1/catalog", "summary": "列出在线主目录记录"},
    {"method": "POST", "path": "/api/v1/catalog/stage", "summary": "暂存目录变更批次并隔离坏行"},
    {"method": "POST", "path": "/api/v1/catalog/publish", "summary": "按乐观锁签发暂存批次"},
    {"method": "POST", "path": "/api/v1/catalog/restore", "summary": "按乐观锁回滚至历史目录世代"},
    {"method": "POST", "path": "/api/v1/restrictions", "summary": "设置或解除禁售/停权约束"},
    {"method": "POST", "path": "/api/v1/grants", "summary": "更新或撤销会话/文档访问授权"},
    {"method": "POST", "path": "/api/v1/telemetry", "summary": "写入双时点遥测或实验指标读数"},
    {"method": "GET", "path": "/api/v1/experiment/state", "summary": "查询原实验分流状态、状态纪元与护栏配置"},
    {"method": "POST", "path": "/api/v1/experiment/guardrail/evaluate", "summary": "按到达口径评估 SRM 与试验组退选护栏（可选择落熔断）"},
    {"method": "POST", "path": "/api/v1/experiment/reset", "summary": "复位实验熔断并执行新课保护期复位评估（旧回执失效）"},
    {"method": "POST", "path": "/api/v1/protection/evaluate", "summary": "评估新课保护期窗口、风险压制与复位样本盘点"},
    {"method": "POST", "path": "/api/v1/protection/reset", "summary": "复位熔断并返回保护期空样本评估（/api/v1/breaker/reset 别名）"},
    {"method": "POST", "path": "/api/v1/breaker/trip", "summary": "手工触发保护熔断"},
    {"method": "POST", "path": "/api/v1/breaker/reset", "summary": "重置保护熔断开关并执行保护期复位评估"},
    {"method": "GET", "path": "/api/v1/receipts/<receipt_id>", "summary": "核验历史回执是否仍与在线世代/状态纪元一致"},
    {"method": "POST", "path": "/api/v1/receipts/<receipt_id>/feedback", "summary": "提交绑定回执的业务反馈（陈旧回执返回 409）"},
)


def _ngt_truthy(value: Optional[str]) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on", "y"}


def _ngt_wants_protection_compare(body: Dict[str, Any], qs: Dict[str, List[str]]) -> bool:
    """同一请求查看保护前后课表的开关：兼容多种参数命名。"""
    if bool(body.get("protection_compare", body.get("compare_protection", False))):
        return True
    compare_mode = str(body.get("compare", body.get("view", "")) or "").strip().lower()
    if compare_mode in {"protection", "protection_compare", "before_after", "protect", "protection_before_after"}:
        return True
    q_flag = qs.get("protection_compare", qs.get("compare_protection", [""]))[0]
    if _ngt_truthy(q_flag):
        return True
    q_mode = qs.get("compare", qs.get("view", [""]))[0].strip().lower()
    return q_mode in {"protection", "protection_compare", "before_after", "protect", "protection_before_after"}


def _ngt_guardrail_overrides(body: Dict[str, Any]) -> Dict[str, Any]:
    overrides: Dict[str, Any] = {}
    nested = body.get("guardrail")
    if isinstance(nested, dict):
        for key in (
            "srm_chi2_threshold",
            "chi2_threshold",
            "treatment_dropoff_rate_limit",
            "dropoff_rate_limit",
            "ngt_dropoff_limit",
            "min_arm_exposures",
        ):
            if key in nested and nested[key] is not None:
                overrides[key] = nested[key]
    for body_key, out_key in (
        ("srm_chi2_threshold", "srm_chi2_threshold"),
        ("chi2_threshold", "srm_chi2_threshold"),
        ("dropoff_rate_limit", "treatment_dropoff_rate_limit"),
        ("treatment_dropoff_rate_limit", "treatment_dropoff_rate_limit"),
        ("min_arm_exposures", "min_arm_exposures"),
    ):
        if body.get(body_key) is not None:
            overrides[out_key] = body[body_key]
    return overrides


class NightCourseHttpServer(ThreadingHTTPServer):
    """持有职业夜校实训课负反馈召回管道实例的多线程标准库 HTTP 服务器。"""

    allow_reuse_address = True

    def __init__(self, server_address: Tuple[str, int], pipeline: CourseSlatePipeline) -> None:
        self.ngt_pipeline = pipeline
        super().__init__(server_address, NightCourseRequestHandler)


class NightCourseRequestHandler(BaseHTTPRequestHandler):
    """处理职业夜校实训课负反馈召回全部 JSON HTTP 请求并统一映射业务状态码。"""

    server_version = "nighttutor-stdlib/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_ngt_json(self, status: int, body: Dict[str, Any]) -> None:
        raw = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Service-Package", "nighttutor")
        self.end_headers()
        self.wfile.write(raw)

    def _read_ngt_body(self) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0").strip()
        try:
            size = int(raw_len)
        except ValueError as exc:
            raise ValueError("NGT_INVALID_CONTENT_LENGTH") from exc
        if size <= 0:
            return {}
        if size > 1_048_576:
            raise ValueError("NGT_PAYLOAD_TOO_LARGE")
        blob = self.rfile.read(size)
        try:
            parsed = json.loads(blob.decode("utf-8"))
        except Exception as exc:
            raise ValueError("NGT_INVALID_JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("NGT_BODY_MUST_BE_OBJECT")
        return parsed

    @property
    def _pipe(self) -> CourseSlatePipeline:
        return self.server.ngt_pipeline  # type: ignore[attr-defined]

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        if route == "/api/v1/protection/compare":
            # 同一选课请求的保护前后对比入口：复用 /api/v1/courses 并强制开启对比视图。
            route = "/api/v1/courses"
            qs.setdefault("protection_compare", ["1"])

        if route == "/healthz":
            status = self._pipe.read_ngt_status()
            status["status"] = "ok"
            self._send_ngt_json(HTTPStatus.OK, status)
            return

        if route == "/routes":
            self._send_ngt_json(
                HTTPStatus.OK,
                {"service": "nighttutor", "routes": list(NGT_ROUTES)},
            )
            return

        if route == "/api/v1/editions":
            status = self._pipe.read_ngt_status()
            self._send_ngt_json(
                HTTPStatus.OK,
                {
                    "service": "nighttutor",
                    "editions": status["editions"],
                    "active_schema": status["active_schema"],
                    "breaker_tripped": status["breaker_tripped"],
                    "experiment": status["experiment"],
                },
            )
            return

        if route == "/api/v1/lexicon":
            self._send_ngt_json(
                HTTPStatus.OK,
                {"rules": self._pipe.list_ngt_lexicon_rules()},
            )
            return

        if route == "/api/v1/catalog":
            self._send_ngt_json(
                HTTPStatus.OK,
                {"courses": self._pipe.list_ngt_catalog_items()},
            )
            return

        if route == "/api/v1/courses":
            q_text = qs.get("q", qs.get("query", [""]))[0]
            at = qs.get("at", ["2026-12-02T10:00:00Z"])[0] or "2026-12-02T10:00:00Z"
            zone = qs.get("zone", qs.get("skill_track", [""]))[0]
            user_id = qs.get("user_id", [""])[0] or None
            subject_id = qs.get("subject_id", [""])[0]
            layer = qs.get("layer", [""])[0]
            try:
                limit = max(1, min(20, int(qs.get("limit", ["5"])[0])))
            except ValueError:
                limit = 5
            compare_flag = _ngt_wants_protection_compare({}, qs)
            overrides: Dict[str, Any] = {}
            for q_key, out_key in (
                ("srm_chi2_threshold", "srm_chi2_threshold"),
                ("chi2_threshold", "srm_chi2_threshold"),
                ("dropoff_rate_limit", "treatment_dropoff_rate_limit"),
                ("treatment_dropoff_rate_limit", "treatment_dropoff_rate_limit"),
                ("min_arm_exposures", "min_arm_exposures"),
            ):
                q_val = qs.get(q_key, [""])[0]
                if q_val:
                    try:
                        overrides[out_key] = int(q_val) if out_key == "min_arm_exposures" else float(q_val)
                    except ValueError:
                        pass
            result = self._pipe.execute_ngt_query(
                query_text=q_text,
                at=at,
                zone=zone,
                limit=limit,
                user_id=user_id,
                subject_id=subject_id,
                layer=layer,
                protection_compare=compare_flag,
                guardrail_overrides=overrides or None,
            )
            self._send_ngt_json(HTTPStatus.OK, result)
            return

        if route == "/api/v1/experiment/state":
            self._send_ngt_json(HTTPStatus.OK, self._pipe.read_ngt_experiment_state())
            return

        if route == "/api/v1/protection/evaluate":
            at = qs.get("at", ["2026-12-02T10:00:00Z"])[0] or "2026-12-02T10:00:00Z"
            user_id = qs.get("user_id", [""])[0] or None
            self._send_ngt_json(HTTPStatus.OK, self._pipe.evaluate_ngt_protection(at, user_id))
            return

        if route.startswith("/api/v1/receipts/"):
            rid = urllib.parse.unquote(route[len("/api/v1/receipts/"):])
            if "/" not in rid and rid:
                chk = self._pipe.verify_ngt_receipt(rid)
                code = HTTPStatus.OK if chk["valid"] else HTTPStatus.CONFLICT
                if chk["reason_code"] == "NGT_RECEIPT_NOT_FOUND":
                    code = HTTPStatus.NOT_FOUND
                self._send_ngt_json(code, chk)
                return

        self._send_ngt_json(
            HTTPStatus.NOT_FOUND,
            {"error": "NGT_ROUTE_NOT_FOUND", "path": route},
        )

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path.rstrip("/") or "/"
        try:
            body = self._read_ngt_body()
        except ValueError as exc:
            self._send_ngt_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        at = str(body.get("at", "2026-12-02T10:00:00Z"))
        try:
            if route == "/api/v1/protection/compare":
                # 同一选课请求的保护前后对比入口：复用 /api/v1/courses 并强制开启对比视图。
                route = "/api/v1/courses"
                body["protection_compare"] = True
            if route == "/api/v1/courses":
                hist_raw = body.get("history")
                hist_list: Optional[List[str]] = [str(x) for x in hist_raw] if isinstance(hist_raw, list) else None
                res = self._pipe.execute_ngt_query(
                    query_text=str(body.get("query", body.get("text", ""))),
                    at=at,
                    zone=str(body.get("zone", body.get("skill_track", ""))),
                    limit=max(1, min(20, int(body.get("limit", 5)))),
                    user_id=str(body["user_id"]) if body.get("user_id") else None,
                    subject_id=str(body.get("subject_id", "")),
                    layer=str(body.get("layer", "")),
                    history=hist_list,
                    protection_compare=_ngt_wants_protection_compare(body, {}),
                    guardrail_overrides=_ngt_guardrail_overrides(body) or None,
                )
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/experiment/guardrail/evaluate":
                res = self._pipe.evaluate_ngt_guardrail(
                    at=at,
                    overrides=_ngt_guardrail_overrides(body) or None,
                    apply=bool(body.get("apply", False)),
                )
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/protection/evaluate":
                res = self._pipe.evaluate_ngt_protection(
                    at=at,
                    user_id=str(body["user_id"]) if body.get("user_id") else None,
                )
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route in ("/api/v1/experiment/reset", "/api/v1/protection/reset"):
                res = self._pipe.reset_ngt_breaker(at=at)
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/lexicon":
                res = self._pipe.upsert_ngt_lexicon_rule(body, at=at)
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/catalog/stage":
                rows = body.get("rows", [])
                if not isinstance(rows, list):
                    raise ValueError("NGT_ROWS_MUST_BE_LIST")
                res = self._pipe.stage_ngt_catalog_batch(
                    batch_id=str(body.get("batch_id", "")),
                    rows=rows,
                    at=at,
                )
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/catalog/publish":
                res = self._pipe.publish_ngt_catalog_batch(
                    batch_id=str(body.get("batch_id", "")),
                    expected_generation=int(body.get("expected_generation", 0)),
                    at=at,
                )
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/catalog/restore":
                res = self._pipe.restore_ngt_catalog_generation(
                    target_generation=int(body.get("target_generation", 0)),
                    expected_generation=int(body.get("expected_generation", 0)),
                    at=at,
                )
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/restrictions":
                res = self._pipe.set_ngt_restriction(body, at=at)
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/grants":
                res = self._pipe.upsert_ngt_grant(body, at=at)
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/telemetry":
                res = self._pipe.ingest_ngt_telemetry(body, at=at)
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/breaker/trip":
                res = self._pipe.trip_ngt_breaker(str(body.get("reason", "NGT_MANUAL_TRIP")), at=at)
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route == "/api/v1/breaker/reset":
                res = self._pipe.reset_ngt_breaker(at=at)
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            if route.startswith("/api/v1/receipts/") and route.endswith("/feedback"):
                rid = urllib.parse.unquote(route[len("/api/v1/receipts/"):-len("/feedback")])
                res = self._pipe.submit_ngt_feedback(
                    receipt_id=rid,
                    note=str(body.get("note", "verified")),
                    at=at,
                )
                self._send_ngt_json(HTTPStatus.OK, res)
                return

            self._send_ngt_json(
                HTTPStatus.NOT_FOUND,
                {"error": "NGT_ROUTE_NOT_FOUND", "path": route},
            )
        except NightCoursePipelineConflictError as exc:
            self._send_ngt_json(HTTPStatus.CONFLICT, {"error": str(exc), "conflict": True})
        except NightCoursePipelineStaleReceiptError as exc:
            self._send_ngt_json(
                HTTPStatus.CONFLICT,
                {
                    "error": "NGT_STALE_RECEIPT",
                    "check": exc.ngt_check.serialize_ngt_check(),
                },
            )
        except (ValueError, KeyError, TypeError) as exc:
            self._send_ngt_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})


def create_ngt_http_server(host: str, port: int, pipeline: CourseSlatePipeline) -> NightCourseHttpServer:
    """构造可立即 serve_forever 或由测试线程托管的 HTTP 服务器实例。"""
    return NightCourseHttpServer((host, int(port)), pipeline)

"""职业夜校实训课负反馈召回结构化命令行接口（供本地调试与终端演示）。"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from nighttutor.db_store import NightSchoolLedger, resolve_ngt_db_path
from nighttutor.http_app import create_ngt_http_server
from nighttutor.pipeline import (
    NightCoursePipelineConflictError,
    NightCoursePipelineStaleReceiptError,
    CourseSlatePipeline,
)
from nighttutor.seed_loader import load_ngt_baseline_seed, load_ngt_dirty_bundle


def _print_ngt_json(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _open_ngt_runtime(db_arg: Optional[str], auto_seed: bool = True) -> tuple[NightSchoolLedger, CourseSlatePipeline]:
    db_path = resolve_ngt_db_path(db_arg)
    store = NightSchoolLedger(db_path)
    if auto_seed:
        load_ngt_baseline_seed(store.connection, force=False)
    return store, CourseSlatePipeline(store)


def build_ngt_parser() -> argparse.ArgumentParser:
    """构建职业夜校实训课负反馈召回子命令解析器。"""
    parser = argparse.ArgumentParser(
        prog="nighttutor",
        description="职业夜校实训课负反馈召回 — 面向成人夜校教务排课运营的纯标准库后端工具",
    )
    parser.add_argument("--db", default=None, help="SQLite 数据库路径（默认读取 NIGHTTUTOR_DB_PATH）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-db", help="初始化 SQLite WAL 表结构并装载基线样例数据")
    p_init.add_argument("--force", action="store_true", help="强制清空后重新装载基线数据")
    p_init.add_argument("--seed", default=None, help="自定义基线种子 JSON 路径")

    sub.add_parser("status", help="输出服务台账统计、四维世代与熔断开关状态")

    p_serve = sub.add_parser("serve", help="启动 ThreadingHTTPServer 在线接口服务")
    p_serve.add_argument("--host", default="0.0.0.0", help="监听主机地址")
    p_serve.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("NIGHTTUTOR_PORT", str(18255))),
        help="监听端口（默认 18255）",
    )

    p_query = sub.add_parser("recommend-courses", help="执行一次在线职业夜校实训课负反馈召回并签发回执")
    p_query.add_argument("--query", required=True, help="待处理业务查询文本")
    p_query.add_argument("--at", default="2026-12-02T10:00:00Z", help="评估时间戳（ISO-8601 UTC）")
    p_query.add_argument("--zone", default="", help="目标业务分区（skill_track）")
    p_query.add_argument("--limit", type=int, default=5, help="最大返回条数")
    p_query.add_argument("--user-id", default=None, help="访问授权用户标识")
    p_query.add_argument("--subject-id", default="", help="实验分流主体标识")
    p_query.add_argument("--layer", default="", help="互斥实验层名")
    p_query.add_argument("--history", action="append", default=[], help="多轮会话历史上下文（可多次传入）")
    p_query.add_argument("--export-receipt", default=None, help="原子导出回执 JSON 文件路径")
    p_query.add_argument(
        "--protection-compare",
        action="store_true",
        help="用同一请求额外输出保护前/保护后两份课表结果",
    )

    p_exp_state = sub.add_parser("experiment-state", help="查看实验分流状态、状态纪元与护栏配置")
    p_exp_state.add_argument("--at", default="2026-12-02T10:00:00Z", help="评估时间戳（保留参数兼容）")

    p_guard = sub.add_parser("guardrail-evaluate", help="按到达口径评估 SRM 偏斜与试验组退选护栏（只读）")
    p_guard.add_argument("--at", default="2026-12-02T20:00:00Z", help="评估时间戳（ISO-8601 UTC）")
    p_guard.add_argument("--srm-chi2-threshold", type=float, default=None, help="SRM 卡方阈值")
    p_guard.add_argument("--dropoff-rate-limit", type=float, default=None, help="试验组退选率上限")
    p_guard.add_argument("--apply", action="store_true", help="命中护栏时落自动熔断状态")

    p_prot = sub.add_parser("protection-eval", help="评估新课保护期窗口、风险压制与复位样本盘点")
    p_prot.add_argument("--at", default="2026-12-02T10:00:00Z", help="评估时间戳（ISO-8601 UTC）")
    p_prot.add_argument("--user-id", default=None, help="访问授权用户标识")

    p_btrip = sub.add_parser("breaker-trip", help="手工触发实验熔断（推进状态纪元，旧回执失效）")
    p_btrip.add_argument("--reason", default="NGT_CLI_MANUAL_TRIP", help="熔断原因")
    p_btrip.add_argument("--at", default="2026-12-02T11:20:00Z", help="操作时间戳")

    p_breset = sub.add_parser("breaker-reset", help="复位实验熔断并输出保护期复位评估（推进状态纪元）")
    p_breset.add_argument("--at", default="2026-12-02T11:25:00Z", help="操作时间戳")

    p_dirty = sub.add_parser("demo-dirty", help="演练脏查询退化、零结果轨迹与坏行隔离暂存")
    p_dirty.add_argument("--bundle", default=None, help="脏数据演练包 JSON 路径")

    p_stage = sub.add_parser("stage", help="暂存一批待发布目录 JSON 记录并隔离非法行")
    p_stage.add_argument("--batch-id", required=True, help="暂存批次编号")
    p_stage.add_argument("--input", required=True, help="待暂存 JSON 数组文件路径")
    p_stage.add_argument("--at", default="2026-12-02T11:00:00Z", help="操作时间戳")

    p_pub = sub.add_parser("publish", help="按预期世代乐观锁签发暂存批次")
    p_pub.add_argument("--batch-id", required=True, help="暂存批次编号")
    p_pub.add_argument("--expected-gen", type=int, required=True, help="预期当前目录世代号")
    p_pub.add_argument("--at", default="2026-12-02T11:05:00Z", help="操作时间戳")

    p_rest = sub.add_parser("restore", help="按预期世代乐观锁回滚至历史目录快照")
    p_rest.add_argument("--target-gen", type=int, required=True, help="目标历史快照世代号")
    p_rest.add_argument("--expected-gen", type=int, required=True, help="预期当前目录世代号")
    p_rest.add_argument("--at", default="2026-12-02T11:10:00Z", help="操作时间戳")

    p_verify = sub.add_parser("verify-receipt", help="校验历史回执是否仍然有效")
    p_verify.add_argument("--receipt-id", required=True, help="回执编号")

    p_fb = sub.add_parser("feedback", help="提交绑定回执的确认反馈")
    p_fb.add_argument("--receipt-id", required=True, help="回执编号")
    p_fb.add_argument("--note", default="cli_confirmed", help="反馈备注")
    p_fb.add_argument("--at", default="2026-12-02T11:15:00Z", help="反馈时间戳")

    return parser


def run_ngt_cli(argv: Optional[Sequence[str]] = None) -> int:
    """解析命令行参数并执行对应的职业夜校实训课负反馈召回子命令。"""
    parser = build_ngt_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)

    if ns.command == "init-db":
        store, _ = _open_ngt_runtime(ns.db, auto_seed=False)
        try:
            seed_path = Path(ns.seed) if ns.seed else None
            res = load_ngt_baseline_seed(store.connection, seed_path=seed_path, force=bool(ns.force))
            res["db_path"] = str(store.ngt_db_path)
            _print_ngt_json(res)
            return 0
        finally:
            store.close()

    store, pipe = _open_ngt_runtime(ns.db, auto_seed=True)
    try:
        if ns.command == "status":
            _print_ngt_json(pipe.read_ngt_status())
            return 0

        if ns.command == "serve":
            srv = create_ngt_http_server(ns.host, ns.port, pipe)

            def _stop_handler(_signum: int, _frame: Any) -> None:
                raise KeyboardInterrupt()

            signal.signal(signal.SIGTERM, _stop_handler)
            sys.stdout.write(
                json.dumps(
                    {"event": "server_ready", "service": "nighttutor", "host": ns.host, "port": ns.port},
                    ensure_ascii=False,
                )
                + "\n"
            )
            sys.stdout.flush()
            try:
                srv.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                pass
            finally:
                srv.server_close()
            return 0

        if ns.command == "recommend-courses":
            export_path = Path(ns.export_receipt) if ns.export_receipt else None
            out = pipe.execute_ngt_query(
                query_text=ns.query,
                at=ns.at,
                zone=ns.zone,
                limit=ns.limit,
                user_id=ns.user_id,
                subject_id=ns.subject_id,
                layer=ns.layer,
                history=ns.history or None,
                export_receipt_path=export_path,
                protection_compare=bool(getattr(ns, "protection_compare", False)),
            )
            _print_ngt_json(out)
            return 0

        if ns.command == "experiment-state":
            _print_ngt_json(pipe.read_ngt_experiment_state())
            return 0

        if ns.command == "guardrail-evaluate":
            overrides: Dict[str, Any] = {}
            if ns.srm_chi2_threshold is not None:
                overrides["srm_chi2_threshold"] = ns.srm_chi2_threshold
            if ns.dropoff_rate_limit is not None:
                overrides["treatment_dropoff_rate_limit"] = ns.dropoff_rate_limit
            _print_ngt_json(
                pipe.evaluate_ngt_guardrail(
                    at=ns.at,
                    overrides=overrides or None,
                    apply=bool(ns.apply),
                )
            )
            return 0

        if ns.command == "protection-eval":
            _print_ngt_json(pipe.evaluate_ngt_protection(at=ns.at, user_id=ns.user_id))
            return 0

        if ns.command == "breaker-trip":
            _print_ngt_json(pipe.trip_ngt_breaker(ns.reason, ns.at))
            return 0

        if ns.command == "breaker-reset":
            _print_ngt_json(pipe.reset_ngt_breaker(ns.at))
            return 0

        if ns.command == "demo-dirty":
            bundle = load_ngt_dirty_bundle(Path(ns.bundle) if ns.bundle else None)
            dq = bundle["dirty_query"]
            zq = bundle["zero_query"]
            dirty_res = pipe.execute_ngt_query(
                query_text=str(dq.get("text", "")),
                at=str(dq.get("at", "2026-12-02T10:00:00Z")),
                zone=str(dq.get("zone", "")),
                user_id=dq.get("user_id"),
                subject_id=str(dq.get("subject_id", "")),
                history=dq.get("history"),
            )
            zero_res = pipe.execute_ngt_query(
                query_text=str(zq.get("text", "")),
                at=str(zq.get("at", "2026-12-02T10:00:00Z")),
                zone=str(zq.get("zone", "")),
                user_id=zq.get("user_id"),
                subject_id=str(zq.get("subject_id", "")),
                history=zq.get("history"),
            )
            stage_res = pipe.stage_ngt_catalog_batch(
                batch_id=str(bundle.get("dirty_batch_id", "ngt-dirty-demo")),
                rows=list(bundle.get("stage_rows", [])),
                at="2026-12-02T10:05:00Z",
            )
            _print_ngt_json(
                {
                    "dirty_query_outcome": dirty_res["outcome_code"],
                    "dirty_match_count": len(dirty_res["course_slate"]),
                    "dirty_receipt_id": dirty_res["receipt"]["receipt_id"],
                    "zero_query_outcome": zero_res["outcome_code"],
                    "zero_relaxation_trace": zero_res["recall"]["relaxation_trace"],
                    "stage_isolation": stage_res,
                }
            )
            return 0

        if ns.command == "stage":
            rows = json.loads(Path(ns.input).read_text(encoding="utf-8"))
            _print_ngt_json(pipe.stage_ngt_catalog_batch(ns.batch_id, rows, ns.at))
            return 0

        if ns.command == "publish":
            _print_ngt_json(pipe.publish_ngt_catalog_batch(ns.batch_id, ns.expected_gen, ns.at))
            return 0

        if ns.command == "restore":
            _print_ngt_json(pipe.restore_ngt_catalog_generation(ns.target_gen, ns.expected_gen, ns.at))
            return 0

        if ns.command == "verify-receipt":
            chk = pipe.verify_ngt_receipt(ns.receipt_id)
            _print_ngt_json(chk)
            return 0 if chk["valid"] else 2

        if ns.command == "feedback":
            _print_ngt_json(pipe.submit_ngt_feedback(ns.receipt_id, ns.note, ns.at))
            return 0

        return 2
    except (NightCoursePipelineConflictError, NightCoursePipelineStaleReceiptError, ValueError) as exc:
        _print_ngt_json({"error": str(exc)})
        return 2
    finally:
        store.close()

"""M8 实验分流护栏与新课保护期验收测试。

覆盖任务场景的全部边界：
- 从既有选课入口（pipeline / HTTP / CLI）为「电工晚班实操 考证」返回推荐课表；
- 两组曝光比例失衡（SRM 卡方）或试验组退选率超限时，后续课表暂停原实验分流（arm=control）；
- 晚到样本在到达前不计入护栏；保护期 exposure cohort 不混入原实验样本；
- 保护期排位压制高退选风险新课，且同一请求可查看保护前/后两份课表；
- 新课全部撤掉后复位评估返回空新样本状态且不报错；
- 熔断或复位后上一状态签发的回执核验拒绝、反馈 409。
"""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, Dict, Tuple

from nighttutor.cli import run_ngt_cli
from nighttutor.db_store import NightSchoolLedger
from nighttutor.http_app import create_ngt_http_server
from nighttutor.pipeline import CourseSlatePipeline
from nighttutor.seed_loader import load_ngt_baseline_seed
from nighttutor.feedback_decay.contracts import NightCourseTelemetryPoint
from nighttutor.feedback_decay.dropoff_model import ngt_compute_srm_guardrail

NGT_QUERY = "电工晚班实操 考证"
NGT_T0 = "2026-12-02T10:00:00Z"
NGT_T20 = "2026-12-02T20:00:00Z"


def ngt_arm_point(
    arm: str,
    exposures: int,
    failures: int,
    sampled_at: str,
    arrived_at: str,
    course_id: str = "NGT-1601",
    value: float = 0.1,
) -> NightCourseTelemetryPoint:
    return NightCourseTelemetryPoint(
        course_id=course_id,
        ngt_obs_val=value,
        ngt_obs_unit="ratio",
        ngt_schema_ver="v2",
        ngt_sampled_at=sampled_at,
        ngt_arrived_at=arrived_at,
        ngt_exp_arm=arm,
        ngt_arm_impr=exposures,
        ngt_arm_fail=failures,
    )


class TestExperimentGuardrailMath(unittest.TestCase):
    def test_balanced_healthy_split_not_breached(self) -> None:
        readings = [
            ngt_arm_point("control", 500, 10, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z"),
            ngt_arm_point("treatment", 500, 12, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z"),
        ]
        grd = ngt_compute_srm_guardrail(readings, NGT_T0)
        self.assertFalse(grd.ngt_breached)
        self.assertEqual(grd.ngt_ctrl_n, 500)
        self.assertEqual(grd.ngt_trt_n, 500)
        self.assertIn("srm_chi2", grd.serialize_ngt_guardrail())

    def test_srm_exposure_ratio_imbalance_breach(self) -> None:
        readings = [
            ngt_arm_point("control", 2000, 10, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z"),
            ngt_arm_point("treatment", 200, 5, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z"),
        ]
        grd = ngt_compute_srm_guardrail(readings, NGT_T0)
        self.assertTrue(grd.ngt_breached)
        self.assertIn("NGT_SRM_RATIO_SKEW", grd.ngt_reason_codes)
        self.assertGreater(grd.ngt_chi2, 3.84)
        self.assertTrue(bool(grd.ngt_breach_msg))

    def test_treatment_dropoff_rate_limit_breach(self) -> None:
        readings = [
            ngt_arm_point("control", 500, 20, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z"),
            ngt_arm_point("treatment", 500, 150, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z"),
        ]
        grd = ngt_compute_srm_guardrail(readings, NGT_T0)
        self.assertTrue(grd.ngt_breached)
        self.assertIn("NGT_TREATMENT_DROPOFF_LIMIT", grd.ngt_reason_codes)
        self.assertAlmostEqual(grd.ngt_fail_rate, 0.3, places=4)

    def test_late_arriving_samples_excluded_before_arrival(self) -> None:
        # 采样时刻很早，但到达时刻晚于评估时刻：到达前不得计入护栏。
        readings = [
            ngt_arm_point(
                "treatment", 900, 400,
                "2026-12-02T19:00:00Z", "2026-12-02T20:10:00Z",
            )
        ]
        before = ngt_compute_srm_guardrail(readings, NGT_T20)
        self.assertFalse(before.ngt_breached)
        self.assertEqual(before.ngt_trt_n, 0)
        self.assertEqual(before.ngt_late_excluded, 1)
        after = ngt_compute_srm_guardrail(readings, "2026-12-02T20:15:00Z")
        self.assertTrue(after.ngt_breached)
        self.assertEqual(after.ngt_trt_n, 900)

    def test_protection_cohort_never_mixed_into_experiment_samples(self) -> None:
        readings = [
            ngt_arm_point("control", 500, 10, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z", "NGT-1601"),
            ngt_arm_point("treatment", 500, 12, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z", "NGT-1601"),
            # 保护期曝光量极大且退选很多，但属于独立 cohort。
            ngt_arm_point("protection", 99999, 50000, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z", "NGT-1602"),
            ngt_arm_point("new_protect", 1000, 900, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z", "NGT-1603"),
        ]
        grd = ngt_compute_srm_guardrail(readings, NGT_T0)
        self.assertFalse(grd.ngt_breached)
        self.assertEqual(grd.ngt_ctrl_n, 500)
        self.assertEqual(grd.ngt_trt_n, 500)
        self.assertEqual(grd.ngt_protection_n, 100999)
        self.assertEqual(grd.ngt_protection_fail, 50900)


class TestExperimentPipelineFlow(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = NightSchoolLedger(Path(self._tmp.name) / "experiment.sqlite3")
        load_ngt_baseline_seed(self.store.connection)
        self.pipe = CourseSlatePipeline(self.store)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _ingest(self, point: NightCourseTelemetryPoint, at: str = "2026-12-02T08:06:00Z") -> None:
        self.pipe.ingest_ngt_telemetry(
            {
                "course_id": point.course_id,
                "value": point.ngt_obs_val,
                "unit": point.ngt_obs_unit,
                "schema_ver": point.ngt_schema_ver,
                "sampled_at": point.ngt_sampled_at,
                "ingested_at": point.ngt_arrived_at,
                "arm": point.ngt_exp_arm,
                "exposures": point.ngt_arm_impr,
                "failures": point.ngt_arm_fail,
            },
            at,
        )

    def test_existing_entry_returns_electrician_slate(self) -> None:
        res = self.pipe.execute_ngt_query(NGT_QUERY, at=NGT_T0)
        self.assertEqual(res["outcome_code"], "NGT_OK")
        ids = [e["course_id"] for e in res["course_slate"]]
        self.assertTrue({"NGT-1601", "NGT-1602"} & set(ids))
        self.assertNotIn("NGT-1604", ids)  # 满班停招硬过滤
        self.assertTrue(bool(res["receipt"]["receipt_id"]))
        self.assertFalse(res["breaker_tripped"])
        self.assertEqual(res["experiment_arm"], "control")  # 无主体匿名入口默认对照
        self.assertIn("guardrail", res["telemetry"])
        self.assertIn("protection", res)

    def test_breach_pauses_split_and_previous_receipt_rejected(self) -> None:
        q0 = self.pipe.execute_ngt_query(NGT_QUERY, at=NGT_T0, subject_id="subj-alpha", layer="layer-x")
        rid0 = q0["receipt"]["receipt_id"]
        self.assertTrue(self.pipe.verify_ngt_receipt(rid0)["valid"])

        self._ingest(ngt_arm_point("control", 2000, 10, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z"))
        self._ingest(ngt_arm_point("treatment", 200, 5, "2026-12-02T08:00:00Z", "2026-12-02T08:05:00Z"))

        q1 = self.pipe.execute_ngt_query(NGT_QUERY, at=NGT_T0, subject_id="subj-alpha", layer="layer-x")
        self.assertTrue(q1["breaker_tripped"])
        self.assertEqual(q1["experiment_arm"], "control")  # 暂停原实验分流，一律压到对照臂
        self.assertEqual(q1["experiment"]["phase"], "tripped")
        self.assertGreaterEqual(q1["receipt"]["state_epoch"], 1)
        rid1 = q1["receipt"]["receipt_id"]

        chk0 = self.pipe.verify_ngt_receipt(rid0)
        self.assertFalse(chk0["valid"])
        self.assertEqual(chk0["reason_code"], "NGT_STALE_EXPERIMENT_STATE")
        self.assertIn("experiment_state", chk0["mismatched_slots"])
        chk1 = self.pipe.verify_ngt_receipt(rid1)
        self.assertTrue(chk1["valid"])

        with self.assertRaises(Exception) as ctx:
            self.pipe.submit_ngt_feedback(rid0, "should-be-rejected", NGT_T0)
        self.assertEqual(getattr(ctx.exception, "ngt_check", None).ngt_block_reason, "NGT_STALE_EXPERIMENT_STATE")

    def test_manual_trip_then_reset_invalidates_receipts_and_recovers(self) -> None:
        q0 = self.pipe.execute_ngt_query(NGT_QUERY, at=NGT_T0)
        rid0 = q0["receipt"]["receipt_id"]
        trip = self.pipe.trip_ngt_breaker("NGT_MANUAL_GUARD", "2026-12-02T13:05:00Z")
        self.assertTrue(trip["tripped"])
        self.assertEqual(self.pipe.verify_ngt_receipt(rid0)["reason_code"], "NGT_STALE_EXPERIMENT_STATE")

        reset = self.pipe.reset_ngt_breaker("2026-12-02T13:10:00Z")
        self.assertFalse(reset["tripped"])
        self.assertGreaterEqual(reset["epoch"], 2)
        self.assertIn("protection_reset_evaluation", reset)
        self.assertEqual(self.pipe.verify_ngt_receipt(rid0)["reason_code"], "NGT_STALE_EXPERIMENT_STATE")

        # 无护栏数据时复位后新请求恢复正常分流并签发有效回执。
        q2 = self.pipe.execute_ngt_query(NGT_QUERY, at="2026-12-02T13:20:00Z", subject_id="subj-beta")
        self.assertFalse(q2["breaker_tripped"])
        self.assertIn(q2["experiment_arm"], {"control", "treatment"})
        rid2 = q2["receipt"]["receipt_id"]
        self.assertTrue(self.pipe.verify_ngt_receipt(rid2)["valid"])

    def test_reset_when_all_new_courses_withdrawn_has_no_new_samples(self) -> None:
        for cid in ("NGT-1602", "NGT-1603"):
            self.pipe.set_ngt_restriction(
                {
                    "item_id": cid,
                    "reason": "NGT_NEW_COURSE_WITHDRAWN",
                    "win_start": "2026-01-01T00:00:00Z",
                    "win_end": "2027-01-01T00:00:00Z",
                    "suspended": True,
                },
                "2026-12-02T11:10:00Z",
            )
        eval_res = self.pipe.evaluate_ngt_protection(NGT_T0)["protection"]
        self.assertEqual(eval_res["new_catalog_count"], 2)
        self.assertEqual(eval_res["selectable_new_count"], 0)
        self.assertEqual(eval_res["status_code"], "NGT_PROTECTION_RESET_NO_NEW_COURSES")
        self.assertFalse(eval_res["has_new_samples"])

        reset = self.pipe.reset_ngt_breaker("2026-12-02T11:20:00Z")
        reset_eval = reset["protection_reset_evaluation"]
        self.assertEqual(reset_eval["status_code"], "NGT_PROTECTION_RESET_NO_NEW_COURSES")
        self.assertEqual(reset_eval["selectable_new_count"], 0)
        # 复位本身成功，且撤掉的新课不再出现在课表中。
        q = self.pipe.execute_ngt_query(NGT_QUERY, at="2026-12-02T11:25:00Z")
        ids = {e["course_id"] for e in q["course_slate"]}
        self.assertNotIn("NGT-1602", ids)
        self.assertNotIn("NGT-1603", ids)

    def test_same_request_compare_shows_protection_before_and_after(self) -> None:
        # 高退选风险新课 NGT-1602 的读数在评估前到达。
        self._ingest(
            NightCourseTelemetryPoint(
                course_id="NGT-1602", ngt_obs_val=0.92, ngt_obs_unit="ratio", ngt_schema_ver="v2",
                ngt_sampled_at="2026-12-02T11:30:00Z", ngt_arrived_at="2026-12-02T11:31:00Z",
                ngt_exp_arm="", ngt_arm_impr=0, ngt_arm_fail=0,
            ),
            at="2026-12-02T11:31:00Z",
        )
        at = "2026-12-02T12:00:00Z"
        q = self.pipe.execute_ngt_query(NGT_QUERY, at=at, protection_compare=True)
        cmp = q["protection_compare"]
        self.assertEqual(cmp["request_echo"]["query"], NGT_QUERY)
        self.assertEqual(cmp["request_echo"]["at"], at)
        before = cmp["before_protection"]["course_slate"]
        after = cmp["after_protection"]["course_slate"]
        self.assertGreaterEqual(len(before), 1)
        self.assertGreaterEqual(len(after), 1)
        # 顶层别名与对比体一致。
        self.assertEqual(q["slate_before_protection"], before)
        self.assertEqual(q["slate_after_protection"], after)
        self.assertEqual(q["protection_before"], cmp["before_protection"])
        self.assertEqual(q["protection_after"], cmp["after_protection"])

        def _entry(slate: list, cid: str) -> Dict[str, Any]:
            return next(e for e in slate if e["course_id"] == cid)

        b1602 = _entry(before, "NGT-1602")
        a1602 = _entry(after, "NGT-1602")
        a1603 = _entry(after, "NGT-1603")
        # 保护期风险压制显著压低高退选新课的排位分，并打上可观测标记。
        self.assertLess(a1602["final_score"], b1602["final_score"])
        self.assertTrue(a1602["protection"]["protected"])
        self.assertTrue(a1602["protection"]["risk_suppressed"])
        self.assertEqual(a1602["decision_reason"], "NGT_PROTECTION_RISK_SUPPRESSED")
        # 低风险新课 NGT-1603 排在被压制的高风险新课之前。
        self.assertLess(cmp["slate_ids_after"].index("NGT-1603"), cmp["slate_ids_after"].index("NGT-1602"))


class TestExperimentHttpFlow(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "http_experiment.sqlite3"
        self.store = NightSchoolLedger(self.db_path)
        load_ngt_baseline_seed(self.store.connection)
        self.pipe = CourseSlatePipeline(self.store)
        self.server = create_ngt_http_server("127.0.0.1", 0, self.pipe)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)
        self.store.close()
        self._tmp.cleanup()

    def _http(self, method: str, path: str, body: Dict[str, Any] | None = None) -> Tuple[int, Dict[str, Any]]:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return int(resp.status), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return int(err.code), json.loads(err.read().decode("utf-8"))

    def test_http_breach_contract_trip_reset_receipts(self) -> None:
        st, q0 = self._http("POST", "/api/v1/courses", {"text": NGT_QUERY, "at": NGT_T0})
        self.assertEqual(st, 200)
        rid = q0["receipt"]["receipt_id"]
        st, chk = self._http("GET", f"/api/v1/receipts/{rid}")
        self.assertEqual(st, 200)
        self.assertTrue(chk["valid"])

        st, trip = self._http("POST", "/api/v1/breaker/trip", {"reason": "HTTP_TRIP", "at": "2026-12-02T13:05:00Z"})
        self.assertEqual(st, 200)
        self.assertTrue(trip["tripped"])
        st, chk = self._http("GET", f"/api/v1/receipts/{rid}")
        self.assertEqual(st, 409)
        self.assertFalse(chk["valid"])
        self.assertEqual(chk["reason_code"], "NGT_STALE_EXPERIMENT_STATE")
        st, fb = self._http("POST", f"/api/v1/receipts/{rid}/feedback", {"note": "x", "at": "2026-12-02T13:06:00Z"})
        self.assertEqual(st, 409)
        self.assertEqual(fb["error"], "NGT_STALE_RECEIPT")

        st, reset = self._http("POST", "/api/v1/breaker/reset", {"at": "2026-12-02T13:10:00Z"})
        self.assertEqual(st, 200)
        self.assertFalse(reset["tripped"])
        self.assertIn("protection_reset_evaluation", reset)
        st, chk = self._http("GET", f"/api/v1/receipts/{rid}")
        self.assertEqual(st, 409)
        self.assertEqual(chk["reason_code"], "NGT_STALE_EXPERIMENT_STATE")

        # 护栏 SRM 失衡数据到达后，选课入口自身返回熔断契约。
        for arm, impr, fail in (("control", 2000, 10), ("treatment", 200, 5)):
            st, _ = self._http(
                "POST", "/api/v1/telemetry",
                {
                    "course_id": "NGT-1601", "value": 0.1, "unit": "ratio",
                    "sampled_at": "2026-12-02T08:00:00Z", "ingested_at": "2026-12-02T08:05:00Z",
                    "arm": arm, "exposures": impr, "failures": fail, "at": "2026-12-02T08:06:00Z",
                },
            )
            self.assertEqual(st, 200)
        st, qb = self._http("POST", "/api/v1/courses", {"text": NGT_QUERY, "at": NGT_T20})
        self.assertEqual(st, 200)
        self.assertTrue(qb["breaker_tripped"])
        self.assertEqual(qb["experiment_arm"], "control")
        self.assertTrue(qb["telemetry"]["guardrail"]["breached"])

    def test_http_protection_compare_entry_and_state_endpoint(self) -> None:
        st, cmp_res = self._http(
            "POST", "/api/v1/protection/compare",
            {"text": NGT_QUERY, "at": NGT_T0},
        )
        self.assertEqual(st, 200)
        self.assertIn("protection_compare", cmp_res)
        self.assertIn("before_protection", cmp_res["protection_compare"])
        self.assertIn("after_protection", cmp_res["protection_compare"])

        st, get_cmp = self._http(
            "GET",
            f"/api/v1/protection/compare?q={urllib.parse.quote(NGT_QUERY)}&at={NGT_T0}",
        )
        self.assertEqual(st, 200)
        self.assertIn("protection_compare", get_cmp)

        st, state = self._http("GET", "/api/v1/experiment/state")
        self.assertEqual(st, 200)
        self.assertEqual(state["state"]["phase"], "running")
        self.assertIn("srm_chi2_threshold", state["config"])

        st, ge = self._http("POST", "/api/v1/experiment/guardrail/evaluate", {"at": NGT_T0})
        self.assertEqual(st, 200)
        self.assertFalse(ge["guardrail"]["breached"])
        self.assertIn("srm_chi2", ge["guardrail"])

        st, pe = self._http("POST", "/api/v1/protection/evaluate", {"at": NGT_T0})
        self.assertEqual(st, 200)
        self.assertEqual(pe["protection"]["status_code"], "NGT_PROTECTION_RESET_READY")


class TestExperimentCli(unittest.TestCase):
    def test_cli_recommend_with_compare_and_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "cli_exp.sqlite3")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_ngt_cli(
                    ["--db", db, "recommend-courses", "--query", NGT_QUERY, "--at", NGT_T0,
                     "--protection-compare"]
                )
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertGreaterEqual(len(out["course_slate"]), 1)
            self.assertIn("protection_compare", out)
            self.assertIn("after_protection", out["protection_compare"])

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = run_ngt_cli(["--db", db, "experiment-state"])
            self.assertEqual(rc2, 0)
            state = json.loads(buf2.getvalue())
            self.assertIn("state", state)
            self.assertIn("config", state)


if __name__ == "__main__":
    unittest.main()

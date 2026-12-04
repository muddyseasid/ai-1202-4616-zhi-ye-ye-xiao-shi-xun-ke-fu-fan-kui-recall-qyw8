"""M7 课表回执与反馈追溯单元测试（覆盖 TRAP-26 / TRAP-35 / TRAP-53）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from nighttutor.db_store import NightSchoolLedger
from nighttutor.seed_loader import load_ngt_baseline_seed
from nighttutor.course_intent.service import NightCourseLexiconService
from nighttutor.curriculum_store.service import NightCourseCatalogService
from nighttutor.seat_cutoff_gate.service import NightCourseRestrictionService
from nighttutor.class_recall.service import NightCourseRecallService
from nighttutor.feedback_decay.service import NightCourseTelemetryService
from nighttutor.coldstart_reranker.service import NightCourseRankerService
from nighttutor.enrollment_receipt.service import NightCourseAuditService, NightCourseStaleReceiptError


class TestNightCourseAudit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "nighttutor.sqlite3"
        self.store = NightSchoolLedger(self.db_path)
        load_ngt_baseline_seed(self.store.connection)
        self.lex = NightCourseLexiconService(self.store.connection)
        self.cat = NightCourseCatalogService(self.store.connection)
        self.rest = NightCourseRestrictionService(self.store.connection)
        self.recall = NightCourseRecallService()
        self.tel = NightCourseTelemetryService(self.store.connection)
        self.ranker = NightCourseRankerService(self.store.connection)
        self.svc = NightCourseAuditService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _issue_sample(self, export_path: Path | None = None):
        items = self.cat.list_ngt_items()
        parsed = self.lex.parse_ngt_request("电工晚班实操 考证", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_ngt_items(items, "2026-12-02T10:00:00Z", None)
        rec = self.recall.retrieve_ngt_candidates(parsed, items, vis, "")
        bundle = self.tel.resolve_ngt_bundle(items, "2026-12-02T10:00:00Z")
        plan = self.ranker.rank_ngt_candidates(rec, items, bundle, 5, "subj-audit", "layer_a", "2026-12-02T10:00:00Z")
        return self.svc.issue_ngt_receipt(
            parsed, vis, plan, self.cat.current_ngt_cat_gen(), bundle.ngt_tel_gen, "2026-12-02T10:00:00Z", export_path
        )

    def test_atomic_receipt_export_and_reload(self) -> None:
        """TRAP-26: 原子 JSON 导出回执且重建数据库连接后可完整回读。"""
        out_file = Path(self._tmp.name) / "receipt_export.json"
        slip = self._issue_sample(export_path=out_file)
        self.assertTrue(out_file.is_file())
        exported = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual(exported["receipt_id"], slip.ngt_receipt_id)
        reopened = NightSchoolLedger(self.db_path)
        try:
            reloaded = NightCourseAuditService(reopened.connection).load_ngt_receipt(slip.ngt_receipt_id)
            self.assertIsNotNone(reloaded)
            self.assertEqual(reloaded.ngt_edition_digest, slip.ngt_edition_digest)
        finally:
            reopened.close()

    def test_stale_receipt_rejected_after_mutation(self) -> None:
        """TRAP-35: 上游词典变更推进世代后，沿用旧回执提交反馈立即触发陈旧异常。"""
        slip = self._issue_sample()
        self.lex.upsert_ngt_rule(
            {
                "rule_id": "L-MUT-01",
                "source": "变更验证词",
                "canonical": "新版标准词",
                "priority": 12,
                "equiv_group": "grp-mut",
                "eff_start": "2026-01-01T00:00:00Z",
                "eff_end": "2027-01-01T00:00:00Z",
            },
            "2026-12-02T10:30:00Z",
        )
        chk = self.svc.verify_ngt_receipt(slip.ngt_receipt_id)
        self.assertFalse(chk.ngt_valid)
        self.assertIn("lexicon", chk.ngt_mismatched)
        with self.assertRaises(NightCourseStaleReceiptError):
            self.svc.submit_ngt_feedback(slip.ngt_receipt_id, "stale-note", "2026-12-02T10:35:00Z")

    def test_edition_vector_propagation(self) -> None:
        """TRAP-53: 限制项更新推进 restriction 世代并反映在四维版本向量中。"""
        ed0 = self.svc.read_ngt_editions()
        self.rest.set_ngt_restriction(
            {
                "item_id": "NGT-1601",
                "reason": "NGT_PROP_TEST",
                "win_start": "2026-05-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T10:20:00Z",
        )
        ed1 = self.svc.read_ngt_editions()
        self.assertEqual(ed1.ngt_res_g, ed0.ngt_res_g + 1)

    def test_feedback_accepted_on_live_receipt(self) -> None:
        slip = self._issue_sample()
        res = self.svc.submit_ngt_feedback(slip.ngt_receipt_id, "confirm_ok", "2026-12-02T10:05:00Z")
        self.assertTrue(res["accepted"])
        self.assertEqual(res["feedback_count"], 1)

    def test_missing_receipt_returns_not_found(self) -> None:
        chk = self.svc.verify_ngt_receipt("ENR-MISSING-000")
        self.assertFalse(chk.ngt_valid)
        self.assertEqual(chk.ngt_block_reason, "NGT_RECEIPT_NOT_FOUND")

    def test_receipt_digest_deterministic(self) -> None:
        s1 = self._issue_sample()
        s2 = self._issue_sample()
        self.assertEqual(s1.ngt_edition_digest, s2.ngt_edition_digest)
        self.assertEqual(s1.ngt_receipt_id, s2.ngt_receipt_id)


if __name__ == "__main__":
    unittest.main()

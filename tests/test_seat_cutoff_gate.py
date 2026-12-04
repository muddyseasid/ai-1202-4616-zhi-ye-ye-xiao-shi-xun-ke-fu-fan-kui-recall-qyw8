"""M3 满班与停开拦截校验单元测试（覆盖 TRAP-19 / TRAP-43）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from nighttutor.db_store import NightSchoolLedger
from nighttutor.seed_loader import load_ngt_baseline_seed
from nighttutor.curriculum_store.service import NightCourseCatalogService
from nighttutor.seat_cutoff_gate.service import NightCourseRestrictionService


class TestNightCourseRestriction(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = NightSchoolLedger(Path(self._tmp.name) / "nighttutor.sqlite3")
        load_ngt_baseline_seed(self.store.connection)
        self.cat = NightCourseCatalogService(self.store.connection)
        self.svc = NightCourseRestrictionService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_half_open_window_boundary(self) -> None:
        """TRAP-19: 左闭右开有效窗 [start, end) 在起点生效、终点精确释放。"""
        self.svc.set_ngt_restriction(
            {
                "item_id": "NGT-1601",
                "reason": "NGT_WINDOW_TEST",
                "win_start": "2026-12-02T11:00:00Z",
                "win_end": "2026-12-02T12:00:00Z",
                "suspended": True,
            },
            "2026-12-02T11:50:00Z",
        )
        items = self.cat.list_ngt_items()
        vis_start = self.svc.evaluate_ngt_items(items, "2026-12-02T11:00:00Z", None)
        vis_end = self.svc.evaluate_ngt_items(items, "2026-12-02T12:00:00Z", None)
        self.assertNotIn("NGT-1601", vis_start.ngt_visible_ids)
        self.assertIn("NGT-1601", vis_end.ngt_visible_ids)

    def test_restriction_survives_catalog_restore(self) -> None:
        """TRAP-43: 独立禁售约束不随目录回滚至旧世代而复活已禁售项。"""
        valid_rows = [{'item_id': 'NGT-1606', 'title': '低压电工接线与仪表实训晚班 新区周末补训', 'zone': '电工运维', 'code': 'ELC-NEW-06', 'tags': ['低压电工接线与仪表实训晚班', '新开课', '考证', '接线'], 'base_metric': 0.02, 'base_score': 0.89, 'exposure_pos': 4, 'is_new': True, 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        self.cat.stage_ngt_batch("b-r1", valid_rows, "2026-12-02T11:00:00Z")
        self.cat.publish_ngt_batch("b-r1", 1, "2026-12-02T11:05:00Z")
        self.svc.set_ngt_restriction(
            {
                "item_id": "NGT-1601",
                "reason": "NGT_PERSISTENT_HOLD",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T11:06:00Z",
        )
        self.cat.restore_ngt_generation(1, 2, "2026-12-02T11:07:00Z")
        vis = self.svc.evaluate_ngt_items(self.cat.list_ngt_items(), "2026-12-02T11:08:00Z", None)
        self.assertNotIn("NGT-1601", vis.ngt_visible_ids)
        self.assertNotIn("NGT-1604", vis.ngt_visible_ids)

    def test_set_restriction_increments_generation(self) -> None:
        g0 = self.svc.current_ngt_rest_gen()
        res = self.svc.set_ngt_restriction(
            {
                "item_id": "NGT-1601",
                "reason": "NGT_TEMP_BLOCK",
                "win_start": "2026-02-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T10:00:00Z",
        )
        self.assertEqual(res["restriction_generation"], g0 + 1)

    def test_release_restriction_restores_visibility(self) -> None:
        self.svc.set_ngt_restriction(
            {
                "item_id": "NGT-1604",
                "reason": "NGT_RELEASED",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": False,
            },
            "2026-12-02T10:00:00Z",
        )
        vis = self.svc.evaluate_ngt_items(self.cat.list_ngt_items(), "2026-12-02T10:10:00Z", None)
        self.assertIn("NGT-1604", vis.ngt_visible_ids)

    def test_grant_expiry_and_revocation(self) -> None:
        self.svc.upsert_ngt_grant(
            {
                "user_id": "auditor-temp",
                "tenant": "default",
                "role": "reviewer",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "revoked": True,
            },
            "2026-12-02T10:00:00Z",
        )
        grant = self.svc.get_ngt_grant("auditor-temp")
        self.assertIsNotNone(grant)
        vis = self.svc.evaluate_ngt_items(self.cat.list_ngt_items(), "2026-12-02T10:05:00Z", "auditor-temp")
        self.assertTrue(vis.ngt_all_masked)
        self.assertEqual(len(vis.ngt_visible_ids), 0)

    def test_invalid_restriction_window_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.set_ngt_restriction(
                {
                    "item_id": "NGT-1601",
                    "win_start": "2026-12-10T00:00:00Z",
                    "win_end": "2026-12-01T00:00:00Z",
                },
                "2026-12-02T10:00:00Z",
            )


if __name__ == "__main__":
    unittest.main()

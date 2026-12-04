"""职业夜校实训课负反馈召回主业务编排管道：串联 7 个独立子包并维护四维版本同步。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from nighttutor.db_store import NightSchoolLedger
from nighttutor.course_intent.service import NightCourseLexiconService
from nighttutor.curriculum_store.service import NightCourseCatalogConflictError, NightCourseCatalogService
from nighttutor.seat_cutoff_gate.service import NightCourseRestrictionService
from nighttutor.class_recall.service import NightCourseRecallService
from nighttutor.feedback_decay.service import NightCourseTelemetryService
from nighttutor.coldstart_reranker.service import NightCourseRankerService
from nighttutor.enrollment_receipt.service import NightCourseAuditService, NightCourseStaleReceiptError


class CourseSlatePipeline:
    """负责职业夜校实训课负反馈召回的在线检索、暂存发布、回滚、禁售更新与回执核验。"""

    def __init__(self, store: NightSchoolLedger) -> None:
        self.ngt_store = store
        self.ngt_lock = threading.RLock()
        conn = store.connection
        self.ngt_lexicon = NightCourseLexiconService(conn)
        self.ngt_catalog = NightCourseCatalogService(conn)
        self.ngt_restriction = NightCourseRestrictionService(conn)
        self.ngt_recall = NightCourseRecallService()
        self.ngt_telemetry = NightCourseTelemetryService(conn)
        self.ngt_ranker = NightCourseRankerService(conn)
        self.ngt_audit = NightCourseAuditService(conn)

    def read_ngt_status(self) -> Dict[str, Any]:
        """汇总数据库模式、表记录数、四维世代与熔断状态。"""
        with self.ngt_lock:
            editions = self.ngt_audit.read_ngt_editions()
            return {
                "service": "nighttutor",
                "title": "职业夜校实训课负反馈召回",
                "mode": "feedback",
                "db_path": str(self.ngt_store.ngt_db_path),
                "journal_mode": self.ngt_store.read_ngt_journal_mode(),
                "editions": editions.serialize_ngt_editions(),
                "active_schema": self.ngt_telemetry.active_ngt_schema(),
                "breaker_tripped": self.ngt_ranker.is_ngt_breaker_tripped(),
                "counts": self.ngt_store.fetch_ngt_counts(),
            }

    def execute_ngt_query(
        self,
        query_text: str,
        at: str = "2026-12-02T10:00:00Z",
        zone: str = "",
        limit: int = 5,
        user_id: Optional[str] = None,
        subject_id: str = "",
        layer: str = "",
        history: Optional[Sequence[str]] = None,
        export_receipt_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """执行从词典解析、禁售过滤、双路召回、双时点遥测到重排与回执签发的完整链路。"""
        with self.ngt_lock:
            parsed = self.ngt_lexicon.parse_ngt_request(
                query_text,
                at,
                history,
            )
            items = self.ngt_catalog.list_ngt_items()
            cat_gen = self.ngt_catalog.current_ngt_cat_gen()
            visibility = self.ngt_restriction.evaluate_ngt_items(
                items,
                at,
                user_id,
            )
            recall_res = self.ngt_recall.retrieve_ngt_candidates(
                parsed,
                items,
                visibility,
                zone,
            )
            bundle = self.ngt_telemetry.resolve_ngt_bundle(items, at)
            plan = self.ngt_ranker.rank_ngt_candidates(
                recall_res,
                items,
                bundle,
                limit,
                subject_id,
                layer,
                at,
            )
            slip = self.ngt_audit.issue_ngt_receipt(
                parsed,
                visibility,
                plan,
                cat_gen,
                bundle.ngt_tel_gen,
                at,
                export_receipt_path,
            )
            plan_data = plan.serialize_ngt_plan()
            return {
                "service": "nighttutor",
                "evaluated_at": at,
                "outcome_code": plan_data["outcome_code"],
                "course_slate": plan_data["course_slate"],
                "quota_allocation": plan_data["quota_allocation"],
                "experiment_arm": plan_data["experiment_arm"],
                "breaker_tripped": plan_data["breaker_tripped"],
                "breaker_reason": plan_data["breaker_reason"],
                "grounded_answer": plan_data["grounded_answer"],
                "query_analysis": parsed.serialize_ngt_query(),
                "visibility": visibility.serialize_ngt_visibility(),
                "recall": recall_res.serialize_ngt_recall(),
                "telemetry": bundle.serialize_ngt_bundle(),
                "receipt": slip.serialize_ngt_receipt(),
            }

    def upsert_ngt_lexicon_rule(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            return self.ngt_lexicon.upsert_ngt_rule(payload, at)

    def list_ngt_lexicon_rules(self) -> List[Dict[str, Any]]:
        with self.ngt_lock:
            return [r.serialize_ngt_rule() for r in self.ngt_lexicon.list_ngt_rules()]

    def stage_ngt_catalog_batch(
        self,
        batch_id: str,
        rows: Sequence[Dict[str, Any]],
        at: str,
    ) -> Dict[str, Any]:
        with self.ngt_lock:
            summary = self.ngt_catalog.stage_ngt_batch(batch_id, rows, at)
            return summary.serialize_ngt_stage()

    def publish_ngt_catalog_batch(
        self,
        batch_id: str,
        expected_generation: int,
        at: str,
    ) -> Dict[str, Any]:
        with self.ngt_lock:
            edition = self.ngt_catalog.publish_ngt_batch(batch_id, expected_generation, at)
            return edition.serialize_ngt_edition()

    def restore_ngt_catalog_generation(
        self,
        target_generation: int,
        expected_generation: int,
        at: str,
    ) -> Dict[str, Any]:
        with self.ngt_lock:
            edition = self.ngt_catalog.restore_ngt_generation(target_generation, expected_generation, at)
            return edition.serialize_ngt_edition()

    def list_ngt_catalog_items(self) -> List[Dict[str, Any]]:
        with self.ngt_lock:
            return [it.serialize_ngt_item() for it in self.ngt_catalog.list_ngt_items()]

    def set_ngt_restriction(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            return self.ngt_restriction.set_ngt_restriction(payload, at)

    def upsert_ngt_grant(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            return self.ngt_restriction.upsert_ngt_grant(payload, at)

    def ingest_ngt_telemetry(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            return self.ngt_telemetry.ingest_ngt_point(payload, at)

    def trip_ngt_breaker(self, reason: str, at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            return self.ngt_ranker.trip_ngt_breaker(reason, at)

    def reset_ngt_breaker(self, at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            return self.ngt_ranker.reset_ngt_breaker(at)

    def verify_ngt_receipt(self, receipt_id: str) -> Dict[str, Any]:
        with self.ngt_lock:
            chk = self.ngt_audit.verify_ngt_receipt(receipt_id)
            return chk.serialize_ngt_check()

    def submit_ngt_feedback(self, receipt_id: str, note: str, at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            return self.ngt_audit.submit_ngt_feedback(receipt_id, note, at)


NightCoursePipelineConflictError = NightCourseCatalogConflictError
NightCoursePipelineStaleReceiptError = NightCourseStaleReceiptError

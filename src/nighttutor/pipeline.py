"""职业夜校实训课负反馈召回主业务编排管道：串联 7 个独立子包并维护四维版本同步。"""

from __future__ import annotations

import dataclasses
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
from nighttutor.experiment_guard.service import NightCourseExperimentService
from nighttutor.experiment_guard.protection import NightCourseProtectionService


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
        self.ngt_experiment = NightCourseExperimentService(conn)
        self.ngt_protection = NightCourseProtectionService(conn)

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
                "experiment": self.ngt_experiment.read_state().serialize_ngt_state(),
                "experiment_config": self.ngt_experiment.config().serialize_ngt_config(),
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
        protection_compare: bool = False,
        guardrail_overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """执行从词典解析、禁售过滤、双路召回、双时点遥测到重排与回执签发的完整链路。

        链路内联实验护栏：按到达口径聚合 control/treatment 样本（保护期 cohort 独立），
        命中 SRM 偏斜或试验组退选超限即自动熔断并把本请求分流臂压到 ``control``；
        保护期排位对新课放大退选风险抑制；``protection_compare=True`` 时用同一请求
        额外产出保护前（无风险压制）与保护后（保护期风险压制）两份课表。
        """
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
            readings = self.ngt_telemetry.list_ngt_points()
            if guardrail_overrides:
                override_grd = self.ngt_experiment.evaluate_guardrail(readings, at, guardrail_overrides)
                bundle = dataclasses.replace(bundle, ngt_guardrail=override_grd)

            # 1) 护栏观测可能触发自动熔断并推进状态纪元；本请求回执绑定推进后的纪元。
            exp_state = self.ngt_experiment.observe_guardrail(bundle.ngt_guardrail, at)
            arm = self.ngt_experiment.assign_arm(subject_id, layer, exp_state)

            # 2) 新课保护期评估（窗口、风险压制标记、复位样本盘点口径）。
            prot_eval = self.ngt_protection.evaluate_ngt_protection(
                items,
                visibility.ngt_visible_ids,
                bundle.ngt_signals,
                at,
                readings=readings,
            )
            prot_ctx = self.ngt_protection.build_ranking_context(prot_eval)

            # 3) 保护期风险压制重排（主课表）。
            plan = self.ngt_ranker.rank_ngt_candidates(
                recall_res,
                items,
                bundle,
                limit,
                subject_id,
                layer,
                at,
                ngt_exp_arm=arm,
                ngt_tripped=exp_state.ngt_tripped,
                ngt_trip_msg=exp_state.ngt_reason or bundle.ngt_guardrail.ngt_breach_msg,
                ngt_protection=prot_ctx,
            )
            slip = self.ngt_audit.issue_ngt_receipt(
                parsed,
                visibility,
                plan,
                cat_gen,
                bundle.ngt_tel_gen,
                at,
                export_receipt_path,
                ngt_state_epoch=exp_state.ngt_epoch,
            )
            plan_data = plan.serialize_ngt_plan()
            result: Dict[str, Any] = {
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
                "experiment": exp_state.serialize_ngt_state(),
                "protection": prot_eval.serialize_ngt_evaluation(),
                "receipt": slip.serialize_ngt_receipt(),
            }
            if protection_compare:
                result["protection_compare"] = self._build_protection_compare(
                    query_text,
                    zone,
                    recall_res,
                    items,
                    bundle,
                    limit,
                    subject_id,
                    layer,
                    at,
                    arm,
                    exp_state,
                    prot_eval,
                    plan_data,
                )
                result["slate_before_protection"] = result["protection_compare"]["before_protection"]["course_slate"]
                result["slate_after_protection"] = result["protection_compare"]["after_protection"]["course_slate"]
                result["protection_before"] = result["protection_compare"]["before_protection"]
                result["protection_after"] = result["protection_compare"]["after_protection"]
            return result

    def _build_protection_compare(
        self,
        query_text: str,
        zone: str,
        recall_res: Any,
        items: Sequence[Any],
        bundle: Any,
        limit: int,
        subject_id: str,
        layer: str,
        at: str,
        arm: str,
        exp_state: Any,
        prot_eval: Any,
        after_plan_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """用完全相同的请求上下文计算保护前（关闭风险压制）与保护后（保护期）两份课表。"""
        before_plan = self.ngt_ranker.rank_ngt_candidates(
            recall_res,
            items,
            bundle,
            limit,
            subject_id,
            layer,
            at,
            ngt_exp_arm=arm,
            ngt_tripped=exp_state.ngt_tripped,
            ngt_trip_msg=exp_state.ngt_reason,
            ngt_protection=None,
        )
        before_data = before_plan.serialize_ngt_plan()
        before_ids = [e["course_id"] for e in before_data["course_slate"]]
        after_ids = [e["course_id"] for e in after_plan_data["course_slate"]]
        suppressed_ids = [
            c.course_id for c in prot_eval.ngt_courses if c.risk_suppressed
        ]
        return {
            "mode": "same_request_before_after_protection",
            "request_echo": {
                "query": query_text,
                "at": at,
                "zone": zone,
                "subject_id": subject_id,
                "layer": layer,
                "limit": limit,
                "experiment_arm": arm,
                "breaker_tripped": exp_state.ngt_tripped,
            },
            "before_protection": {
                "regime": "legacy_coldstart_quota_without_protection_risk_suppression",
                "outcome_code": before_data["outcome_code"],
                "course_slate": before_data["course_slate"],
                "quota_allocation": before_data["quota_allocation"],
                "course_ids": before_ids,
            },
            "after_protection": {
                "regime": "protection_period_with_dropoff_risk_suppression",
                "outcome_code": after_plan_data["outcome_code"],
                "course_slate": after_plan_data["course_slate"],
                "quota_allocation": after_plan_data["quota_allocation"],
                "course_ids": after_ids,
            },
            "protection": prot_eval.serialize_ngt_evaluation(),
            "risk_suppressed_course_ids": suppressed_ids,
            "slate_order_changed": before_ids != after_ids,
            "slate_ids_before": before_ids,
            "slate_ids_after": after_ids,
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
            trip_res = self.ngt_ranker.trip_ngt_breaker(reason, at)
            trip_res["experiment_state"] = self.ngt_experiment.read_state().serialize_ngt_state()
            return trip_res

    def reset_ngt_breaker(self, at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            reset_res = self.ngt_ranker.reset_ngt_breaker(at)
            # 复位评估：盘点保护期新课与新样本；新课全撤掉时返回空集安全状态而非报错。
            items = self.ngt_catalog.list_ngt_items()
            visibility = self.ngt_restriction.evaluate_ngt_items(items, at, None)
            bundle = self.ngt_telemetry.resolve_ngt_bundle(items, at)
            prot_eval = self.ngt_protection.evaluate_ngt_protection(
                items,
                visibility.ngt_visible_ids,
                bundle.ngt_signals,
                at,
            )
            eval_data = prot_eval.serialize_ngt_evaluation()
            reset_res["protection_reset_evaluation"] = eval_data
            reset_res["protection_reset_eval"] = eval_data
            reset_res["protection"] = eval_data
            reset_res["experiment_state"] = self.ngt_experiment.read_state().serialize_ngt_state()
            return reset_res

    def read_ngt_experiment_state(self) -> Dict[str, Any]:
        with self.ngt_lock:
            return {
                "state": self.ngt_experiment.read_state().serialize_ngt_state(),
                "config": self.ngt_experiment.config().serialize_ngt_config(),
                "breaker_tripped": self.ngt_ranker.is_ngt_breaker_tripped(),
            }

    def evaluate_ngt_guardrail(
        self,
        at: str,
        overrides: Optional[Dict[str, Any]] = None,
        apply: bool = False,
    ) -> Dict[str, Any]:
        with self.ngt_lock:
            readings = self.ngt_telemetry.list_ngt_points()
            summary = self.ngt_experiment.evaluate_guardrail(readings, at, overrides)
            state = self.ngt_experiment.read_state()
            if apply and summary.ngt_breached:
                state = self.ngt_experiment.observe_guardrail(summary, at)
            return {
                "at": at,
                "guardrail": summary.serialize_ngt_guardrail(),
                "state": state.serialize_ngt_state(),
                "applied": bool(apply),
            }

    def evaluate_ngt_protection(self, at: str, user_id: Optional[str] = None) -> Dict[str, Any]:
        with self.ngt_lock:
            items = self.ngt_catalog.list_ngt_items()
            visibility = self.ngt_restriction.evaluate_ngt_items(items, at, user_id)
            bundle = self.ngt_telemetry.resolve_ngt_bundle(items, at)
            eval_data = self.ngt_protection.evaluate_ngt_protection(
                items,
                visibility.ngt_visible_ids,
                bundle.ngt_signals,
                at,
            ).serialize_ngt_evaluation()
            return {"at": at, "protection": eval_data, "visibility": visibility.serialize_ngt_visibility()}

    def verify_ngt_receipt(self, receipt_id: str) -> Dict[str, Any]:
        with self.ngt_lock:
            chk = self.ngt_audit.verify_ngt_receipt(receipt_id)
            return chk.serialize_ngt_check()

    def submit_ngt_feedback(self, receipt_id: str, note: str, at: str) -> Dict[str, Any]:
        with self.ngt_lock:
            return self.ngt_audit.submit_ngt_feedback(receipt_id, note, at)


NightCoursePipelineConflictError = NightCourseCatalogConflictError
NightCoursePipelineStaleReceiptError = NightCourseStaleReceiptError

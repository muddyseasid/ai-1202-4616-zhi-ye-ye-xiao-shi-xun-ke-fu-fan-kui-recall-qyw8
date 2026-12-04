"""新课保护期评估：保护窗口判定、退选风险压住标记与复位样本盘点。

保护期内的新课仍保留冷启配额，但排位评分对退选风险施加更强的抑制系数；
保护期曝光以独立 ``protection`` cohort 记账，不进入原实验护栏。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.feedback_decay.contracts import NightCourseResolvedSignal, NightCourseTelemetryPoint
from nighttutor.feedback_decay.dropoff_model import ngt_classify_experiment_arm
from nighttutor.coldstart_reranker.contracts import NightCourseProtectionContext
from nighttutor.experiment_guard.config import NightCourseExperimentConfig, load_ngt_experiment_config
from nighttutor.experiment_guard.contracts import (
    NGT_PROTECTION_RESET_NO_NEW_COURSES,
    NGT_PROTECTION_RESET_NO_NEW_SAMPLES,
    NGT_PROTECTION_RESET_READY,
    NightCourseProtectionCourseView,
    NightCourseProtectionEvaluation,
)


def ngt_parse_iso(ngt_value: str) -> datetime:
    return datetime.fromisoformat(str(ngt_value).strip().replace("Z", "+00:00"))


def ngt_iso_add_days(ngt_value: str, ngt_days: int) -> str:
    return (ngt_parse_iso(ngt_value) + timedelta(days=int(ngt_days))).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def ngt_resolve_protection_window(
    class_item: NightCourseCatalogItem,
    config: NightCourseExperimentConfig,
) -> tuple[str, str]:
    """返回新课的 [protection_start, protection_end) 半开保护窗口。"""
    meta = class_item.ngt_meta or {}
    ngt_start = str(
        meta.get("protection_start") or meta.get("launched_at") or meta.get("launch_at")
        or config.ngt_protection_anchor
    ).strip()
    ngt_end = str(
        meta.get("protection_until") or meta.get("protected_until") or meta.get("protection_end") or ""
    ).strip()
    if not ngt_end:
        ngt_end = ngt_iso_add_days(ngt_start, config.ngt_protection_days)
    return ngt_start, ngt_end


class NightCourseProtectionService:
    def __init__(self, ngt_conn: Optional[sqlite3.Connection] = None) -> None:
        self._ngt_conn = ngt_conn

    def list_ngt_points(self) -> List[NightCourseTelemetryPoint]:
        if self._ngt_conn is None:
            return []
        rows = self._ngt_conn.execute(
            "SELECT course_id, ngt_obs_val, ngt_obs_unit, ngt_schema_ver, ngt_sampled_at, ngt_arrived_at, "
            "ngt_exp_arm, ngt_arm_impr, ngt_arm_fail FROM ngt_telemetry_feed "
            "ORDER BY ngt_sampled_at ASC, ngt_arrived_at ASC"
        ).fetchall()
        return [
            NightCourseTelemetryPoint(
                course_id=r[0],
                ngt_obs_val=float(r[1]),
                ngt_obs_unit=r[2],
                ngt_schema_ver=r[3],
                ngt_sampled_at=r[4],
                ngt_arrived_at=r[5],
                ngt_exp_arm=r[6] or "",
                ngt_arm_impr=int(r[7] or 0),
                ngt_arm_fail=int(r[8] or 0),
            )
            for r in rows
        ]

    def evaluate_ngt_protection(
        self,
        class_items: Sequence[NightCourseCatalogItem],
        visible_ids: Sequence[str],
        signals: Optional[Dict[str, NightCourseResolvedSignal]] = None,
        ngt_at: str = "2026-12-02T10:00:00Z",
        config: Optional[NightCourseExperimentConfig] = None,
        readings: Optional[Sequence[NightCourseTelemetryPoint]] = None,
    ) -> NightCourseProtectionEvaluation:
        ngt_cfg = config or load_ngt_experiment_config(self._ngt_conn)
        ngt_visible = set(visible_ids)
        ngt_signals = signals or {}
        ngt_readings = list(readings) if readings is not None else self.list_ngt_points()

        ngt_new_items = [it for it in class_items if it.course_is_new]
        ngt_new_ids = {it.course_id for it in ngt_new_items}

        ngt_sample_by_course: Dict[str, int] = {cid: 0 for cid in ngt_new_ids}
        ngt_prot_impr_by_course: Dict[str, int] = {cid: 0 for cid in ngt_new_ids}
        for obs in ngt_readings:
            if obs.course_id not in ngt_new_ids:
                continue
            if not (obs.ngt_sampled_at <= ngt_at and obs.ngt_arrived_at <= ngt_at):
                continue
            ngt_sample_by_course[obs.course_id] += 1
            if ngt_classify_experiment_arm(obs.ngt_exp_arm) == "protection":
                ngt_prot_impr_by_course[obs.course_id] += max(0, int(obs.ngt_arm_impr or 0))

        views: List[NightCourseProtectionCourseView] = []
        ngt_protected_n = 0
        ngt_selectable_new_n = 0
        ngt_new_sample_n = 0
        ngt_protection_exposure_n = 0
        for class_item in sorted(ngt_new_items, key=lambda x: x.course_id):
            ngt_start, ngt_end = ngt_resolve_protection_window(class_item, ngt_cfg)
            ngt_in_window = ngt_start <= ngt_at < ngt_end
            ngt_selectable = class_item.course_id in ngt_visible
            if ngt_selectable:
                ngt_selectable_new_n += 1
            if ngt_in_window:
                ngt_protected_n += 1
            ngt_sig = ngt_signals.get(class_item.course_id)
            ngt_risk_adj = (
                float(ngt_sig.ngt_canon_val) * float(ngt_sig.ngt_decay)
                if ngt_sig is not None else float(class_item.dropoff_penalty)
            )
            ngt_suppressed = bool(
                ngt_in_window and ngt_selectable
                and ngt_risk_adj >= ngt_cfg.ngt_protection_risk_suppress_threshold
            )
            ngt_sample_n = ngt_sample_by_course.get(class_item.course_id, 0)
            ngt_prot_impr = ngt_prot_impr_by_course.get(class_item.course_id, 0)
            # 复位评估的新样本只统计仍可选（未撤掉）的新课；新课全撤掉时聚合自然为 0。
            if ngt_selectable:
                ngt_new_sample_n += ngt_sample_n
                ngt_protection_exposure_n += ngt_prot_impr
            views.append(
                NightCourseProtectionCourseView(
                    course_id=class_item.course_id,
                    course_title=class_item.course_title,
                    skill_track=class_item.skill_track,
                    is_new=True,
                    protected_in_window=ngt_in_window,
                    protection_start=ngt_start,
                    protection_end=ngt_end,
                    selectable=ngt_selectable,
                    risk_adjusted=ngt_risk_adj,
                    risk_suppressed=ngt_suppressed,
                    sample_count=ngt_sample_n,
                    protection_exposures=ngt_prot_impr,
                )
            )

        ngt_active = ngt_protected_n > 0
        if not ngt_new_items or ngt_selectable_new_n == 0:
            ngt_status = NGT_PROTECTION_RESET_NO_NEW_COURSES
            ngt_message = (
                "所有新课均已撤掉（禁售/停开/目录回滚或移出可见集），"
                "复位评估没有可评估的新样本，复位按空集安全完成。"
            )
        elif ngt_new_sample_n == 0 and ngt_protection_exposure_n == 0:
            ngt_status = NGT_PROTECTION_RESET_NO_NEW_SAMPLES
            ngt_message = "新课仍在目录且可选，但保护期内尚无到达的曝光/退选样本，复位评估暂缺新样本。"
        else:
            ngt_status = NGT_PROTECTION_RESET_READY
            ngt_message = f"保护期复位评估完成：{ngt_selectable_new_n} 门可选新课，{ngt_new_sample_n} 条新样本。"

        return NightCourseProtectionEvaluation(
            ngt_at=ngt_at,
            ngt_protection_active=ngt_active,
            ngt_protection_days=ngt_cfg.ngt_protection_days,
            ngt_anchor=ngt_cfg.ngt_protection_anchor,
            ngt_new_catalog_count=len(ngt_new_items),
            ngt_selectable_new_count=ngt_selectable_new_n,
            ngt_protected_count=ngt_protected_n,
            ngt_new_sample_count=ngt_new_sample_n,
            ngt_protection_exposure_count=ngt_protection_exposure_n,
            ngt_status_code=ngt_status,
            ngt_message=ngt_message,
            ngt_courses=tuple(views),
        )

    def build_ranking_context(
        self,
        evaluation: NightCourseProtectionEvaluation,
        config: Optional[NightCourseExperimentConfig] = None,
    ) -> NightCourseProtectionContext:
        """把保护评估翻译为重排器使用的风险抑制上下文。"""
        ngt_cfg = config or load_ngt_experiment_config(self._ngt_conn)
        ngt_protected_ids = tuple(
            c.course_id for c in evaluation.ngt_courses
            if c.protected_in_window and c.selectable
        )
        ngt_window_end = {c.course_id: c.protection_end for c in evaluation.ngt_courses}
        return NightCourseProtectionContext(
            ngt_active=evaluation.ngt_protection_active and bool(ngt_protected_ids),
            ngt_risk_amp=max(1.0, float(ngt_cfg.ngt_protection_risk_amp)),
            ngt_suppress_threshold=float(ngt_cfg.ngt_protection_risk_suppress_threshold),
            ngt_protected_ids=ngt_protected_ids,
            ngt_window_end=ngt_window_end,
        )

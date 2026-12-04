"""实验分流状态机与新课保护期评估的数据契约。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


NGT_PHASE_RUNNING = "running"
NGT_PHASE_TRIPPED = "tripped"

NGT_PROTECTION_RESET_READY = "NGT_PROTECTION_RESET_READY"
NGT_PROTECTION_RESET_NO_NEW_COURSES = "NGT_PROTECTION_RESET_NO_NEW_COURSES"
NGT_PROTECTION_RESET_NO_NEW_SAMPLES = "NGT_PROTECTION_RESET_NO_NEW_SAMPLES"
NGT_PROTECTION_INACTIVE = "NGT_PROTECTION_INACTIVE"


@dataclass(frozen=True)
class NightCourseExperimentState:
    """原实验分流的熔断状态与状态纪元（epoch）。

    每次熔断（护栏自动或手工）与每次复位都会让 ``ngt_epoch`` 单调 +1；
    回执签发时绑定当时的 epoch，核验时与在线 epoch 比对，跨状态签发的回执一律拒绝。
    """

    ngt_phase: str = NGT_PHASE_RUNNING
    ngt_tripped: bool = False
    ngt_epoch: int = 0
    ngt_reason: str = ""
    ngt_updated_at: str = ""
    ngt_auto: bool = False
    ngt_guardrail: Dict[str, Any] = field(default_factory=dict)

    def serialize_ngt_state(self) -> Dict[str, Any]:
        return {
            "phase": self.ngt_phase,
            "tripped": self.ngt_tripped,
            "epoch": self.ngt_epoch,
            "reason": self.ngt_reason,
            "updated_at": self.ngt_updated_at,
            "auto_tripped": self.ngt_auto,
            "experiment_split_paused": self.ngt_tripped,
            "guardrail": dict(self.ngt_guardrail),
        }


@dataclass(frozen=True)
class NightCourseProtectionCourseView:
    course_id: str
    course_title: str
    skill_track: str
    is_new: bool
    protected_in_window: bool
    protection_start: str
    protection_end: str
    selectable: bool
    risk_adjusted: float
    risk_suppressed: bool
    sample_count: int = 0
    protection_exposures: int = 0

    def serialize_ngt_protection_course(self) -> Dict[str, Any]:
        return {
            "course_id": self.course_id,
            "title": self.course_title,
            "skill_track": self.skill_track,
            "is_new": self.is_new,
            "protected": self.protected_in_window,
            "protection_start": self.protection_start,
            "protection_end": self.protection_end,
            "selectable": self.selectable,
            "risk_adjusted_dropoff": round(self.risk_adjusted, 6),
            "risk_suppressed": self.risk_suppressed,
            "sample_count": self.sample_count,
            "protection_exposures": self.protection_exposures,
        }


@dataclass(frozen=True)
class NightCourseProtectionEvaluation:
    ngt_at: str
    ngt_protection_active: bool
    ngt_protection_days: int
    ngt_anchor: str
    ngt_new_catalog_count: int = 0
    ngt_selectable_new_count: int = 0
    ngt_protected_count: int = 0
    ngt_new_sample_count: int = 0
    ngt_protection_exposure_count: int = 0
    ngt_status_code: str = NGT_PROTECTION_INACTIVE
    ngt_message: str = ""
    ngt_courses: Tuple[NightCourseProtectionCourseView, ...] = field(default_factory=tuple)

    def serialize_ngt_evaluation(self) -> Dict[str, Any]:
        return {
            "at": self.ngt_at,
            "protection_active": self.ngt_protection_active,
            "protection_days": self.ngt_protection_days,
            "protection_anchor": self.ngt_anchor,
            "new_catalog_count": self.ngt_new_catalog_count,
            "selectable_new_count": self.ngt_selectable_new_count,
            "protected_count": self.ngt_protected_count,
            "new_sample_count": self.ngt_new_sample_count,
            "protection_exposure_count": self.ngt_protection_exposure_count,
            "status_code": self.ngt_status_code,
            "message": self.ngt_message,
            "has_new_samples": self.ngt_new_sample_count > 0 or self.ngt_protection_exposure_count > 0,
            "courses": [c.serialize_ngt_protection_course() for c in self.ngt_courses],
        }

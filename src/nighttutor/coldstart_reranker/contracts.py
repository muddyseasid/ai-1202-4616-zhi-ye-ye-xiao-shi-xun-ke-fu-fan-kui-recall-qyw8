from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class NightCourseProtectionContext:
    """保护期排位上下文：对窗口内可选新课施加更强的退选风险抑制系数。"""

    ngt_active: bool = False
    ngt_risk_amp: float = 2.0
    ngt_suppress_threshold: float = 0.15
    ngt_protected_ids: Tuple[str, ...] = field(default_factory=tuple)
    ngt_window_end: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class NightCourseRankedEntry:
    course_id: str
    course_title: str
    skill_track: str
    ngt_score: float
    ngt_prob: float
    ngt_sig_val: float
    ngt_sig_src: str
    ngt_fb_reason: str
    ngt_dec_reason: str
    ngt_ood: bool = False
    ngt_exp_arm: str = ""
    ngt_quote: str = ""
    ngt_qstart: int = -1
    ngt_qend: int = -1
    ngt_members: Tuple[str, ...] = field(default_factory=tuple)
    ngt_protected: bool = False
    ngt_risk_adjusted: float = 0.0
    ngt_risk_suppressed: bool = False
    ngt_protection_until: str = ""

    def serialize_ngt_entry(self) -> Dict[str, Any]:
        ngt_out: Dict[str, Any] = {
            "course_id": self.course_id,
            "title": self.course_title,
            "skill_track": self.skill_track,
            "final_score": round(self.ngt_score, 6),
            "calibrated_prob": round(self.ngt_prob, 6),
            "signal": {
                "value": round(self.ngt_sig_val, 6),
                "unit": "ratio",
                "source": self.ngt_sig_src,
                "fallback_reason": self.ngt_fb_reason,
            },
            "decision_reason": self.ngt_dec_reason,
            "ood_rejected": self.ngt_ood,
        }
        if self.ngt_exp_arm:
            ngt_out["assigned_arm"] = self.ngt_exp_arm
        if self.ngt_protected:
            ngt_out["protection"] = {
                "protected": True,
                "protection_until": self.ngt_protection_until,
                "risk_adjusted_dropoff": round(self.ngt_risk_adjusted, 6),
                "risk_suppressed": self.ngt_risk_suppressed,
                "ranking_policy": "NGT_PROTECTION_RISK_SUPPRESSED",
            }
        if self.ngt_quote:
            ngt_out["citation"] = {
                "quote": self.ngt_quote,
                "start": self.ngt_qstart,
                "end": self.ngt_qend,
            }
        if self.ngt_members:
            ngt_out["cluster_members"] = list(self.ngt_members)
        return ngt_out


@dataclass(frozen=True)
class NightCourseRankingPlan:
    ngt_outcome_code: str
    ngt_entries: Tuple[NightCourseRankedEntry, ...] = field(default_factory=tuple)
    ngt_quotas: Dict[str, int] = field(default_factory=dict)
    ngt_exp_arm: str = ""
    ngt_tripped: bool = False
    ngt_trip_msg: str = ""
    ngt_answer: str = ""

    def serialize_ngt_plan(self) -> Dict[str, Any]:
        return {
            "outcome_code": self.ngt_outcome_code,
            "course_slate": [e.serialize_ngt_entry() for e in self.ngt_entries],
            "quota_allocation": dict(self.ngt_quotas),
            "experiment_arm": self.ngt_exp_arm,
            "breaker_tripped": self.ngt_tripped,
            "breaker_reason": self.ngt_trip_msg,
            "grounded_answer": self.ngt_answer,
        }

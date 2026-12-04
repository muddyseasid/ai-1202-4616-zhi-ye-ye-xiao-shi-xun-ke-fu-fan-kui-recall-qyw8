from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class NightCourseTelemetryPoint:
    course_id: str
    ngt_obs_val: float
    ngt_obs_unit: str
    ngt_schema_ver: str
    ngt_sampled_at: str
    ngt_arrived_at: str
    ngt_exp_arm: str = ""
    ngt_arm_impr: int = 0
    ngt_arm_fail: int = 0

    def serialize_ngt_point(self) -> Dict[str, Any]:
        return {
            "course_id": self.course_id,
            "raw_value": self.ngt_obs_val,
            "unit": self.ngt_obs_unit,
            "schema_ver": self.ngt_schema_ver,
            "sampled_at": self.ngt_sampled_at,
            "ingested_at": self.ngt_arrived_at,
            "arm": self.ngt_exp_arm,
            "exposures": self.ngt_arm_impr,
            "failures": self.ngt_arm_fail,
        }


@dataclass(frozen=True)
class NightCourseResolvedSignal:
    course_id: str
    ngt_canon_val: float
    ngt_obs_unit: str
    ngt_zscore: float
    ngt_src_kind: str
    ngt_schema_ver: str
    ngt_fb_reason: str = ""
    ngt_decay: float = 1.0

    def serialize_ngt_signal(self) -> Dict[str, Any]:
        return {
            "course_id": self.course_id,
            "canonical_value": round(self.ngt_canon_val, 6),
            "unit": self.ngt_obs_unit,
            "z_score": round(self.ngt_zscore, 6),
            "source_kind": self.ngt_src_kind,
            "schema_ver": self.ngt_schema_ver,
            "fallback_reason": self.ngt_fb_reason,
            "decay_factor": round(self.ngt_decay, 6),
        }


@dataclass(frozen=True)
class NightCourseGuardrailSummary:
    ngt_ctrl_n: int = 0
    ngt_trt_n: int = 0
    ngt_trt_fail: int = 0
    ngt_chi2: float = 0.0
    ngt_fail_rate: float = 0.0
    ngt_breached: bool = False
    ngt_breach_msg: str = ""
    ngt_ctrl_fail: int = 0
    ngt_protection_n: int = 0
    ngt_protection_fail: int = 0
    ngt_late_excluded: int = 0
    ngt_ratio_skew: float = 0.0
    ngt_reason_codes: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_ngt_guardrail(self) -> Dict[str, Any]:
        return {
            "control_exposures": self.ngt_ctrl_n,
            "treatment_exposures": self.ngt_trt_n,
            "treatment_failures": self.ngt_trt_fail,
            "control_failures": self.ngt_ctrl_fail,
            "srm_chi2": round(self.ngt_chi2, 6),
            "ratio_skew": round(self.ngt_ratio_skew, 6),
            "failure_rate": round(self.ngt_fail_rate, 6),
            "protection_exposures": self.ngt_protection_n,
            "protection_failures": self.ngt_protection_fail,
            "late_samples_excluded": self.ngt_late_excluded,
            "breached": self.ngt_breached,
            "breach_reason": self.ngt_breach_msg,
            "reason_codes": list(self.ngt_reason_codes),
        }


@dataclass(frozen=True)
class NightCourseSignalBundle:
    ngt_tel_gen: int
    ngt_active_schema: str
    ngt_signals: Dict[str, NightCourseResolvedSignal] = field(default_factory=dict)
    ngt_guardrail: NightCourseGuardrailSummary = field(default_factory=NightCourseGuardrailSummary)

    def serialize_ngt_bundle(self) -> Dict[str, Any]:
        return {
            "telemetry_generation": self.ngt_tel_gen,
            "active_schema": self.ngt_active_schema,
            "signals": {k: v.serialize_ngt_signal() for k, v in sorted(self.ngt_signals.items())},
            "guardrail": self.ngt_guardrail.serialize_ngt_guardrail(),
        }

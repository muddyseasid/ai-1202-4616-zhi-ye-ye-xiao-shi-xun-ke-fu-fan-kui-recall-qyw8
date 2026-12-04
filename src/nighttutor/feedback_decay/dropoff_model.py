from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Dict, List, Sequence, Tuple

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.feedback_decay.contracts import (
    NightCourseGuardrailSummary,
    NightCourseResolvedSignal,
    NightCourseTelemetryPoint,
)

_NGT_PRI_UNIT = "ratio"
_NGT_ALT_UNIT = "pct"
_NGT_ALT_SCALE = Decimal("0.0100000000")

# TRAP-50 实验护栏阈值：卡方自由度 1、显著性 0.05 的临界值；试验组退选率上限默认 20%。
NGT_SRM_CHI2_THRESHOLD = 3.841458820694124
NGT_TREATMENT_DROPOFF_RATE_LIMIT = 0.20

_NGT_ARM_CONTROL_ALIASES = frozenset(
    {"control", "ctrl", "c", "a", "baseline", "control_group", "controlgroup", "对照组", "对照"}
)
_NGT_ARM_TREATMENT_ALIASES = frozenset(
    {
        "treatment", "trt", "t", "b", "experiment", "exp", "test", "treatment_group",
        "treatmentgroup", "试验组", "实验组", "实验",
    }
)
_NGT_ARM_PROTECTION_ALIASES = frozenset(
    {
        "protection", "protected", "protect", "new_protect", "new_protection",
        "new_explore", "coldstart", "cold_start", "explore", "protection_cohort",
        "保护期", "保护", "新课保护", "冷启",
    }
)


def ngt_normalize_arm(ngt_arm: str) -> str:
    return str(ngt_arm or "").strip().lower()


def ngt_classify_experiment_arm(ngt_arm: str) -> str:
    """把遥测分组标签归并为 control / treatment / protection / unknown 四个互斥 cohort。

    保护期曝光使用独立 cohort（protection），严禁混入原实验 control/treatment 样本；
    空分组或无分组语义的课程读数归为 unknown，不参与实验护栏聚合。
    """
    ngt_key = ngt_normalize_arm(ngt_arm)
    if not ngt_key:
        return "unknown"
    if ngt_key in _NGT_ARM_CONTROL_ALIASES:
        return "control"
    if ngt_key in _NGT_ARM_TREATMENT_ALIASES:
        return "treatment"
    if ngt_key in _NGT_ARM_PROTECTION_ALIASES:
        return "protection"
    if ngt_key.startswith("control") or ngt_key.startswith("ctrl"):
        return "control"
    if ngt_key.startswith(("treatment", "trt", "exp", "test")):
        return "treatment"
    if ngt_key.startswith(("protect", "cold", "explore", "new_")):
        return "protection"
    return "unknown"


def ngt_convert_to_canonical_unit(ngt_val: float, ngt_unit: str) -> Tuple[float, str]:
    ngt_cu = ngt_unit.strip()
    ngt_dv = Decimal(str(ngt_val))
    if ngt_cu == _NGT_PRI_UNIT:
        ngt_q = ngt_dv.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return float(ngt_q), _NGT_PRI_UNIT
    if ngt_cu == _NGT_ALT_UNIT:
        ngt_c = (ngt_dv * _NGT_ALT_SCALE).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return float(ngt_c), _NGT_PRI_UNIT
    raise ValueError(f"NGT_UNSUPPORTED_UNIT: {ngt_cu}")


def ngt_welford_standardize(ngt_vals: Dict[str, float], ngt_eps: float = 1e-9) -> Dict[str, float]:
    if not ngt_vals:
        return {}
    ngt_keys = sorted(ngt_vals)
    ngt_n = 0
    ngt_mu = 0.0
    ngt_m2 = 0.0
    for ngt_k in ngt_keys:
        ngt_x = float(ngt_vals[ngt_k])
        ngt_n += 1
        ngt_d1 = ngt_x - ngt_mu
        ngt_mu += ngt_d1 / ngt_n
        ngt_d2 = ngt_x - ngt_mu
        ngt_m2 += ngt_d1 * ngt_d2
    ngt_var = max(0.0, ngt_m2 / ngt_n)
    ngt_den = math.sqrt(ngt_var + ngt_eps)
    return {ngt_k: (float(ngt_vals[ngt_k]) - ngt_mu) / ngt_den for ngt_k in ngt_keys}


def ngt_time_decay(ngt_samp_iso: str, ngt_at: str, ngt_hl_h: float = 24.0) -> float:
    ngt_t0 = datetime.fromisoformat(ngt_samp_iso.replace("Z", "+00:00"))
    ngt_t1 = datetime.fromisoformat(ngt_at.replace("Z", "+00:00"))
    ngt_age = max(0.0, (ngt_t1 - ngt_t0).total_seconds() / 3600.0)
    return math.exp(-math.log(2.0) * ngt_age / max(1.0, ngt_hl_h))


def ngt_compute_srm_guardrail(
    ngt_readings: Sequence[NightCourseTelemetryPoint],
    ngt_at: str,
    *,
    ngt_chi2_threshold: float = NGT_SRM_CHI2_THRESHOLD,
    ngt_dropoff_limit: float = NGT_TREATMENT_DROPOFF_RATE_LIMIT,
    ngt_min_arm_exposures: int = 1,
) -> NightCourseGuardrailSummary:
    """TRAP-50：按双时点（采样/到达）口径聚合两组曝光并检测 SRM 偏斜与试验组退选超限。

    - 晚到样本（``sampled_at > at`` 或 ``arrived_at > at``）在到达前一律不计入护栏；
    - 仅 ``control`` / ``treatment`` 两个原实验臂参与 SRM 与退选率计算；
    - ``protection`` 保护期 cohort 单独计数，绝不混入原实验样本；
    - 任一条件命中即 ``ngt_breached=True`` 并给出可读原因码与明细。
    """
    ngt_ctrl_n = 0
    ngt_trt_n = 0
    ngt_ctrl_fail = 0
    ngt_trt_fail = 0
    ngt_prot_n = 0
    ngt_prot_fail = 0
    ngt_late_excluded = 0

    for ngt_obs in ngt_readings:
        if not (ngt_obs.ngt_sampled_at <= ngt_at and ngt_obs.ngt_arrived_at <= ngt_at):
            ngt_late_excluded += 1
            continue
        ngt_cohort = ngt_classify_experiment_arm(ngt_obs.ngt_exp_arm)
        ngt_impr = max(0, int(ngt_obs.ngt_arm_impr or 0))
        ngt_fail = max(0, int(ngt_obs.ngt_arm_fail or 0))
        if ngt_cohort == "control":
            ngt_ctrl_n += ngt_impr
            ngt_ctrl_fail += ngt_fail
        elif ngt_cohort == "treatment":
            ngt_trt_n += ngt_impr
            ngt_trt_fail += ngt_fail
        elif ngt_cohort == "protection":
            ngt_prot_n += ngt_impr
            ngt_prot_fail += ngt_fail

    ngt_total = ngt_ctrl_n + ngt_trt_n
    ngt_chi2 = 0.0
    if ngt_total > 0:
        ngt_expected = ngt_total / 2.0
        ngt_chi2 = (
            (ngt_ctrl_n - ngt_expected) ** 2 + (ngt_trt_n - ngt_expected) ** 2
        ) / ngt_expected
    if min(ngt_ctrl_n, ngt_trt_n) > 0:
        ngt_ratio_skew = max(ngt_ctrl_n, ngt_trt_n) / float(min(ngt_ctrl_n, ngt_trt_n))
    elif ngt_total > 0:
        ngt_ratio_skew = float("inf")
    else:
        ngt_ratio_skew = 0.0

    ngt_fail_rate = (ngt_trt_fail / float(ngt_trt_n)) if ngt_trt_n > 0 else 0.0

    ngt_codes: List[str] = []
    ngt_msgs: List[str] = []
    if ngt_total >= 2 and ngt_chi2 >= float(ngt_chi2_threshold):
        ngt_codes.append("NGT_SRM_RATIO_SKEW")
        ngt_msgs.append(
            f"NGT_SRM_RATIO_SKEW: srm_chi2={ngt_chi2:.4f}>=threshold={float(ngt_chi2_threshold):.4f} "
            f"control_exposures={ngt_ctrl_n}, treatment_exposures={ngt_trt_n}, ratio_skew={ngt_ratio_skew:.3f}"
        )
    if ngt_trt_n >= max(1, int(ngt_min_arm_exposures)) and ngt_fail_rate > float(ngt_dropoff_limit):
        ngt_codes.append("NGT_TREATMENT_DROPOFF_LIMIT")
        ngt_msgs.append(
            f"NGT_TREATMENT_DROPOFF_LIMIT: failure_rate={ngt_fail_rate:.4f}>"
            f"limit={float(ngt_dropoff_limit):.4f}, treatment_exposures={ngt_trt_n}, "
            f"treatment_failures={ngt_trt_fail}"
        )

    return NightCourseGuardrailSummary(
        ngt_ctrl_n=ngt_ctrl_n,
        ngt_trt_n=ngt_trt_n,
        ngt_trt_fail=ngt_trt_fail,
        ngt_chi2=ngt_chi2,
        ngt_fail_rate=ngt_fail_rate,
        ngt_breached=bool(ngt_codes),
        ngt_breach_msg=" | ".join(ngt_msgs),
        ngt_ctrl_fail=ngt_ctrl_fail,
        ngt_protection_n=ngt_prot_n,
        ngt_protection_fail=ngt_prot_fail,
        ngt_late_excluded=ngt_late_excluded,
        ngt_ratio_skew=0.0 if math.isinf(ngt_ratio_skew) else ngt_ratio_skew,
        ngt_reason_codes=tuple(ngt_codes),
    )


def ngt_resolve_point_in_time_signals(
    class_items: Sequence[NightCourseCatalogItem],
    ngt_readings: Sequence[NightCourseTelemetryPoint],
    ngt_at: str,
) -> Dict[str, NightCourseResolvedSignal]:
    ngt_latest: Dict[str, NightCourseTelemetryPoint] = {}
    ngt_late = set()
    for ngt_obs in ngt_readings:
        if ngt_obs.ngt_sampled_at <= ngt_at and ngt_obs.ngt_arrived_at <= ngt_at:
            ngt_prev = ngt_latest.get(ngt_obs.course_id)
            if ngt_prev is None or (ngt_obs.ngt_sampled_at, ngt_obs.ngt_arrived_at) >= (ngt_prev.ngt_sampled_at, ngt_prev.ngt_arrived_at):
                ngt_latest[ngt_obs.course_id] = ngt_obs
        else:
            ngt_late.add(ngt_obs.course_id)

    ngt_nums: Dict[str, float] = {}
    ngt_st: Dict[str, Tuple[str, str, str, float]] = {}
    for class_item in sorted(class_items, key=lambda x: x.course_id):
        ngt_obs = ngt_latest.get(class_item.course_id)
        if ngt_obs is not None:
            try:
                ngt_cv, _ = ngt_convert_to_canonical_unit(ngt_obs.ngt_obs_val, ngt_obs.ngt_obs_unit)
                ngt_dc = ngt_time_decay(ngt_obs.ngt_sampled_at, ngt_at)
                ngt_nums[class_item.course_id] = ngt_cv
                ngt_st[class_item.course_id] = ("telemetry_live", ngt_obs.ngt_schema_ver, "", ngt_dc)
                continue
            except ValueError:
                pass
        ngt_fbr = "NGT_TELEMETRY_LATE_FALLBACK" if class_item.course_id in ngt_late else "NGT_CATALOG_NOMINAL_FALLBACK"
        ngt_nums[class_item.course_id] = float(class_item.dropoff_penalty)
        ngt_st[class_item.course_id] = ("catalog_fallback", "nominal", ngt_fbr, 1.0)

    ngt_zmap = ngt_welford_standardize(ngt_nums)
    ngt_res: Dict[str, NightCourseResolvedSignal] = {}
    for ngt_iid in sorted(ngt_nums):
        ngt_sk, ngt_sv, ngt_fb, ngt_dc = ngt_st[ngt_iid]
        ngt_res[ngt_iid] = NightCourseResolvedSignal(
            course_id=ngt_iid,
            ngt_canon_val=ngt_nums[ngt_iid],
            ngt_obs_unit=_NGT_PRI_UNIT,
            ngt_zscore=ngt_zmap.get(ngt_iid, 0.0),
            ngt_src_kind=ngt_sk,
            ngt_schema_ver=ngt_sv,
            ngt_fb_reason=ngt_fb,
            ngt_decay=ngt_dc,
        )
    return ngt_res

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
) -> NightCourseGuardrailSummary:
    _ = (ngt_readings, ngt_at)
    return NightCourseGuardrailSummary()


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

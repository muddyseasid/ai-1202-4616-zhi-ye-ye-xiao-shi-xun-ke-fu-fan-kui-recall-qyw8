"""实验护栏评估门面：把 M5 的 SRM/退选护栏计算与本包配置装配在一起，供编排与测试直接调用。"""

from __future__ import annotations

import sqlite3
from typing import Any, Dict, Optional, Sequence

from nighttutor.feedback_decay.contracts import NightCourseGuardrailSummary, NightCourseTelemetryPoint
from nighttutor.feedback_decay.dropoff_model import (
    ngt_classify_experiment_arm,
    ngt_compute_srm_guardrail,
    ngt_normalize_arm,
)
from nighttutor.experiment_guard.config import NightCourseExperimentConfig, load_ngt_experiment_config

__all__ = [
    "evaluate_experiment_guardrail",
    "ngt_classify_experiment_arm",
    "ngt_normalize_arm",
]


def evaluate_experiment_guardrail(
    readings: Sequence[NightCourseTelemetryPoint],
    ngt_at: str,
    conn: Optional[sqlite3.Connection] = None,
    config: Optional[NightCourseExperimentConfig] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> NightCourseGuardrailSummary:
    """按到达时点口径评估两组曝光 SRM 偏斜与试验组退选率，保护期 cohort 独立排除。"""
    ngt_cfg = config or load_ngt_experiment_config(conn, overrides)
    return ngt_compute_srm_guardrail(readings, ngt_at, **ngt_cfg.guardrail_kwargs())

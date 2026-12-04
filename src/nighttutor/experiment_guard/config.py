"""实验分流护栏与新课保护期的可调配置（标准库 + 可选 JSON/环境变量/运行态覆盖）。"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from nighttutor.feedback_decay.dropoff_model import (
    NGT_SRM_CHI2_THRESHOLD,
    NGT_TREATMENT_DROPOFF_RATE_LIMIT,
)

NGT_EXPERIMENT_CONFIG_STATE_KEY = "ngt_experiment_config"
NGT_DEFAULT_PROTECTION_DAYS = 14
NGT_DEFAULT_PROTECTION_RISK_AMP = 2.0
NGT_DEFAULT_PROTECTION_RISK_SUPPRESS_THRESHOLD = 0.15
NGT_DEFAULT_PROTECTION_ANCHOR = "2026-12-01T00:00:00Z"
NGT_DEFAULT_ARM_SALT = "nighttutor-experiment"


@dataclass(frozen=True)
class NightCourseExperimentConfig:
    ngt_srm_chi2_threshold: float = NGT_SRM_CHI2_THRESHOLD
    ngt_dropoff_rate_limit: float = NGT_TREATMENT_DROPOFF_RATE_LIMIT
    ngt_min_arm_exposures: int = 1
    ngt_protection_days: int = NGT_DEFAULT_PROTECTION_DAYS
    ngt_protection_risk_amp: float = NGT_DEFAULT_PROTECTION_RISK_AMP
    ngt_protection_risk_suppress_threshold: float = NGT_DEFAULT_PROTECTION_RISK_SUPPRESS_THRESHOLD
    ngt_protection_anchor: str = NGT_DEFAULT_PROTECTION_ANCHOR
    ngt_arm_salt: str = NGT_DEFAULT_ARM_SALT

    def guardrail_kwargs(self) -> Dict[str, Any]:
        return {
            "ngt_chi2_threshold": self.ngt_srm_chi2_threshold,
            "ngt_dropoff_limit": self.ngt_dropoff_rate_limit,
            "ngt_min_arm_exposures": self.ngt_min_arm_exposures,
        }

    def serialize_ngt_config(self) -> Dict[str, Any]:
        return {
            "srm_chi2_threshold": self.ngt_srm_chi2_threshold,
            "treatment_dropoff_rate_limit": self.ngt_dropoff_rate_limit,
            "min_arm_exposures": self.ngt_min_arm_exposures,
            "protection_days": self.ngt_protection_days,
            "protection_risk_amp": self.ngt_protection_risk_amp,
            "protection_risk_suppress_threshold": self.ngt_protection_risk_suppress_threshold,
            "protection_anchor": self.ngt_protection_anchor,
            "arm_assignment_seed_salt": self.ngt_arm_salt,
        }


def ngt_repo_root() -> Path:
    """返回仓库根目录。

    本文件位于 ``src/nighttutor/experiment_guard/config.py``，
    向上依次为 experiment_guard / nighttutor / src / 仓库根，故取 ``parents[3]``。
    """
    return Path(__file__).resolve().parents[3]


def _ngt_read_json_config() -> Dict[str, Any]:
    explicit = os.environ.get("NIGHTTUTOR_EXPERIMENT_CONFIG", "").strip()
    candidates = [Path(explicit)] if explicit else [ngt_repo_root() / "configs" / "experiment_guard.json"]
    for ngt_path in candidates:
        try:
            if ngt_path.is_file():
                payload = json.loads(ngt_path.read_text(encoding="utf-8"))
                if isinstance(payload, dict):
                    return payload
        except (OSError, ValueError):
            continue
    return {}


def _ngt_read_state_config(ngt_conn: Optional[sqlite3.Connection]) -> Dict[str, Any]:
    if ngt_conn is None:
        return {}
    try:
        row = ngt_conn.execute(
            "SELECT ngt_state_json FROM ngt_runtime_state WHERE ngt_state_key = ?",
            (NGT_EXPERIMENT_CONFIG_STATE_KEY,),
        ).fetchone()
    except sqlite3.Error:
        return {}
    if not row:
        return {}
    try:
        payload = json.loads(str(row[0]))
    except (ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


_ENV_CASTS = {
    "srm_chi2_threshold": ("NIGHTTUTOR_SRM_CHI2_THRESHOLD", float),
    "treatment_dropoff_rate_limit": ("NIGHTTUTOR_DROPOFF_RATE_LIMIT", float),
    "min_arm_exposures": ("NIGHTTUTOR_MIN_ARM_EXPOSURES", int),
    "protection_days": ("NIGHTTUTOR_PROTECTION_DAYS", int),
    "protection_risk_amp": ("NIGHTTUTOR_PROTECTION_RISK_AMP", float),
    "protection_risk_suppress_threshold": ("NIGHTTUTOR_PROTECTION_RISK_SUPPRESS_THRESHOLD", float),
    "protection_anchor": ("NIGHTTUTOR_PROTECTION_ANCHOR", str),
    "arm_assignment_seed_salt": ("NIGHTTUTOR_ARM_SALT", str),
}

_CONFIG_FIELD_MAP = {
    "srm_chi2_threshold": "ngt_srm_chi2_threshold",
    "treatment_dropoff_rate_limit": "ngt_dropoff_rate_limit",
    "min_arm_exposures": "ngt_min_arm_exposures",
    "protection_days": "ngt_protection_days",
    "protection_risk_amp": "ngt_protection_risk_amp",
    "protection_risk_suppress_threshold": "ngt_protection_risk_suppress_threshold",
    "protection_anchor": "ngt_protection_anchor",
    "arm_assignment_seed_salt": "ngt_arm_salt",
}

_OVERRIDE_KEY_ALIASES = {
    "chi2_threshold": "srm_chi2_threshold",
    "srm_chi2": "srm_chi2_threshold",
    "dropoff_rate_limit": "treatment_dropoff_rate_limit",
    "failure_rate_limit": "treatment_dropoff_rate_limit",
    "ngt_chi2_threshold": "srm_chi2_threshold",
    "ngt_dropoff_limit": "treatment_dropoff_rate_limit",
    "ngt_dropoff_rate_limit": "treatment_dropoff_rate_limit",
    "risk_amp": "protection_risk_amp",
    "risk_suppress_threshold": "protection_risk_suppress_threshold",
}


def load_ngt_experiment_config(
    ngt_conn: Optional[sqlite3.Connection] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> NightCourseExperimentConfig:
    """按 默认值 < configs/experiment_guard.json < 运行态台账 < 环境变量 < 单次请求覆盖 的优先级装配配置。"""
    raw: Dict[str, Any] = {}
    raw.update(_ngt_read_json_config())
    raw.update(_ngt_read_state_config(ngt_conn))
    for ngt_key, (ngt_env, ngt_cast) in _ENV_CASTS.items():
        ngt_val = os.environ.get(ngt_env, "").strip()
        if ngt_val:
            try:
                raw[ngt_key] = ngt_cast(ngt_val)
            except (ValueError, TypeError):
                pass
    if overrides:
        for ngt_key, ngt_val in overrides.items():
            if ngt_val is None:
                continue
            ngt_canon_key = _OVERRIDE_KEY_ALIASES.get(str(ngt_key), str(ngt_key))
            mapped = _CONFIG_FIELD_MAP.get(ngt_canon_key, ngt_canon_key)
            if mapped in NightCourseExperimentConfig.__dataclass_fields__:
                raw[ngt_canon_key] = ngt_val

    kwargs: Dict[str, Any] = {}
    for ngt_key, ngt_field in _CONFIG_FIELD_MAP.items():
        if ngt_key in raw:
            kwargs[ngt_field] = raw[ngt_key]
    return NightCourseExperimentConfig(**kwargs)

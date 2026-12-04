"""原实验分流护栏编排服务：护栏判定 → 熔断状态推进 → 分流臂指派。"""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any, Dict, Optional, Sequence

from nighttutor.feedback_decay.contracts import NightCourseGuardrailSummary, NightCourseTelemetryPoint
from nighttutor.feedback_decay.dropoff_model import ngt_compute_srm_guardrail
from nighttutor.experiment_guard.config import NightCourseExperimentConfig, load_ngt_experiment_config
from nighttutor.experiment_guard.contracts import NightCourseExperimentState
from nighttutor.experiment_guard.state import (
    read_ngt_experiment_state,
    refresh_ngt_guardrail_snapshot,
    transition_ngt_experiment_state,
)

NGT_ARM_CONTROL = "control"
NGT_ARM_TREATMENT = "treatment"


class NightCourseExperimentService:
    def __init__(self, ngt_conn: Optional[sqlite3.Connection] = None) -> None:
        self._ngt_conn = ngt_conn

    def config(self, overrides: Optional[Dict[str, Any]] = None) -> NightCourseExperimentConfig:
        return load_ngt_experiment_config(self._ngt_conn, overrides)

    def read_state(self) -> NightCourseExperimentState:
        if self._ngt_conn is None:
            return NightCourseExperimentState()
        return read_ngt_experiment_state(self._ngt_conn)

    def current_epoch(self) -> int:
        return self.read_state().ngt_epoch

    def evaluate_guardrail(
        self,
        readings: Sequence[NightCourseTelemetryPoint],
        ngt_at: str,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> NightCourseGuardrailSummary:
        ngt_cfg = self.config(overrides)
        return ngt_compute_srm_guardrail(
            readings,
            ngt_at,
            **ngt_cfg.guardrail_kwargs(),
        )

    def observe_guardrail(
        self,
        guardrail: NightCourseGuardrailSummary,
        ngt_at: str,
    ) -> NightCourseExperimentState:
        """根据本次请求时点的护栏摘要推进熔断状态。

        - 护栏命中且当前未熔断：自动熔断并推进 epoch（本请求随后签发的回执绑定新 epoch）；
        - 已熔断（自动或手工）：仅刷新护栏快照，不再重复推进 epoch；
        - 未命中且处于运行态：保持运行。熔断后的恢复必须显式复位，护栏不会自动放行分流。
        """
        ngt_snapshot = guardrail.serialize_ngt_guardrail()
        ngt_current = self.read_state()
        if guardrail.ngt_breached:
            if not ngt_current.ngt_tripped:
                if self._ngt_conn is None:
                    return NightCourseExperimentState(
                        ngt_phase="tripped", ngt_tripped=True, ngt_epoch=ngt_current.ngt_epoch + 1,
                        ngt_reason=guardrail.ngt_breach_msg, ngt_updated_at=ngt_at,
                        ngt_auto=True, ngt_guardrail=ngt_snapshot,
                    )
                return transition_ngt_experiment_state(
                    self._ngt_conn,
                    ngt_tripped=True,
                    ngt_reason=guardrail.ngt_breach_msg or "NGT_GUARDRAIL_BREACH",
                    ngt_at=ngt_at,
                    ngt_auto=True,
                    ngt_guardrail=ngt_snapshot,
                )
            if self._ngt_conn is not None:
                return refresh_ngt_guardrail_snapshot(self._ngt_conn, ngt_snapshot, ngt_at)
            return ngt_current
        return ngt_current

    def trip(self, ngt_reason: str, ngt_at: str) -> NightCourseExperimentState:
        """手工熔断：每次动作推进 epoch，使上一状态签发的回执全部失效。"""
        if self._ngt_conn is None:
            return NightCourseExperimentState(
                ngt_phase="tripped", ngt_tripped=True, ngt_epoch=self.read_state().ngt_epoch + 1,
                ngt_reason=ngt_reason, ngt_updated_at=ngt_at, ngt_auto=False,
            )
        return transition_ngt_experiment_state(
            self._ngt_conn,
            ngt_tripped=True,
            ngt_reason=ngt_reason or "NGT_MANUAL_TRIP",
            ngt_at=ngt_at,
            ngt_auto=False,
        )

    def reset(self, ngt_at: str) -> NightCourseExperimentState:
        """显式复位：恢复原实验分流并推进 epoch，旧状态回执随之失效。"""
        if self._ngt_conn is None:
            return NightCourseExperimentState(
                ngt_phase="running", ngt_tripped=False, ngt_epoch=self.read_state().ngt_epoch + 1,
                ngt_reason="", ngt_updated_at=ngt_at,
            )
        return transition_ngt_experiment_state(
            self._ngt_conn,
            ngt_tripped=False,
            ngt_reason="",
            ngt_at=ngt_at,
            ngt_auto=False,
        )

    def assign_arm(
        self,
        subject_id: str = "",
        layer: str = "",
        state: Optional[NightCourseExperimentState] = None,
        config: Optional[NightCourseExperimentConfig] = None,
    ) -> str:
        """原实验分流臂指派。

        熔断/暂停期间一律返回 ``control``（暂停原实验分流，不再向试验组放流量）；
        运行态按 ``layer + subject_id`` 做稳定哈希 50/50 指派，同一主体在同一层结果恒定。
        无主体标识时默认落入 ``control``，保证匿名入口行为可预期。
        """
        ngt_state = state or self.read_state()
        if ngt_state.ngt_tripped:
            return NGT_ARM_CONTROL
        ngt_subject = str(subject_id or "").strip()
        if not ngt_subject:
            return NGT_ARM_CONTROL
        ngt_cfg = config or self.config()
        ngt_seed = f"{ngt_cfg.ngt_arm_salt}|{str(layer or 'default-layer')}|{ngt_subject}"
        ngt_digest = hashlib.sha256(ngt_seed.encode("utf-8")).hexdigest()
        return NGT_ARM_TREATMENT if int(ngt_digest[:8], 16) % 2 == 1 else NGT_ARM_CONTROL

"""实验熔断状态与状态纪元（epoch）的 SQLite 持久化助手。

规范状态文档存于 ``ngt_runtime_state.ngt_experiment_state``；同时把熔断开关镜像写入
既有 ``ngt_experiment_breaker`` 键，保证 ``NightCourseRankerService.is_ngt_breaker_tripped``
与健康检查口径保持一致。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, Optional

from nighttutor.experiment_guard.contracts import (
    NGT_PHASE_RUNNING,
    NGT_PHASE_TRIPPED,
    NightCourseExperimentState,
)

NGT_EXPERIMENT_STATE_KEY = "ngt_experiment_state"
NGT_BREAKER_KEY = "ngt_experiment_breaker"


def read_ngt_experiment_state(ngt_conn: sqlite3.Connection) -> NightCourseExperimentState:
    """读取当前实验状态；无台账时回退到旧熔断键，再缺省为 running/epoch=0。"""
    row = ngt_conn.execute(
        "SELECT ngt_state_json, ngt_updated_at FROM ngt_runtime_state WHERE ngt_state_key = ?",
        (NGT_EXPERIMENT_STATE_KEY,),
    ).fetchone()
    if row is not None:
        try:
            doc = json.loads(str(row[0]))
        except (ValueError, TypeError):
            doc = {}
        return NightCourseExperimentState(
            ngt_phase=str(doc.get("phase", NGT_PHASE_RUNNING)),
            ngt_tripped=bool(doc.get("tripped", False)),
            ngt_epoch=int(doc.get("epoch", 0)),
            ngt_reason=str(doc.get("reason", "")),
            ngt_updated_at=str(doc.get("updated_at", row[1] or "")),
            ngt_auto=bool(doc.get("auto_tripped", False)),
            ngt_guardrail=doc.get("guardrail") if isinstance(doc.get("guardrail"), dict) else {},
        )
    breaker_row = ngt_conn.execute(
        "SELECT ngt_state_json FROM ngt_runtime_state WHERE ngt_state_key = ?",
        (NGT_BREAKER_KEY,),
    ).fetchone()
    if breaker_row is not None:
        try:
            bdoc = json.loads(str(breaker_row[0]))
        except (ValueError, TypeError):
            bdoc = {}
        tripped = bool(bdoc.get("tripped", False))
        return NightCourseExperimentState(
            ngt_phase=NGT_PHASE_TRIPPED if tripped else NGT_PHASE_RUNNING,
            ngt_tripped=tripped,
            ngt_epoch=0,
            ngt_reason=str(bdoc.get("reason", "")),
        )
    return NightCourseExperimentState()


def current_ngt_state_epoch(ngt_conn: sqlite3.Connection) -> int:
    return read_ngt_experiment_state(ngt_conn).ngt_epoch


def _upsert_state_row(
    ngt_conn: sqlite3.Connection,
    ngt_key: str,
    ngt_doc: Dict[str, Any],
    ngt_at: str,
) -> None:
    ngt_conn.execute(
        "INSERT INTO ngt_runtime_state (ngt_state_key, ngt_state_json, ngt_updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(ngt_state_key) DO UPDATE SET ngt_state_json=excluded.ngt_state_json, "
        "ngt_updated_at=excluded.ngt_updated_at",
        (ngt_key, json.dumps(ngt_doc, ensure_ascii=False), ngt_at),
    )


def transition_ngt_experiment_state(
    ngt_conn: sqlite3.Connection,
    *,
    ngt_tripped: bool,
    ngt_reason: str,
    ngt_at: str,
    ngt_auto: bool = False,
    ngt_guardrail: Optional[Dict[str, Any]] = None,
    ngt_bump_epoch: bool = True,
) -> NightCourseExperimentState:
    """在一个事务内推进状态机并返回新状态。

    熔断/复位每次状态动作都令 epoch 单调 +1（``ngt_bump_epoch=False`` 仅用于刷新快照）；
    旧回执绑定的 epoch 与新 epoch 不一致，核验即拒绝。
    """
    ngt_current = read_ngt_experiment_state(ngt_conn)
    ngt_epoch = ngt_current.ngt_epoch + 1 if ngt_bump_epoch else ngt_current.ngt_epoch
    ngt_phase = NGT_PHASE_TRIPPED if ngt_tripped else NGT_PHASE_RUNNING
    ngt_guard = ngt_guardrail if ngt_guardrail is not None else ngt_current.ngt_guardrail
    ngt_doc = {
        "phase": ngt_phase,
        "tripped": bool(ngt_tripped),
        "epoch": int(ngt_epoch),
        "reason": ngt_reason or "",
        "updated_at": ngt_at,
        "auto_tripped": bool(ngt_auto),
        "guardrail": dict(ngt_guard),
    }
    ngt_breaker_doc = {"tripped": bool(ngt_tripped), "reason": ngt_reason or ""}
    with ngt_conn:
        _upsert_state_row(ngt_conn, NGT_EXPERIMENT_STATE_KEY, ngt_doc, ngt_at)
        _upsert_state_row(ngt_conn, NGT_BREAKER_KEY, ngt_breaker_doc, ngt_at)
    return NightCourseExperimentState(
        ngt_phase=ngt_phase,
        ngt_tripped=bool(ngt_tripped),
        ngt_epoch=int(ngt_epoch),
        ngt_reason=ngt_reason or "",
        ngt_updated_at=ngt_at,
        ngt_auto=bool(ngt_auto),
        ngt_guardrail=dict(ngt_guard),
    )


def refresh_ngt_guardrail_snapshot(
    ngt_conn: sqlite3.Connection,
    ngt_guardrail: Dict[str, Any],
    ngt_at: str,
) -> NightCourseExperimentState:
    """已处于熔断态时刷新最近一次护栏快照，不推进 epoch（不改变回执有效性）。"""
    ngt_current = read_ngt_experiment_state(ngt_conn)
    ngt_doc = ngt_current.serialize_ngt_state()
    ngt_doc["guardrail"] = dict(ngt_guardrail)
    ngt_doc["updated_at"] = ngt_at
    with ngt_conn:
        _upsert_state_row(ngt_conn, NGT_EXPERIMENT_STATE_KEY, ngt_doc, ngt_at)
    return read_ngt_experiment_state(ngt_conn)

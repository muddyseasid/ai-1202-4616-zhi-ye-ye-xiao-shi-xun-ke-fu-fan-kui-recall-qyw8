import json
import sqlite3
from typing import Any, Dict, Optional, Sequence

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.class_recall.contracts import NightCourseRecallResult
from nighttutor.feedback_decay.contracts import NightCourseSignalBundle
from nighttutor.coldstart_reranker.contracts import NightCourseRankingPlan
from nighttutor.coldstart_reranker.explore_quota import ngt_select_entries


class NightCourseRankerService:
    def __init__(self, ngt_conn: Optional[sqlite3.Connection] = None) -> None:
        self._ngt_conn = ngt_conn

    def is_ngt_breaker_tripped(self) -> bool:
        if self._ngt_conn is None:
            return False
        ngt_row = self._ngt_conn.execute(
            "SELECT ngt_state_json FROM ngt_runtime_state WHERE ngt_state_key = ?",
            ("ngt_experiment_breaker",),
        ).fetchone()
        return bool(json.loads(ngt_row[0]).get("tripped", False)) if ngt_row else False

    def trip_ngt_breaker(self, ngt_rsn: str, ngt_at: str) -> Dict[str, Any]:
        if self._ngt_conn is None:
            return {"tripped": True, "reason": ngt_rsn}
        ngt_doc = json.dumps({"tripped": True, "reason": ngt_rsn}, ensure_ascii=False)
        with self._ngt_conn:
            self._ngt_conn.execute(
                "INSERT INTO ngt_runtime_state (ngt_state_key, ngt_state_json, ngt_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(ngt_state_key) DO UPDATE SET ngt_state_json=excluded.ngt_state_json, ngt_updated_at=excluded.ngt_updated_at",
                ("ngt_experiment_breaker", ngt_doc, ngt_at),
            )
            self._ngt_conn.execute(
                "UPDATE ngt_edition_ledger SET ngt_generation = ngt_generation + 1, ngt_updated_at = ? WHERE ngt_domain_slot = ?",
                (ngt_at, "restriction"),
            )
        return {"tripped": True, "reason": ngt_rsn}

    def reset_ngt_breaker(self, ngt_at: str) -> Dict[str, Any]:
        if self._ngt_conn is None:
            return {"tripped": False}
        ngt_doc = json.dumps({"tripped": False, "reason": ""}, ensure_ascii=False)
        with self._ngt_conn:
            self._ngt_conn.execute(
                "INSERT INTO ngt_runtime_state (ngt_state_key, ngt_state_json, ngt_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(ngt_state_key) DO UPDATE SET ngt_state_json=excluded.ngt_state_json, ngt_updated_at=excluded.ngt_updated_at",
                ("ngt_experiment_breaker", ngt_doc, ngt_at),
            )
        return {"tripped": False}

    def rank_ngt_candidates(
        self,
        ngt_rec: NightCourseRecallResult,
        class_items: Sequence[NightCourseCatalogItem],
        ngt_bundle: NightCourseSignalBundle,
        ngt_limit: int = 5,
        ngt_subj: str = "",
        ngt_layer: str = "",
        ngt_at: str = "2026-12-02T10:00:00Z",
    ) -> NightCourseRankingPlan:
        if not ngt_rec.ngt_hits:
            ngt_ref = "NGT_REFUSED_NO_AUTHORIZED_EVIDENCE" if "feedback" == "dialog_rag" else ""
            return NightCourseRankingPlan(ngt_outcome_code=ngt_rec.ngt_status, ngt_entries=(), ngt_answer=ngt_ref)
        ngt_imap = {it.course_id: it for it in class_items}
        ngt_ents, ngt_qts = ngt_select_entries(ngt_rec.ngt_hits, ngt_imap, ngt_bundle.ngt_signals, ngt_limit=ngt_limit)
        return NightCourseRankingPlan(ngt_outcome_code=ngt_rec.ngt_status, ngt_entries=tuple(ngt_ents), ngt_quotas=ngt_qts)

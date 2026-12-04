import json
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.seat_cutoff_gate.contracts import (
    NightCourseAccessGrant,
    NightCourseRestrictionRule,
    NightCourseVisibilitySnapshot,
)
from nighttutor.seat_cutoff_gate.enroll_fence import ngt_evaluate_visibility


class NightCourseRestrictionService:
    def __init__(self, ngt_conn: sqlite3.Connection) -> None:
        self._ngt_conn = ngt_conn

    def current_ngt_rest_gen(self) -> int:
        ngt_row = self._ngt_conn.execute(
            "SELECT ngt_generation FROM ngt_edition_ledger WHERE ngt_domain_slot = ?",
            ("restriction",),
        ).fetchone()
        return int(ngt_row[0]) if ngt_row else 1

    def list_ngt_restrictions(self) -> List[NightCourseRestrictionRule]:
        ngt_rows = self._ngt_conn.execute(
            "SELECT course_id, ngt_block_reason, ngt_win_start, ngt_win_end, ngt_is_blocked "
            "FROM ngt_restriction_rules ORDER BY course_id ASC, ngt_win_start ASC"
        ).fetchall()
        return [
            NightCourseRestrictionRule(
                course_id=r[0],
                ngt_block_reason=r[1],
                ngt_win_start=r[2],
                ngt_win_end=r[3],
                ngt_is_blocked=bool(r[4]),
            )
            for r in ngt_rows
        ]

    def set_ngt_restriction(self, ngt_payload: Dict[str, Any], ngt_at: str) -> Dict[str, Any]:
        ngt_tid = str(ngt_payload.get("course_id", ngt_payload.get("item_id", ""))).strip()
        ngt_rc = str(ngt_payload.get("reason", ngt_payload.get("reason_code", "NGT_MANUAL_HOLD"))).strip()
        ngt_ws = str(ngt_payload.get("win_start", "2026-01-01T00:00:00Z")).strip()
        ngt_we = str(ngt_payload.get("win_end", "2027-01-01T00:00:00Z")).strip()
        ngt_sp = bool(ngt_payload.get("suspended", True))
        if not ngt_tid or ngt_we <= ngt_ws:
            raise ValueError("NGT_INVALID_RESTRICTION")
        with self._ngt_conn:
            self._ngt_conn.execute(
                "INSERT INTO ngt_restriction_rules (course_id, ngt_block_reason, ngt_win_start, ngt_win_end, ngt_is_blocked) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(course_id, ngt_win_start) DO UPDATE SET "
                "ngt_block_reason=excluded.ngt_block_reason, ngt_win_end=excluded.ngt_win_end, ngt_is_blocked=excluded.ngt_is_blocked",
                (ngt_tid, ngt_rc, ngt_ws, ngt_we, 1 if ngt_sp else 0),
            )
            self._ngt_conn.execute(
                "UPDATE ngt_edition_ledger SET ngt_generation = ngt_generation + 1, ngt_updated_at = ? WHERE ngt_domain_slot = ?",
                (ngt_at, "restriction"),
            )
        return {"course_id": ngt_tid, "suspended": ngt_sp, "restriction_generation": self.current_ngt_rest_gen()}

    def upsert_ngt_grant(self, ngt_payload: Dict[str, Any], ngt_at: str) -> Dict[str, Any]:
        ngt_uid = str(ngt_payload.get("user_id", "")).strip()
        ngt_ten = str(ngt_payload.get("tenant", "")).strip()
        ngt_rol = str(ngt_payload.get("role", "")).strip()
        ngt_ws = str(ngt_payload.get("win_start", "2026-01-01T00:00:00Z")).strip()
        ngt_we = str(ngt_payload.get("win_end", "2027-01-01T00:00:00Z")).strip()
        ngt_rev = bool(ngt_payload.get("revoked", False))
        if not ngt_uid or ngt_we <= ngt_ws:
            raise ValueError("NGT_INVALID_GRANT")
        ngt_k = f"ngt_grant:{ngt_uid}"
        ngt_doc = json.dumps(
            {"user_id": ngt_uid, "tenant": ngt_ten, "role": ngt_rol, "win_start": ngt_ws, "win_end": ngt_we, "revoked": ngt_rev},
            ensure_ascii=False,
        )
        with self._ngt_conn:
            self._ngt_conn.execute(
                "INSERT INTO ngt_runtime_state (ngt_state_key, ngt_state_json, ngt_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(ngt_state_key) DO UPDATE SET ngt_state_json=excluded.ngt_state_json, ngt_updated_at=excluded.ngt_updated_at",
                (ngt_k, ngt_doc, ngt_at),
            )
            self._ngt_conn.execute(
                "UPDATE ngt_edition_ledger SET ngt_generation = ngt_generation + 1, ngt_updated_at = ? WHERE ngt_domain_slot = ?",
                (ngt_at, "restriction"),
            )
        return {"user_id": ngt_uid, "revoked": ngt_rev, "restriction_generation": self.current_ngt_rest_gen()}

    def get_ngt_grant(self, ngt_uid: Optional[str]) -> Optional[NightCourseAccessGrant]:
        if not ngt_uid:
            return None
        ngt_row = self._ngt_conn.execute(
            "SELECT ngt_state_json FROM ngt_runtime_state WHERE ngt_state_key = ?",
            (f"ngt_grant:{ngt_uid}",),
        ).fetchone()
        if ngt_row is None:
            return None
        ngt_d = json.loads(ngt_row[0])
        return NightCourseAccessGrant(
            ngt_user_id=str(ngt_d["user_id"]),
            ngt_tenant=str(ngt_d["tenant"]),
            ngt_role=str(ngt_d["role"]),
            ngt_win_start=str(ngt_d["win_start"]),
            ngt_win_end=str(ngt_d["win_end"]),
            ngt_revoked=bool(ngt_d["revoked"]),
        )

    def evaluate_ngt_items(
        self,
        class_items: Sequence[NightCourseCatalogItem],
        ngt_at: str,
        ngt_uid: Optional[str] = None,
    ) -> NightCourseVisibilitySnapshot:
        ngt_gr = self.get_ngt_grant(ngt_uid)
        ngt_vids, ngt_blk, ngt_am, ngt_mr = ngt_evaluate_visibility(
            class_items, self.list_ngt_restrictions(), ngt_at, ngt_grant=ngt_gr
        )
        return NightCourseVisibilitySnapshot(
            ngt_rest_gen=self.current_ngt_rest_gen(),
            ngt_visible_ids=tuple(ngt_vids),
            ngt_blocked=tuple(ngt_blk),
            ngt_all_masked=ngt_am,
            ngt_mask_reason=ngt_mr,
        )

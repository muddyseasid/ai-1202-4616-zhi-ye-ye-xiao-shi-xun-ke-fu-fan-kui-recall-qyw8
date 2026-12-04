import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

from nighttutor.course_intent.contracts import NightCourseParsedQuery
from nighttutor.seat_cutoff_gate.contracts import NightCourseVisibilitySnapshot
from nighttutor.coldstart_reranker.contracts import NightCourseRankingPlan
from nighttutor.enrollment_receipt.contracts import NightCourseEditionVector, NightCourseReceiptCheck, EnrollReceipt
from nighttutor.enrollment_receipt.slate_audit import (
    ngt_atomic_write_json,
    ngt_build_receipt_id,
    ngt_compare_editions,
    ngt_compute_edition_digest,
)
from nighttutor.experiment_guard.state import current_ngt_state_epoch


class NightCourseStaleReceiptError(RuntimeError):
    def __init__(self, ngt_chk: NightCourseReceiptCheck) -> None:
        super().__init__(ngt_chk.ngt_block_reason)
        self.ngt_check = ngt_chk


class NightCourseAuditService:
    def __init__(self, ngt_conn: sqlite3.Connection) -> None:
        self._ngt_conn = ngt_conn

    def read_ngt_editions(self) -> NightCourseEditionVector:
        ngt_rows = self._ngt_conn.execute("SELECT ngt_domain_slot, ngt_generation FROM ngt_edition_ledger").fetchall()
        ngt_vals = {str(sl): int(gn) for sl, gn in ngt_rows}
        return NightCourseEditionVector(
            ngt_lex_g=ngt_vals.get("lexicon", 1),
            ngt_cat_g=ngt_vals.get("catalog", 1),
            ngt_res_g=ngt_vals.get("restriction", 1),
            ngt_tel_g=ngt_vals.get("telemetry", 1),
        )

    def issue_ngt_receipt(
        self,
        ngt_parsed: NightCourseParsedQuery,
        ngt_vis: NightCourseVisibilitySnapshot,
        ngt_plan: NightCourseRankingPlan,
        ngt_cat_gen: int,
        ngt_tel_gen: int,
        ngt_at: str,
        ngt_export: Optional[Path] = None,
        ngt_state_epoch: Optional[int] = None,
    ) -> EnrollReceipt:
        ngt_editions = NightCourseEditionVector(
            ngt_lex_g=ngt_parsed.ngt_lex_gen,
            ngt_cat_g=ngt_cat_gen,
            ngt_res_g=ngt_vis.ngt_rest_gen,
            ngt_tel_g=ngt_tel_gen,
        )
        if ngt_state_epoch is None:
            ngt_state_epoch = current_ngt_state_epoch(self._ngt_conn)
        ngt_iids = tuple(e.course_id for e in ngt_plan.ngt_entries)
        ngt_dig = ngt_compute_edition_digest(ngt_editions, ngt_iids, ngt_plan.ngt_outcome_code, ngt_state_epoch)
        ngt_rid = ngt_build_receipt_id(ngt_at, ngt_parsed.course_query, ngt_dig)
        with self._ngt_conn:
            self._ngt_conn.execute(
                "INSERT OR REPLACE INTO ngt_issued_receipts "
                "(ngt_receipt_id, ngt_issued_at, ngt_query_text, ngt_outcome_code, ngt_editions_json, ngt_edition_digest, "
                "ngt_result_ids_json, ngt_feedback_cnt, ngt_state_epoch) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT ngt_feedback_cnt FROM ngt_issued_receipts WHERE ngt_receipt_id = ?), 0), ?)",
                (
                    ngt_rid,
                    ngt_at,
                    ngt_parsed.course_query,
                    ngt_plan.ngt_outcome_code,
                    json.dumps(ngt_editions.serialize_ngt_editions(), sort_keys=True),
                    ngt_dig,
                    json.dumps(list(ngt_iids), ensure_ascii=False),
                    ngt_rid,
                    int(ngt_state_epoch),
                ),
            )
        ngt_slip = EnrollReceipt(
            ngt_receipt_id=ngt_rid,
            ngt_issued_at=ngt_at,
            ngt_query_text=ngt_parsed.course_query,
            ngt_outcome_code=ngt_plan.ngt_outcome_code,
            ngt_editions=ngt_editions,
            ngt_edition_digest=ngt_dig,
            ngt_item_ids=ngt_iids,
            ngt_feedback_cnt=0,
            ngt_state_epoch=int(ngt_state_epoch),
        )
        if ngt_export is not None:
            ngt_atomic_write_json(ngt_export, ngt_slip.serialize_ngt_receipt())
        return ngt_slip

    def load_ngt_receipt(self, ngt_receipt_id: str) -> Optional[EnrollReceipt]:
        ngt_row = self._ngt_conn.execute(
            "SELECT ngt_receipt_id, ngt_issued_at, ngt_query_text, ngt_outcome_code, ngt_editions_json, ngt_edition_digest, "
            "ngt_result_ids_json, ngt_feedback_cnt, ngt_state_epoch "
            "FROM ngt_issued_receipts WHERE ngt_receipt_id = ?",
            (ngt_receipt_id,),
        ).fetchone()
        if ngt_row is None:
            return None
        ngt_ed = json.loads(ngt_row[4])
        return EnrollReceipt(
            ngt_receipt_id=ngt_row[0],
            ngt_issued_at=ngt_row[1],
            ngt_query_text=ngt_row[2],
            ngt_outcome_code=ngt_row[3],
            ngt_editions=NightCourseEditionVector(
                ngt_lex_g=int(ngt_ed["lexicon"]),
                ngt_cat_g=int(ngt_ed["catalog"]),
                ngt_res_g=int(ngt_ed["restriction"]),
                ngt_tel_g=int(ngt_ed["telemetry"]),
            ),
            ngt_edition_digest=ngt_row[5],
            ngt_item_ids=tuple(json.loads(ngt_row[6])),
            ngt_feedback_cnt=int(ngt_row[7]),
            ngt_state_epoch=int(ngt_row[8]) if ngt_row[8] is not None else 0,
        )

    def verify_ngt_receipt(self, ngt_receipt_id: str) -> NightCourseReceiptCheck:
        ngt_slip = self.load_ngt_receipt(ngt_receipt_id)
        if ngt_slip is None:
            return NightCourseReceiptCheck(ngt_receipt_id=ngt_receipt_id, ngt_valid=False, ngt_block_reason="NGT_RECEIPT_NOT_FOUND")
        ngt_live = self.read_ngt_editions()
        ngt_chk = ngt_compare_editions(ngt_receipt_id, ngt_slip.ngt_editions, ngt_live)
        ngt_live_epoch = current_ngt_state_epoch(self._ngt_conn)
        ngt_bound_epoch = int(ngt_slip.ngt_state_epoch)
        ngt_epoch_drift = ngt_bound_epoch != ngt_live_epoch
        ngt_mismatched = tuple(sorted(set(ngt_chk.ngt_mismatched) | ({"experiment_state"} if ngt_epoch_drift else set())))
        if ngt_epoch_drift:
            # 熔断或复位推进了实验状态纪元：上一状态签发的回执一律拒绝通过。
            return NightCourseReceiptCheck(
                ngt_receipt_id=ngt_receipt_id,
                ngt_valid=False,
                ngt_block_reason="NGT_STALE_EXPERIMENT_STATE",
                ngt_mismatched=ngt_mismatched,
                ngt_bound_ed=ngt_chk.ngt_bound_ed,
                ngt_live_ed=ngt_chk.ngt_live_ed,
                ngt_bound_state_epoch=ngt_bound_epoch,
                ngt_live_state_epoch=ngt_live_epoch,
            )
        if not ngt_chk.ngt_valid:
            return NightCourseReceiptCheck(
                ngt_receipt_id=ngt_receipt_id,
                ngt_valid=False,
                ngt_block_reason=ngt_chk.ngt_block_reason,
                ngt_mismatched=ngt_mismatched,
                ngt_bound_ed=ngt_chk.ngt_bound_ed,
                ngt_live_ed=ngt_chk.ngt_live_ed,
                ngt_bound_state_epoch=ngt_bound_epoch,
                ngt_live_state_epoch=ngt_live_epoch,
            )
        return NightCourseReceiptCheck(
            ngt_receipt_id=ngt_receipt_id,
            ngt_valid=True,
            ngt_block_reason="NGT_RECEIPT_VALID",
            ngt_mismatched=(),
            ngt_bound_ed=ngt_chk.ngt_bound_ed,
            ngt_live_ed=ngt_chk.ngt_live_ed,
            ngt_bound_state_epoch=ngt_bound_epoch,
            ngt_live_state_epoch=ngt_live_epoch,
        )

    def submit_ngt_feedback(self, ngt_receipt_id: str, ngt_note: str, ngt_at: str) -> Dict[str, Any]:
        ngt_chk = self.verify_ngt_receipt(ngt_receipt_id)
        if not ngt_chk.ngt_valid:
            raise NightCourseStaleReceiptError(ngt_chk)
        with self._ngt_conn:
            self._ngt_conn.execute(
                "UPDATE ngt_issued_receipts SET ngt_feedback_cnt = ngt_feedback_cnt + 1 WHERE ngt_receipt_id = ?",
                (ngt_receipt_id,),
            )
            self._ngt_conn.execute(
                "INSERT INTO ngt_runtime_state (ngt_state_key, ngt_state_json, ngt_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(ngt_state_key) DO UPDATE SET ngt_state_json=excluded.ngt_state_json, ngt_updated_at=excluded.ngt_updated_at",
                (f"ngt_fb:{ngt_receipt_id}", json.dumps({"note": ngt_note, "at": ngt_at}, ensure_ascii=False), ngt_at),
            )
        ngt_upd = self.load_ngt_receipt(ngt_receipt_id)
        return {
            "receipt_id": ngt_receipt_id,
            "accepted": True,
            "feedback_count": ngt_upd.ngt_feedback_cnt if ngt_upd else 1,
            "live_editions": ngt_chk.ngt_live_ed,
        }

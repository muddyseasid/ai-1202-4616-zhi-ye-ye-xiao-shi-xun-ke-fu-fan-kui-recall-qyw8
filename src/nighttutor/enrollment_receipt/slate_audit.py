import hashlib
import json
import os
from pathlib import Path
from typing import Dict, List, Sequence

from nighttutor.enrollment_receipt.contracts import NightCourseEditionVector, NightCourseReceiptCheck


def ngt_compute_edition_digest(
    ngt_editions: NightCourseEditionVector,
    ngt_iids: Sequence[str],
    ngt_outc: str,
    ngt_state_epoch: int = 0,
) -> str:
    ngt_body = json.dumps(
        {
            "editions": ngt_editions.serialize_ngt_editions(),
            "items": list(ngt_iids),
            "outcome": ngt_outc,
            "state_epoch": int(ngt_state_epoch),
            "pkg": "nighttutor",
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(ngt_body.encode("utf-8")).hexdigest()[:24]


def ngt_build_receipt_id(ngt_at: str, course_query: str, ngt_dig: str) -> str:
    ngt_seed = f"{ngt_at}|{course_query}|{ngt_dig}|ENR"
    return "ENR-" + hashlib.sha256(ngt_seed.encode("utf-8")).hexdigest()[:12].upper()


def ngt_compare_editions(
    ngt_receipt_id: str,
    ngt_bound: NightCourseEditionVector,
    ngt_live: NightCourseEditionVector,
) -> NightCourseReceiptCheck:
    ngt_bm = ngt_bound.serialize_ngt_editions()
    ngt_lm = ngt_live.serialize_ngt_editions()
    ngt_diffs: List[str] = [sl for sl in ("lexicon", "catalog", "restriction", "telemetry") if ngt_bm[sl] != ngt_lm[sl]]
    if ngt_diffs:
        return NightCourseReceiptCheck(
            ngt_receipt_id=ngt_receipt_id,
            ngt_valid=False,
            ngt_block_reason="NGT_STALE_EDITION_MISMATCH",
            ngt_mismatched=tuple(ngt_diffs),
            ngt_bound_ed=ngt_bm,
            ngt_live_ed=ngt_lm,
        )
    return NightCourseReceiptCheck(
        ngt_receipt_id=ngt_receipt_id,
        ngt_valid=True,
        ngt_block_reason="NGT_RECEIPT_VALID",
        ngt_mismatched=(),
        ngt_bound_ed=ngt_bm,
        ngt_live_ed=ngt_lm,
    )


def ngt_atomic_write_json(ngt_dst: Path, ngt_payload: Dict[str, object]) -> Path:
    ngt_dst.parent.mkdir(parents=True, exist_ok=True)
    ngt_tmp = ngt_dst.with_suffix(ngt_dst.suffix + ".tmp")
    ngt_tmp.write_text(json.dumps(ngt_payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(ngt_tmp, ngt_dst)
    return ngt_dst

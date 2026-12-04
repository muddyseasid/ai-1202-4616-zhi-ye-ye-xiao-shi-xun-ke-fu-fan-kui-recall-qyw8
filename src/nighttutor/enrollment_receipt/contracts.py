from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class NightCourseEditionVector:
    ngt_lex_g: int
    ngt_cat_g: int
    ngt_res_g: int
    ngt_tel_g: int

    def serialize_ngt_editions(self) -> Dict[str, int]:
        return {
            "lexicon": self.ngt_lex_g,
            "catalog": self.ngt_cat_g,
            "restriction": self.ngt_res_g,
            "telemetry": self.ngt_tel_g,
        }


@dataclass(frozen=True)
class EnrollReceipt:
    ngt_receipt_id: str
    ngt_issued_at: str
    ngt_query_text: str
    ngt_outcome_code: str
    ngt_editions: NightCourseEditionVector
    ngt_edition_digest: str
    ngt_item_ids: Tuple[str, ...] = field(default_factory=tuple)
    ngt_feedback_cnt: int = 0
    ngt_state_epoch: int = 0

    def serialize_ngt_receipt(self) -> Dict[str, Any]:
        return {
            "receipt_id": self.ngt_receipt_id,
            "issued_at": self.ngt_issued_at,
            "query_text": self.ngt_query_text,
            "outcome_code": self.ngt_outcome_code,
            "editions": self.ngt_editions.serialize_ngt_editions(),
            "edition_digest": self.ngt_edition_digest,
            "item_ids": list(self.ngt_item_ids),
            "feedback_count": self.ngt_feedback_cnt,
            "state_epoch": self.ngt_state_epoch,
        }


@dataclass(frozen=True)
class NightCourseReceiptCheck:
    ngt_receipt_id: str
    ngt_valid: bool
    ngt_block_reason: str
    ngt_mismatched: Tuple[str, ...] = field(default_factory=tuple)
    ngt_bound_ed: Dict[str, int] = field(default_factory=dict)
    ngt_live_ed: Dict[str, int] = field(default_factory=dict)
    ngt_bound_state_epoch: int = 0
    ngt_live_state_epoch: int = 0

    def serialize_ngt_check(self) -> Dict[str, Any]:
        return {
            "receipt_id": self.ngt_receipt_id,
            "valid": self.ngt_valid,
            "reason_code": self.ngt_block_reason,
            "mismatched_slots": list(self.ngt_mismatched),
            "bound_editions": dict(self.ngt_bound_ed),
            "live_editions": dict(self.ngt_live_ed),
            "bound_state_epoch": self.ngt_bound_state_epoch,
            "live_state_epoch": self.ngt_live_state_epoch,
        }

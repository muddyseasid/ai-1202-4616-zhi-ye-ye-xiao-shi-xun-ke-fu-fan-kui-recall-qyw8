from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class NightCourseRestrictionRule:
    course_id: str
    ngt_block_reason: str
    ngt_win_start: str
    ngt_win_end: str
    ngt_is_blocked: bool

    def serialize_ngt_restriction(self) -> Dict[str, Any]:
        return {
            "course_id": self.course_id,
            "reason_code": self.ngt_block_reason,
            "win_start": self.ngt_win_start,
            "win_end": self.ngt_win_end,
            "suspended": self.ngt_is_blocked,
        }


@dataclass(frozen=True)
class NightCourseAccessGrant:
    ngt_user_id: str
    ngt_tenant: str
    ngt_role: str
    ngt_win_start: str
    ngt_win_end: str
    ngt_revoked: bool

    def serialize_ngt_grant(self) -> Dict[str, Any]:
        return {
            "user_id": self.ngt_user_id,
            "tenant": self.ngt_tenant,
            "role": self.ngt_role,
            "win_start": self.ngt_win_start,
            "win_end": self.ngt_win_end,
            "revoked": self.ngt_revoked,
        }


@dataclass(frozen=True)
class NightCourseGateDecision:
    course_id: str
    ngt_allowed: bool
    ngt_block_reason: str

    def serialize_ngt_decision(self) -> Dict[str, Any]:
        return {
            "course_id": self.course_id,
            "allowed": self.ngt_allowed,
            "reason_code": self.ngt_block_reason,
        }


@dataclass(frozen=True)
class NightCourseVisibilitySnapshot:
    ngt_rest_gen: int
    ngt_visible_ids: Tuple[str, ...] = field(default_factory=tuple)
    ngt_blocked: Tuple[NightCourseGateDecision, ...] = field(default_factory=tuple)
    ngt_all_masked: bool = False
    ngt_mask_reason: str = ""

    def serialize_ngt_visibility(self) -> Dict[str, Any]:
        return {
            "restriction_generation": self.ngt_rest_gen,
            "visible_ids": list(self.ngt_visible_ids),
            "blocked": [b.serialize_ngt_decision() for b in self.ngt_blocked],
            "all_masked": self.ngt_all_masked,
            "mask_reason": self.ngt_mask_reason,
        }

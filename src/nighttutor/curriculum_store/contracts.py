from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class NightCourseCatalogItem:
    course_id: str
    course_title: str
    skill_track: str
    course_code: str
    ngt_tags: Tuple[str, ...]
    dropoff_penalty: float
    ngt_base_score: float
    course_exp_pos: int
    course_is_new: bool
    ngt_win_start: str
    ngt_win_end: str
    ngt_meta: Dict[str, Any] = field(default_factory=dict)

    def serialize_ngt_item(self) -> Dict[str, Any]:
        return {
            "course_id": self.course_id,
            "title": self.course_title,
            "skill_track": self.skill_track,
            "spec_code": self.course_code,
            "tags": list(self.ngt_tags),
            "dropoff_penalty": self.dropoff_penalty,
            "ngt_base_score": self.ngt_base_score,
            "exposure_pos": self.course_exp_pos,
            "is_new": self.course_is_new,
            "window_start": self.ngt_win_start,
            "window_end": self.ngt_win_end,
            "extra_meta": dict(self.ngt_meta),
        }


@dataclass(frozen=True)
class NightCourseRejectedRow:
    ngt_row_idx: int
    ngt_cand_id: str
    ngt_block_reason: str
    ngt_detail: str

    def serialize_ngt_rejected(self) -> Dict[str, Any]:
        return {
            "row_index": self.ngt_row_idx,
            "candidate_id": self.ngt_cand_id,
            "reason_code": self.ngt_block_reason,
            "detail": self.ngt_detail,
        }


@dataclass(frozen=True)
class NightCourseStageSummary:
    ngt_batch_id: str
    ngt_accepted_n: int
    ngt_rejected_rows: Tuple[NightCourseRejectedRow, ...]

    def serialize_ngt_stage(self) -> Dict[str, Any]:
        return {
            "batch_id": self.ngt_batch_id,
            "accepted_count": self.ngt_accepted_n,
            "rejected": [r.serialize_ngt_rejected() for r in self.ngt_rejected_rows],
        }


@dataclass(frozen=True)
class NightCourseEditionRecord:
    ngt_generation: int
    ngt_item_n: int
    ngt_source_action: str
    ngt_pub_at: str

    def serialize_ngt_edition(self) -> Dict[str, Any]:
        return {
            "generation": self.ngt_generation,
            "item_count": self.ngt_item_n,
            "source_action": self.ngt_source_action,
            "published_at": self.ngt_pub_at,
        }

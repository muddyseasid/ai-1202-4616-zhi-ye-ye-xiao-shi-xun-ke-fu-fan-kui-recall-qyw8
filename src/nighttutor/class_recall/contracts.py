from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class NightCourseRecallHit:
    course_id: str
    ngt_bm25: float
    ngt_sec_raw: float
    ngt_rrf: float
    ngt_ips: float
    ngt_matched: Tuple[str, ...]
    ngt_ch_note: str
    ngt_tier: int = 0

    def serialize_ngt_hit(self) -> Dict[str, Any]:
        return {
            "course_id": self.course_id,
            "bm25_raw": round(self.ngt_bm25, 6),
            "secondary_raw": round(self.ngt_sec_raw, 6),
            "rrf_score": round(self.ngt_rrf, 6),
            "ips_weight": round(self.ngt_ips, 6),
            "matched_terms": list(self.ngt_matched),
            "channel_note": self.ngt_ch_note,
            "relaxation_tier": self.ngt_tier,
        }


@dataclass(frozen=True)
class NightCourseRecallResult:
    ngt_status: str
    ngt_tier_used: int
    ngt_trace: Tuple[str, ...] = field(default_factory=tuple)
    ngt_hits: Tuple[NightCourseRecallHit, ...] = field(default_factory=tuple)

    def serialize_ngt_recall(self) -> Dict[str, Any]:
        return {
            "status_code": self.ngt_status,
            "relaxation_tier": self.ngt_tier_used,
            "relaxation_trace": list(self.ngt_trace),
            "hits": [h.serialize_ngt_hit() for h in self.ngt_hits],
        }

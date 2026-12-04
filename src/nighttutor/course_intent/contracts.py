from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class NightCourseTermRule:
    ngt_rule_id: str
    ngt_alias_src: str
    ngt_canon_dst: str
    ngt_rule_prio: int
    ngt_equiv_grp: str
    ngt_eff_start: str
    ngt_eff_end: str

    def serialize_ngt_rule(self) -> Dict[str, Any]:
        return {
            "rule_id": self.ngt_rule_id,
            "source_phrase": self.ngt_alias_src,
            "canonical_phrase": self.ngt_canon_dst,
            "priority": self.ngt_rule_prio,
            "equiv_group": self.ngt_equiv_grp,
            "eff_start": self.ngt_eff_start,
            "eff_end": self.ngt_eff_end,
        }


@dataclass(frozen=True)
class NightCourseTokenSpan:
    ngt_surface: str
    ngt_normalized: str
    ngt_orig_start: int
    ngt_orig_end: int
    ngt_rewritten: str
    ngt_rule_id: str = ""

    def serialize_ngt_span(self) -> Dict[str, Any]:
        return {
            "surface": self.ngt_surface,
            "normalized": self.ngt_normalized,
            "orig_start": self.ngt_orig_start,
            "orig_end": self.ngt_orig_end,
            "rewritten": self.ngt_rewritten,
            "rule_id": self.ngt_rule_id,
        }


@dataclass(frozen=True)
class NightCourseOverlapWarning:
    ngt_alias_src: str
    ngt_first_rule: str
    ngt_second_rule: str
    ngt_ov_start: str
    ngt_ov_end: str

    def serialize_ngt_overlap(self) -> Dict[str, Any]:
        return {
            "source_phrase": self.ngt_alias_src,
            "first_rule_id": self.ngt_first_rule,
            "second_rule_id": self.ngt_second_rule,
            "overlap_start": self.ngt_ov_start,
            "overlap_end": self.ngt_ov_end,
        }


@dataclass(frozen=True)
class NightCourseParsedQuery:
    course_query: str
    ngt_norm_query: str
    ngt_rewritten_query: str
    ngt_lex_gen: int
    ngt_spans: Tuple[NightCourseTokenSpan, ...] = field(default_factory=tuple)
    ngt_terms: Tuple[str, ...] = field(default_factory=tuple)
    ngt_equiv_map: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    ngt_overlaps: Tuple[NightCourseOverlapWarning, ...] = field(default_factory=tuple)
    ngt_carryover: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_ngt_query(self) -> Dict[str, Any]:
        return {
            "raw_text": self.course_query,
            "normalized_text": self.ngt_norm_query,
            "rewritten_text": self.ngt_rewritten_query,
            "lexicon_generation": self.ngt_lex_gen,
            "spans": [sp.serialize_ngt_span() for sp in self.ngt_spans],
            "expanded_terms": list(self.ngt_terms),
            "equivalence_classes": {k: list(v) for k, v in self.ngt_equiv_map.items()},
            "overlaps": [ow.serialize_ngt_overlap() for ow in self.ngt_overlaps],
            "context_carryover": list(self.ngt_carryover),
        }

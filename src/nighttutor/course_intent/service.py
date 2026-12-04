import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from nighttutor.course_intent.contracts import NightCourseParsedQuery, NightCourseTermRule
from nighttutor.course_intent.skill_terms import (
    ngt_build_equivalence_classes,
    ngt_detect_rule_overlaps,
    ngt_merge_dialog_context,
    ngt_rewrite_with_spans,
    ngt_select_best_rules,
)


class NightCourseLexiconService:
    def __init__(self, ngt_conn: sqlite3.Connection) -> None:
        self._ngt_conn = ngt_conn

    def current_ngt_lex_gen(self) -> int:
        ngt_row = self._ngt_conn.execute(
            "SELECT ngt_generation FROM ngt_edition_ledger WHERE ngt_domain_slot = ?",
            ("lexicon",),
        ).fetchone()
        return int(ngt_row[0]) if ngt_row else 1

    def list_ngt_rules(self) -> List[NightCourseTermRule]:
        ngt_rows = self._ngt_conn.execute(
            "SELECT ngt_rule_id, ngt_alias_src, ngt_canon_dst, ngt_rule_prio, ngt_equiv_grp, ngt_eff_start, ngt_eff_end "
            "FROM ngt_lexicon_rules ORDER BY ngt_rule_prio DESC, ngt_rule_id ASC"
        ).fetchall()
        return [
            NightCourseTermRule(
                ngt_rule_id=r[0],
                ngt_alias_src=r[1],
                ngt_canon_dst=r[2],
                ngt_rule_prio=int(r[3]),
                ngt_equiv_grp=r[4],
                ngt_eff_start=r[5],
                ngt_eff_end=r[6],
            )
            for r in ngt_rows
        ]

    def upsert_ngt_rule(self, ngt_payload: Dict[str, Any], ngt_at: str) -> Dict[str, Any]:
        ngt_rid = str(ngt_payload.get("rule_id", "")).strip()
        ngt_src = str(ngt_payload.get("source", ngt_payload.get("source_phrase", ""))).strip()
        ngt_dst = str(ngt_payload.get("canonical", ngt_payload.get("canonical_phrase", ""))).strip()
        if not ngt_rid or not ngt_src or not ngt_dst:
            raise ValueError("NGT_INVALID_LEXICON_RULE")
        ngt_prio = int(ngt_payload.get("priority", 10))
        ngt_grp = str(ngt_payload.get("equiv_group", "")).strip()
        ngt_es = str(ngt_payload.get("eff_start", "2026-01-01T00:00:00Z")).strip()
        ngt_ee = str(ngt_payload.get("eff_end", "2027-01-01T00:00:00Z")).strip()
        if ngt_ee <= ngt_es:
            raise ValueError("NGT_INVALID_EFFECTIVE_WINDOW")
        with self._ngt_conn:
            self._ngt_conn.execute(
                "INSERT INTO ngt_lexicon_rules "
                "(ngt_rule_id, ngt_alias_src, ngt_canon_dst, ngt_rule_prio, ngt_equiv_grp, ngt_eff_start, ngt_eff_end) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(ngt_rule_id) DO UPDATE SET "
                "ngt_alias_src=excluded.ngt_alias_src, ngt_canon_dst=excluded.ngt_canon_dst, "
                "ngt_rule_prio=excluded.ngt_rule_prio, ngt_equiv_grp=excluded.ngt_equiv_grp, "
                "ngt_eff_start=excluded.ngt_eff_start, ngt_eff_end=excluded.ngt_eff_end",
                (ngt_rid, ngt_src, ngt_dst, ngt_prio, ngt_grp, ngt_es, ngt_ee),
            )
            self._ngt_conn.execute(
                "UPDATE ngt_edition_ledger SET ngt_generation = ngt_generation + 1, ngt_updated_at = ? WHERE ngt_domain_slot = ?",
                (ngt_at, "lexicon"),
            )
        ngt_gen = self.current_ngt_lex_gen()
        ngt_ovs = ngt_detect_rule_overlaps(self.list_ngt_rules())
        return {
            "rule_id": ngt_rid,
            "lexicon_generation": ngt_gen,
            "overlap_count": len(ngt_ovs),
            "overlaps": [o.serialize_ngt_overlap() for o in ngt_ovs],
        }

    def parse_ngt_request(
        self,
        course_query: str,
        ngt_at: str,
        ngt_history: Optional[Sequence[str]] = None,
    ) -> NightCourseParsedQuery:
        ngt_rules = self.list_ngt_rules()
        ngt_amap = ngt_select_best_rules(ngt_rules, ngt_at)
        ngt_ntxt, ngt_rtxt, ngt_sp, ngt_exp = ngt_rewrite_with_spans(course_query, ngt_amap)
        ngt_carry = ngt_merge_dialog_context(ngt_exp, list(ngt_history or ()))
        for ngt_ct in ngt_carry:
            if ngt_ct not in ngt_exp:
                ngt_exp.append(ngt_ct)
        ngt_eq = ngt_build_equivalence_classes(ngt_rules)
        ngt_ovs = ngt_detect_rule_overlaps(ngt_rules)
        return NightCourseParsedQuery(
            course_query=course_query,
            ngt_norm_query=ngt_ntxt,
            ngt_rewritten_query=ngt_rtxt,
            ngt_lex_gen=self.current_ngt_lex_gen(),
            ngt_spans=tuple(ngt_sp),
            ngt_terms=tuple(ngt_exp),
            ngt_equiv_map=ngt_eq,
            ngt_overlaps=tuple(ngt_ovs),
            ngt_carryover=ngt_carry,
        )

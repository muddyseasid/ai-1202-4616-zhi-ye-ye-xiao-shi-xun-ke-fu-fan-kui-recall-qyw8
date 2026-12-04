import re
import unicodedata
from typing import Dict, List, Sequence, Tuple

from nighttutor.course_intent.contracts import (
    NightCourseOverlapWarning,
    NightCourseTermRule,
    NightCourseTokenSpan,
)

_NGT_TOKEN_RE = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff][0-9a-zA-Z\u4e00-\u9fff._/-]*")


def ngt_project_nfkc_offsets(course_query: str) -> Tuple[List[Tuple[int, int]], str, List[str]]:
    ngt_spans: List[Tuple[int, int]] = []
    ngt_chars: List[str] = []
    ngt_pos = 0
    ngt_len = len(course_query)
    while ngt_pos < ngt_len:
        ngt_end = ngt_pos + 1
        while ngt_end < ngt_len and unicodedata.combining(course_query[ngt_end]):
            ngt_end += 1
        ngt_cluster = course_query[ngt_pos:ngt_end]
        ngt_nfkc = unicodedata.normalize("NFKC", ngt_cluster)
        ngt_bare = "".join(ch for ch in ngt_nfkc if not unicodedata.combining(ch))
        ngt_low = ngt_bare.lower()
        for ngt_ch in ngt_low:
            ngt_chars.append(ngt_ch)
            ngt_spans.append((ngt_pos, ngt_end))
        ngt_pos = ngt_end
    return ngt_spans, "".join(ngt_chars), ngt_chars


def ngt_detect_rule_overlaps(ngt_rules: Sequence[NightCourseTermRule]) -> List[NightCourseOverlapWarning]:
    ngt_grouped: Dict[str, List[NightCourseTermRule]] = {}
    for ngt_rule in ngt_rules:
        _, ngt_k, _ = ngt_project_nfkc_offsets(ngt_rule.ngt_alias_src)
        ngt_grouped.setdefault(ngt_k.strip(), []).append(ngt_rule)
    ngt_warns: List[NightCourseOverlapWarning] = []
    for ngt_src in sorted(ngt_grouped):
        ngt_ord = sorted(ngt_grouped[ngt_src], key=lambda r: (r.ngt_eff_start, r.ngt_eff_end, r.ngt_rule_id))
        for ngt_i in range(len(ngt_ord)):
            ngt_l = ngt_ord[ngt_i]
            for ngt_j in range(ngt_i + 1, len(ngt_ord)):
                ngt_r = ngt_ord[ngt_j]
                if ngt_r.ngt_eff_start < ngt_l.ngt_eff_end and ngt_l.ngt_eff_start < ngt_r.ngt_eff_end:
                    if ngt_l.ngt_canon_dst != ngt_r.ngt_canon_dst:
                        ngt_warns.append(
                            NightCourseOverlapWarning(
                                ngt_alias_src=ngt_src,
                                ngt_first_rule=ngt_l.ngt_rule_id,
                                ngt_second_rule=ngt_r.ngt_rule_id,
                                ngt_ov_start=max(ngt_l.ngt_eff_start, ngt_r.ngt_eff_start),
                                ngt_ov_end=min(ngt_l.ngt_eff_end, ngt_r.ngt_eff_end),
                            )
                        )
    return ngt_warns


def ngt_build_equivalence_classes(ngt_rules: Sequence[NightCourseTermRule]) -> Dict[str, Tuple[str, ...]]:
    ngt_parent: Dict[str, str] = {}

    def ngt_find(ngt_node: str) -> str:
        while ngt_parent[ngt_node] != ngt_node:
            ngt_parent[ngt_node] = ngt_parent[ngt_parent[ngt_node]]
            ngt_node = ngt_parent[ngt_node]
        return ngt_node

    def ngt_unite(ngt_a: str, ngt_b: str) -> None:
        ngt_parent.setdefault(ngt_a, ngt_a)
        ngt_parent.setdefault(ngt_b, ngt_b)
        ngt_ra, ngt_rb = ngt_find(ngt_a), ngt_find(ngt_b)
        if ngt_ra != ngt_rb:
            if ngt_ra < ngt_rb:
                ngt_parent[ngt_rb] = ngt_ra
            else:
                ngt_parent[ngt_ra] = ngt_rb

    for ngt_rule in sorted(ngt_rules, key=lambda r: r.ngt_rule_id):
        _, ngt_sn, _ = ngt_project_nfkc_offsets(ngt_rule.ngt_alias_src)
        _, ngt_cn, _ = ngt_project_nfkc_offsets(ngt_rule.ngt_canon_dst)
        ngt_sc, ngt_cc = ngt_sn.strip(), ngt_cn.strip()
        if ngt_sc and ngt_cc:
            ngt_unite(ngt_sc, ngt_cc)
            if ngt_rule.ngt_equiv_grp:
                ngt_unite(ngt_rule.ngt_equiv_grp.lower(), ngt_cc)

    ngt_buckets: Dict[str, List[str]] = {}
    for ngt_node in sorted(ngt_parent):
        ngt_buckets.setdefault(ngt_find(ngt_node), []).append(ngt_node)
    ngt_classes: Dict[str, Tuple[str, ...]] = {}
    for ngt_members in ngt_buckets.values():
        ngt_sorted_m = tuple(sorted(set(ngt_members)))
        ngt_classes[ngt_sorted_m[0]] = ngt_sorted_m
    return ngt_classes


def ngt_select_best_rules(ngt_rules: Sequence[NightCourseTermRule], ngt_at: str) -> Dict[str, NightCourseTermRule]:
    ngt_active: Dict[str, List[NightCourseTermRule]] = {}
    for ngt_rule in ngt_rules:
        if ngt_rule.ngt_eff_start <= ngt_at < ngt_rule.ngt_eff_end:
            _, ngt_ns, _ = ngt_project_nfkc_offsets(ngt_rule.ngt_alias_src)
            ngt_key = ngt_ns.strip()
            if ngt_key:
                ngt_active.setdefault(ngt_key, []).append(ngt_rule)
    ngt_chosen: Dict[str, NightCourseTermRule] = {}
    for ngt_key, ngt_cands in ngt_active.items():
        ngt_ranked = sorted(ngt_cands, key=lambda r: (-r.ngt_rule_prio, r.ngt_rule_id))
        ngt_chosen[ngt_key] = ngt_ranked[0]
    return ngt_chosen


def ngt_rewrite_with_spans(
    course_query: str,
    ngt_active_map: Dict[str, NightCourseTermRule],
) -> Tuple[str, str, List[NightCourseTokenSpan], List[str]]:
    ngt_cspans, ngt_norm_txt, _ = ngt_project_nfkc_offsets(course_query)
    ngt_tok_spans: List[NightCourseTokenSpan] = []
    ngt_parts: List[str] = []
    ngt_exp: List[str] = []
    ngt_seen = set()

    for ngt_m in _NGT_TOKEN_RE.finditer(ngt_norm_txt):
        ngt_ns, ngt_ne = ngt_m.start(), ngt_m.end()
        if ngt_ns >= len(ngt_cspans) or ngt_ne - 1 >= len(ngt_cspans):
            continue
        ngt_os = ngt_cspans[ngt_ns][0]
        ngt_oe = ngt_cspans[ngt_ne - 1][1]
        ngt_surf = course_query[ngt_os:ngt_oe]
        ngt_tn = ngt_m.group(0)
        ngt_hit_rule = ngt_active_map.get(ngt_tn)
        if ngt_hit_rule is None:
            for ngt_sk in sorted(ngt_active_map, key=lambda k: (-len(k), k)):
                if ngt_sk in ngt_tn:
                    ngt_hit_rule = ngt_active_map[ngt_sk]
                    break
        if ngt_hit_rule is not None:
            _, ngt_cn, _ = ngt_project_nfkc_offsets(ngt_hit_rule.ngt_canon_dst)
            ngt_rw = ngt_cn.strip()
            ngt_rid = ngt_hit_rule.ngt_rule_id
        else:
            ngt_rw = ngt_tn
            ngt_rid = ""
        ngt_tok_spans.append(
            NightCourseTokenSpan(
                ngt_surface=ngt_surf,
                ngt_normalized=ngt_tn,
                ngt_orig_start=ngt_os,
                ngt_orig_end=ngt_oe,
                ngt_rewritten=ngt_rw,
                ngt_rule_id=ngt_rid,
            )
        )
        ngt_parts.append(ngt_rw)
        for ngt_w in ngt_rw.split():
            if ngt_w and ngt_w not in ngt_seen:
                ngt_seen.add(ngt_w)
                ngt_exp.append(ngt_w)
        if ngt_tn and ngt_tn not in ngt_seen:
            ngt_seen.add(ngt_tn)
            ngt_exp.append(ngt_tn)

    return ngt_norm_txt, " ".join(ngt_parts), ngt_tok_spans, ngt_exp


def ngt_merge_dialog_context(ngt_cur_terms: List[str], ngt_history: List[str]) -> Tuple[str, ...]:
    ngt_extra: List[str] = []
    for ngt_hint in ngt_history[:2]:
        ngt_clean = ngt_hint.strip()
        if ngt_clean and ngt_clean not in ngt_cur_terms:
            ngt_extra.append(ngt_clean)
    return tuple(ngt_extra)


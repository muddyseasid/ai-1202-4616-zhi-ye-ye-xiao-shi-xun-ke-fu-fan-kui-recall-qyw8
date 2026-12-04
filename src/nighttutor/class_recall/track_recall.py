import math
import re
from typing import Dict, List, Sequence, Tuple

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.class_recall.contracts import NightCourseRecallHit, NightCourseRecallResult

_NGT_DOC_TOK_RE = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff]+")


def ngt_doc_tokens(class_item: NightCourseCatalogItem) -> List[str]:
    ngt_pass = str(class_item.ngt_meta.get("passage", ""))
    ngt_comb = f"{class_item.course_title} {class_item.course_code} {' '.join(class_item.ngt_tags)} {ngt_pass}".lower()
    ngt_base = _NGT_DOC_TOK_RE.findall(ngt_comb)
    ngt_pcs = list(ngt_base)
    for ngt_tk in ngt_base:
        if any("\u4e00" <= ch <= "\u9fff" for ch in ngt_tk) and len(ngt_tk) >= 2:
            for ngt_bi in range(len(ngt_tk) - 1):
                ngt_pcs.append(ngt_tk[ngt_bi:ngt_bi + 2])
    return ngt_pcs


def ngt_query_subterms(ngt_terms: Sequence[str]) -> List[str]:
    ngt_out: List[str] = []
    ngt_seen = set()
    for ngt_tm in ngt_terms:
        ngt_cl = ngt_tm.lower().strip()
        if ngt_cl and ngt_cl not in ngt_seen:
            ngt_seen.add(ngt_cl)
            ngt_out.append(ngt_cl)
        if any("\u4e00" <= ch <= "\u9fff" for ch in ngt_cl) and len(ngt_cl) >= 2:
            for ngt_bi in range(len(ngt_cl) - 1):
                ngt_bg = ngt_cl[ngt_bi:ngt_bi + 2]
                if ngt_bg not in ngt_seen:
                    ngt_seen.add(ngt_bg)
                    ngt_out.append(ngt_bg)
    return ngt_out


def ngt_bm25_scores(
    class_items: Sequence[NightCourseCatalogItem],
    ngt_qterms: Sequence[str],
    ngt_bscale: float = 1.0,
) -> Tuple[Dict[str, float], Dict[str, Tuple[str, ...]]]:
    ngt_ndocs = len(class_items)
    if ngt_ndocs == 0:
        return {}, {}
    ngt_exp_q = ngt_query_subterms(ngt_qterms)
    ngt_tok_map = {it.course_id: ngt_doc_tokens(it) for it in class_items}
    ngt_avg = sum(len(t) for t in ngt_tok_map.values()) / float(ngt_ndocs)
    if ngt_avg <= 0.0:
        return {}, {}
    ngt_df: Dict[str, int] = {}
    for ngt_tlist in ngt_tok_map.values():
        for ngt_ut in set(ngt_tlist):
            ngt_df[ngt_ut] = ngt_df.get(ngt_ut, 0) + 1

    ngt_scores: Dict[str, float] = {}
    ngt_m_map: Dict[str, Tuple[str, ...]] = {}
    for class_item in class_items:
        ngt_dtoks = ngt_tok_map[class_item.course_id]
        ngt_dlen = len(ngt_dtoks)
        ngt_tf: Dict[str, int] = {}
        for ngt_t in ngt_dtoks:
            ngt_tf[ngt_t] = ngt_tf.get(ngt_t, 0) + 1
        ngt_tot = 0.0
        ngt_matched: List[str] = []
        ngt_blob = f"{class_item.course_title} {class_item.course_code} {' '.join(class_item.ngt_tags)} {class_item.ngt_meta.get('passage', '')}".lower()
        for ngt_qt in ngt_exp_q:
            ngt_fr = ngt_tf.get(ngt_qt, 0)
            if ngt_fr == 0 and ngt_qt in ngt_blob:
                ngt_fr = 1
            if ngt_fr > 0:
                ngt_matched.append(ngt_qt)
                ngt_dfv = ngt_df.get(ngt_qt, 1)
                ngt_idf = math.log(1.0 + (ngt_ndocs - ngt_dfv + 0.5) / (ngt_dfv + 0.5))
                ngt_den = ngt_fr + 1.5 * (0.25 + 0.75 * (ngt_dlen / ngt_avg))
                ngt_tot += ngt_idf * (ngt_fr * 2.5) / ngt_den
        if ngt_tot > 0.0:
            ngt_scores[class_item.course_id] = ngt_tot * ngt_bscale
            ngt_m_map[class_item.course_id] = tuple(sorted(set(ngt_matched)))
    return ngt_scores, ngt_m_map


def ngt_secondary_channel_score(
    class_item: NightCourseCatalogItem,
    ngt_qterms: Sequence[str],
    ngt_tzone: str,
    ngt_sscale: float = 1.0,
) -> Tuple[float, str]:
    ngt_cl = class_item.course_code.lower()
    ngt_tt = " ".join(class_item.ngt_tags).lower()
    ngt_ph = 0.50 if any(t and (t in ngt_cl or ngt_cl.startswith(t)) for t in ngt_qterms) else 0.0
    ngt_th = sum(1 for t in ngt_qterms if t and t in ngt_tt)
    ngt_co = ngt_th / float(max(1, len(ngt_qterms)))
    ngt_zb = 0.35 if (ngt_tzone and class_item.skill_track == ngt_tzone) else 0.0
    return (ngt_ph + 0.5 * ngt_co + ngt_zb) * ngt_sscale, "ngt_feedback_channel"


def ngt_ips_weight(ngt_exp_pos: int) -> float:
    ngt_p = max(1, int(ngt_exp_pos))
    ngt_prop = 1.0 / math.log2(ngt_p + 1.0)
    return min(2.0, 1.0 / ngt_prop)


def _ngt_dual_pass(
    ngt_vis_items: Sequence[NightCourseCatalogItem],
    ngt_qterms: Sequence[str],
    ngt_tzone: str,
    ngt_bscale: float,
    ngt_sscale: float,
    ngt_tier: int,
) -> List[NightCourseRecallHit]:
    ngt_pool = [it for it in ngt_vis_items if not ngt_tzone or it.skill_track == ngt_tzone]
    if not ngt_pool:
        return []
    ngt_bmap, ngt_mmap = ngt_bm25_scores(ngt_pool, ngt_qterms, ngt_bscale=ngt_bscale)
    if not ngt_bmap:
        return []
    ngt_smap: Dict[str, float] = {}
    ngt_nmap: Dict[str, str] = {}
    for class_item in ngt_pool:
        if class_item.course_id in ngt_bmap:
            ngt_sv, ngt_nt = ngt_secondary_channel_score(class_item, ngt_qterms, ngt_tzone, ngt_sscale=ngt_sscale)
            ngt_smap[class_item.course_id] = ngt_sv
            ngt_nmap[class_item.course_id] = ngt_nt

    ngt_bord = sorted(ngt_bmap, key=lambda iid: (-ngt_bmap[iid], iid))
    ngt_sord = sorted(ngt_smap, key=lambda iid: (-ngt_smap[iid], iid))
    ngt_brk = {iid: idx + 1 for idx, iid in enumerate(ngt_bord)}
    ngt_srk = {iid: idx + 1 for idx, iid in enumerate(ngt_sord)}
    ngt_imap = {it.course_id: it for it in ngt_pool}

    ngt_out: List[NightCourseRecallHit] = []
    for ngt_iid in ngt_bord:
        ngt_ra = ngt_brk[ngt_iid]
        ngt_rb = ngt_srk.get(ngt_iid, len(ngt_sord) + 1)
        ngt_rrf = (1.0 / (60.0 + ngt_ra)) + (1.0 / (60.0 + ngt_rb))
        ngt_iw = ngt_ips_weight(ngt_imap[ngt_iid].course_exp_pos)
        ngt_out.append(
            NightCourseRecallHit(
                course_id=ngt_iid,
                ngt_bm25=ngt_bmap[ngt_iid],
                ngt_sec_raw=ngt_smap.get(ngt_iid, 0.0),
                ngt_rrf=ngt_rrf * (0.85 + 0.15 * ngt_iw),
                ngt_ips=ngt_iw,
                ngt_matched=ngt_mmap.get(ngt_iid, ()),
                ngt_ch_note=ngt_nmap.get(ngt_iid, "ngt_rrf"),
                ngt_tier=ngt_tier,
            )
        )
    ngt_out.sort(key=lambda h: (-h.ngt_rrf, h.course_id))
    return ngt_out


def ngt_execute_recall(
    ngt_vis_items: Sequence[NightCourseCatalogItem],
    ngt_qterms: Sequence[str],
    ngt_tzone: str = "",
    ngt_all_masked: bool = False,
    ngt_mreason: str = "",
    ngt_bscale: float = 1.0,
    ngt_sscale: float = 1.0,
) -> NightCourseRecallResult:
    if ngt_all_masked:
        return NightCourseRecallResult(
            ngt_status=ngt_mreason or "NGT_ALL_MASKED",
            ngt_tier_used=0,
            ngt_trace=("ngt:all_candidates_masked",),
            ngt_hits=(),
        )
    if not ngt_vis_items:
        return NightCourseRecallResult(
            ngt_status="NGT_CORPUS_EMPTY",
            ngt_tier_used=0,
            ngt_trace=("ngt:visible_corpus_empty",),
            ngt_hits=(),
        )
    ngt_trc: List[str] = ["ngt:tier0_strict_visible_recall"]
    ngt_rhits = _ngt_dual_pass(ngt_vis_items, ngt_qterms, ngt_tzone, ngt_bscale, ngt_sscale, ngt_tier=0)

    if not ngt_rhits and ngt_tzone:
        ngt_rhits = _ngt_dual_pass(ngt_vis_items, ngt_qterms, "", ngt_bscale, ngt_sscale, ngt_tier=0)

    if not ngt_rhits:
        ngt_trc.append("ngt:zero_relevant_hits")
        return NightCourseRecallResult(
            ngt_status="NGT_ZERO_RELEVANT_HITS",
            ngt_tier_used=0,
            ngt_trace=tuple(ngt_trc),
            ngt_hits=(),
        )
    ngt_tu = ngt_rhits[0].ngt_tier
    ngt_code = "NGT_RELAXED_OK" if ngt_tu > 0 else "NGT_OK"
    return NightCourseRecallResult(
        ngt_status=ngt_code,
        ngt_tier_used=ngt_tu,
        ngt_trace=tuple(ngt_trc),
        ngt_hits=tuple(ngt_rhits),
    )

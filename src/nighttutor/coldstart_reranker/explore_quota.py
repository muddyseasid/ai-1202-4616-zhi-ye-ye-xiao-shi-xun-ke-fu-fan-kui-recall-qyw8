import hashlib
import math
from typing import Dict, List, Sequence, Tuple

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.class_recall.contracts import NightCourseRecallHit
from nighttutor.feedback_decay.contracts import NightCourseResolvedSignal
from nighttutor.coldstart_reranker.contracts import NightCourseRankedEntry


def ngt_stable_softmax(ngt_logits: Sequence[float], ngt_temp: float = 1.0) -> List[float]:
    if not ngt_logits:
        return []
    ngt_t = max(1e-6, float(ngt_temp))
    ngt_sc = [float(x) / ngt_t for x in ngt_logits]
    ngt_pk = max(ngt_sc)
    ngt_ex = [math.exp(x - ngt_pk) for x in ngt_sc]
    ngt_dn = sum(ngt_ex)
    if ngt_dn <= 0.0:
        return [1.0 / len(ngt_logits) for _ in ngt_logits]
    return [v / ngt_dn for v in ngt_ex]


def ngt_hamilton_quota(ngt_weights: Dict[str, float], ngt_slots: int) -> Dict[str, int]:
    if ngt_slots <= 0 or not ngt_weights:
        return {}
    ngt_tw = sum(max(0.0, v) for v in ngt_weights.values())
    if ngt_tw <= 0.0:
        ngt_ks = sorted(ngt_weights)
        ngt_base = ngt_slots // len(ngt_ks)
        ngt_rem = ngt_slots % len(ngt_ks)
        return {k: ngt_base + (1 if i < ngt_rem else 0) for i, k in enumerate(ngt_ks)}
    ngt_ex = {k: (max(0.0, v) / ngt_tw) * ngt_slots for k, v in ngt_weights.items()}
    ngt_fl = {k: int(math.floor(v)) for k, v in ngt_ex.items()}
    ngt_left = ngt_slots - sum(ngt_fl.values())
    ngt_rems = sorted(ngt_ex.keys(), key=lambda k: (-(ngt_ex[k] - ngt_fl[k]), k))
    for ngt_rk in ngt_rems[:ngt_left]:
        ngt_fl[ngt_rk] += 1
    return ngt_fl


def ngt_select_entries(
    ngt_hits: Sequence[NightCourseRecallHit],
    ngt_imap: Dict[str, NightCourseCatalogItem],
    ngt_smap: Dict[str, NightCourseResolvedSignal],
    ngt_limit: int,
    ngt_temp: float = 1.25,
    ngt_ood_th: float = 0.015,
) -> Tuple[List[NightCourseRankedEntry], Dict[str, int]]:
    ngt_sc: List[Tuple[float, NightCourseCatalogItem, NightCourseRecallHit, NightCourseResolvedSignal]] = []
    for ngt_hit in ngt_hits:
        class_item = ngt_imap[ngt_hit.course_id]
        ngt_sig = ngt_smap[ngt_hit.course_id]
        ngt_lg = (ngt_hit.ngt_rrf * 32.0) + (class_item.ngt_base_score * 1.4)
        ngt_lg -= ngt_sig.ngt_canon_val * ngt_sig.ngt_decay * 1.8
        if class_item.course_is_new:
            ngt_lg += 0.35
        ngt_sc.append((ngt_lg, class_item, ngt_hit, ngt_sig))

    ngt_probs = ngt_stable_softmax([r[0] for r in ngt_sc], ngt_temp=ngt_temp)
    ngt_zw: Dict[str, float] = {}
    for ngt_idx, (_, class_item, _, _) in enumerate(ngt_sc):
        ngt_bk = "ngt_new_explore" if ("feedback" == "feedback" and class_item.course_is_new) else class_item.skill_track
        ngt_zw[ngt_bk] = ngt_zw.get(ngt_bk, 0.0) + max(0.1, ngt_probs[ngt_idx])
    ngt_tn = min(ngt_limit, len(ngt_sc))
    ngt_qts = ngt_hamilton_quota(ngt_zw, ngt_tn)

    ngt_cands = sorted(
        [(ngt_probs[i], ngt_sc[i][0], ngt_sc[i][1], ngt_sc[i][2], ngt_sc[i][3]) for i in range(len(ngt_sc))],
        key=lambda r: (-r[0], r[2].course_id),
    )
    ngt_chosen: List[NightCourseRankedEntry] = []
    ngt_used_c: Dict[str, int] = {}
    ngt_used_id = set()

    for ngt_pr, ngt_lg, class_item, ngt_hit, ngt_sig in ngt_cands:
        ngt_bk = "ngt_new_explore" if ("feedback" == "feedback" and class_item.course_is_new) else class_item.skill_track
        if ngt_used_c.get(ngt_bk, 0) < ngt_qts.get(ngt_bk, 1) and len(ngt_chosen) < ngt_tn:
            ngt_used_c[ngt_bk] = ngt_used_c.get(ngt_bk, 0) + 1
            ngt_used_id.add(class_item.course_id)
            ngt_chosen.append(
                NightCourseRankedEntry(
                    course_id=class_item.course_id,
                    course_title=class_item.course_title,
                    skill_track=class_item.skill_track,
                    ngt_score=ngt_lg,
                    ngt_prob=ngt_pr,
                    ngt_sig_val=ngt_sig.ngt_canon_val,
                    ngt_sig_src=ngt_sig.ngt_src_kind,
                    ngt_fb_reason=ngt_sig.ngt_fb_reason,
                    ngt_dec_reason="NGT_COLDSTART_QUOTA" if ("feedback" == "feedback" and class_item.course_is_new) else "NGT_DIVERSITY_QUOTA",
                    ngt_ood=(ngt_hit.ngt_rrf < ngt_ood_th),
                )
            )
    for ngt_pr, ngt_lg, class_item, ngt_hit, ngt_sig in ngt_cands:
        if len(ngt_chosen) >= ngt_tn:
            break
        if class_item.course_id not in ngt_used_id:
            ngt_used_id.add(class_item.course_id)
            ngt_chosen.append(
                NightCourseRankedEntry(
                    course_id=class_item.course_id,
                    course_title=class_item.course_title,
                    skill_track=class_item.skill_track,
                    ngt_score=ngt_lg,
                    ngt_prob=ngt_pr,
                    ngt_sig_val=ngt_sig.ngt_canon_val,
                    ngt_sig_src=ngt_sig.ngt_src_kind,
                    ngt_fb_reason=ngt_sig.ngt_fb_reason,
                    ngt_dec_reason="NGT_OVERFLOW_RANKED",
                    ngt_ood=(ngt_hit.ngt_rrf < ngt_ood_th),
                )
            )
    return ngt_chosen, ngt_qts


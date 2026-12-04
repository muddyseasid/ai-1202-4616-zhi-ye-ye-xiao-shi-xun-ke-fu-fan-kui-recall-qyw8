from typing import Dict, List, Optional, Sequence, Tuple

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.seat_cutoff_gate.contracts import (
    NightCourseAccessGrant,
    NightCourseGateDecision,
    NightCourseRestrictionRule,
)


def ngt_in_half_open(ngt_at: str, ngt_start: str, ngt_end: str) -> bool:
    return ngt_start <= ngt_at < ngt_end


def ngt_verify_user_acl(
    class_item: NightCourseCatalogItem,
    ngt_grant: Optional[NightCourseAccessGrant],
    ngt_at: str,
) -> Optional[str]:
    if ngt_grant is not None and ngt_grant.ngt_revoked:
        return "NGT_OPERATOR_SUSPENDED"
    return None


def ngt_evaluate_visibility(
    class_items: Sequence[NightCourseCatalogItem],
    ngt_rules: Sequence[NightCourseRestrictionRule],
    ngt_at: str,
    ngt_grant: Optional[NightCourseAccessGrant] = None,
) -> Tuple[List[str], List[NightCourseGateDecision], bool, str]:
    ngt_by_id: Dict[str, List[NightCourseRestrictionRule]] = {}
    for ngt_rule in ngt_rules:
        ngt_by_id.setdefault(ngt_rule.course_id, []).append(ngt_rule)

    ngt_vis: List[str] = []
    ngt_blk: List[NightCourseGateDecision] = []

    for class_item in sorted(class_items, key=lambda x: x.course_id):
        ngt_irules = sorted(ngt_by_id.get(class_item.course_id, []), key=lambda r: (r.ngt_win_start, r.ngt_block_reason))
        ngt_hit_reason: Optional[str] = None
        for ngt_rule in ngt_irules:
            if ngt_rule.ngt_is_blocked and ngt_in_half_open(ngt_at, ngt_rule.ngt_win_start, ngt_rule.ngt_win_end):
                ngt_hit_reason = ngt_rule.ngt_block_reason
                break
        if ngt_hit_reason is not None:
            ngt_blk.append(NightCourseGateDecision(class_item.course_id, False, ngt_hit_reason))
            continue

        if not ngt_in_half_open(ngt_at, class_item.ngt_win_start, class_item.ngt_win_end):
            ngt_blk.append(NightCourseGateDecision(class_item.course_id, False, "NGT_OUTSIDE_EFFECTIVE_WINDOW"))
            continue

        ngt_acl_err = ngt_verify_user_acl(class_item, ngt_grant, ngt_at)
        if ngt_acl_err is not None:
            ngt_blk.append(NightCourseGateDecision(class_item.course_id, False, ngt_acl_err))
            continue

        ngt_vis.append(class_item.course_id)

    if not class_items:
        return [], ngt_blk, False, "NGT_CORPUS_EMPTY"
    if not ngt_vis:
        ngt_top = ngt_blk[0].ngt_block_reason if ngt_blk else "NGT_ALL_MASKED"
        return [], ngt_blk, True, ngt_top
    return ngt_vis, ngt_blk, False, ""

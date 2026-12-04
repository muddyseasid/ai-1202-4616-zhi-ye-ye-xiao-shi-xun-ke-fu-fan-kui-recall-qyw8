from typing import Sequence

from nighttutor.course_intent.contracts import NightCourseParsedQuery
from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.seat_cutoff_gate.contracts import NightCourseVisibilitySnapshot
from nighttutor.class_recall.contracts import NightCourseRecallResult
from nighttutor.class_recall.track_recall import ngt_execute_recall


class NightCourseRecallService:
    def retrieve_ngt_candidates(
        self,
        ngt_parsed: NightCourseParsedQuery,
        class_items: Sequence[NightCourseCatalogItem],
        ngt_vis: NightCourseVisibilitySnapshot,
        ngt_tzone: str = "",
        ngt_bscale: float = 1.0,
        ngt_sscale: float = 1.0,
    ) -> NightCourseRecallResult:
        ngt_vset = set(ngt_vis.ngt_visible_ids)
        ngt_vitems = [it for it in class_items if it.course_id in ngt_vset]
        return ngt_execute_recall(
            ngt_vis_items=ngt_vitems,
            ngt_qterms=ngt_parsed.ngt_terms,
            ngt_tzone=ngt_tzone,
            ngt_all_masked=ngt_vis.ngt_all_masked,
            ngt_mreason=ngt_vis.ngt_mask_reason,
            ngt_bscale=ngt_bscale,
            ngt_sscale=ngt_sscale,
        )

import json
from typing import Any, Dict, List, Sequence, Tuple

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem, NightCourseRejectedRow

_NGT_EMPTY_SENTINELS = {"", "-", "n/a", "null", "none", "未知"}


def ngt_validate_stage_rows(
    ngt_raw_batch: Sequence[Dict[str, Any]],
) -> Tuple[List[NightCourseCatalogItem], List[NightCourseRejectedRow]]:
    ngt_ok: List[NightCourseCatalogItem] = []
    ngt_bad: List[NightCourseRejectedRow] = []
    ngt_seen_keys = set()

    for ngt_idx, ngt_rec in enumerate(ngt_raw_batch):
        if not isinstance(ngt_rec, dict):
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, "", "NGT_MALFORMED_ROW", "course row must be dict"))
            continue
        ngt_iid = str(ngt_rec.get("course_id", ngt_rec.get("item_id", ""))).strip()
        ngt_ttl = str(ngt_rec.get("title", ngt_rec.get("course_title", ""))).strip()
        ngt_zn = str(ngt_rec.get("skill_track", ngt_rec.get("zone", ""))).strip()
        ngt_cd = str(ngt_rec.get("spec_code", ngt_rec.get("code", ""))).strip()

        if ngt_iid.lower() in _NGT_EMPTY_SENTINELS:
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, ngt_iid, "NGT_MISSING_ID", "missing course_id"))
            continue
        if ngt_iid in ngt_seen_keys:
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, ngt_iid, "NGT_DUPLICATE_BATCH_ID", "duplicate course_id"))
            continue
        if ngt_ttl.lower() in _NGT_EMPTY_SENTINELS or ngt_zn.lower() in _NGT_EMPTY_SENTINELS or ngt_cd.lower() in _NGT_EMPTY_SENTINELS:
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, ngt_iid, "NGT_MISSING_REQUIRED_FIELD", "course title/zone/code missing"))
            continue

        ngt_rtags = ngt_rec.get("tags", [])
        if not isinstance(ngt_rtags, list) or not [t for t in ngt_rtags if str(t).strip()]:
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, ngt_iid, "NGT_EMPTY_TAGS", "course tags empty"))
            continue
        ngt_tags = tuple(str(t).strip() for t in ngt_rtags if str(t).strip())

        try:
            ngt_mv = float(ngt_rec.get("dropoff_penalty", ngt_rec.get("base_metric", -1.0)))
            ngt_sv = float(ngt_rec.get("ngt_base_score", ngt_rec.get("base_score", -1.0)))
            ngt_ep = max(1, int(ngt_rec.get("exposure_pos", 1)))
        except (TypeError, ValueError):
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, ngt_iid, "NGT_INVALID_NUMERIC", "invalid dropoff_penalty or score"))
            continue

        if ngt_mv < 0.0:
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, ngt_iid, "NGT_NEGATIVE_METRIC", f"dropoff_penalty {ngt_mv} < 0"))
            continue
        if not (0.0 <= ngt_sv <= 1.0):
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, ngt_iid, "NGT_SCORE_OUT_OF_RANGE", f"ngt_base_score {ngt_sv} out of range"))
            continue

        ngt_ws = str(ngt_rec.get("window_start", "2026-01-01T00:00:00Z")).strip()
        ngt_we = str(ngt_rec.get("window_end", "2027-06-01T00:00:00Z")).strip()
        if ngt_we <= ngt_ws:
            ngt_bad.append(NightCourseRejectedRow(ngt_idx, ngt_iid, "NGT_INVALID_WINDOW", "ngt_win_end <= ngt_win_start"))
            continue

        ngt_std_keys = {
            "course_id", "item_id", "title", "course_title", "skill_track", "zone",
            "spec_code", "code", "tags", "dropoff_penalty", "base_metric",
            "ngt_base_score", "base_score", "exposure_pos", "is_new",
            "window_start", "window_end", "extra_meta",
        }
        ngt_meta = dict(ngt_rec.get("extra_meta", {})) if isinstance(ngt_rec.get("extra_meta"), dict) else {}
        for ngt_mk, ngt_mv2 in ngt_rec.items():
            if ngt_mk not in ngt_std_keys:
                ngt_meta[ngt_mk] = ngt_mv2

        ngt_seen_keys.add(ngt_iid)
        ngt_ok.append(
            NightCourseCatalogItem(
                course_id=ngt_iid,
                course_title=ngt_ttl,
                skill_track=ngt_zn,
                course_code=ngt_cd,
                ngt_tags=ngt_tags,
                dropoff_penalty=ngt_mv,
                ngt_base_score=ngt_sv,
                course_exp_pos=ngt_ep,
                course_is_new=bool(ngt_rec.get("is_new", False)),
                ngt_win_start=ngt_ws,
                ngt_win_end=ngt_we,
                ngt_meta=ngt_meta,
            )
        )
    return ngt_ok, ngt_bad


def ngt_serialize_catalog(class_items: Sequence[NightCourseCatalogItem]) -> str:
    ngt_ord = sorted(class_items, key=lambda x: x.course_id)
    return json.dumps([it.serialize_ngt_item() for it in ngt_ord], ensure_ascii=False, sort_keys=True)


def ngt_deserialize_catalog(ngt_blob: str) -> List[NightCourseCatalogItem]:
    ngt_raw = json.loads(ngt_blob)
    ngt_out: List[NightCourseCatalogItem] = []
    for ngt_e in ngt_raw:
        ngt_out.append(
            NightCourseCatalogItem(
                course_id=str(ngt_e["course_id"]),
                course_title=str(ngt_e["title"]),
                skill_track=str(ngt_e["skill_track"]),
                course_code=str(ngt_e["spec_code"]),
                ngt_tags=tuple(ngt_e["tags"]),
                dropoff_penalty=float(ngt_e["dropoff_penalty"]),
                ngt_base_score=float(ngt_e["ngt_base_score"]),
                course_exp_pos=int(ngt_e.get("exposure_pos", 1)),
                course_is_new=bool(ngt_e.get("is_new", False)),
                ngt_win_start=str(ngt_e["window_start"]),
                ngt_win_end=str(ngt_e["window_end"]),
                ngt_meta=dict(ngt_e.get("extra_meta", {})),
            )
        )
    return ngt_out

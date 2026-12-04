import json
import sqlite3
from typing import Any, Dict, List, Sequence

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem, NightCourseEditionRecord, NightCourseStageSummary
from nighttutor.curriculum_store.term_editions import (
    ngt_deserialize_catalog,
    ngt_serialize_catalog,
    ngt_validate_stage_rows,
)


class NightCourseCatalogConflictError(RuntimeError):
    pass


class NightCourseCatalogService:
    def __init__(self, ngt_conn: sqlite3.Connection) -> None:
        self._ngt_conn = ngt_conn

    def current_ngt_cat_gen(self) -> int:
        ngt_row = self._ngt_conn.execute(
            "SELECT ngt_generation FROM ngt_edition_ledger WHERE ngt_domain_slot = ?",
            ("catalog",),
        ).fetchone()
        return int(ngt_row[0]) if ngt_row else 1

    def list_ngt_items(self) -> List[NightCourseCatalogItem]:
        ngt_rows = self._ngt_conn.execute(
            "SELECT course_id, course_title, skill_track, course_code, course_tags_json, dropoff_penalty, "
            "ngt_base_score, course_exp_pos, course_is_new, ngt_win_start, ngt_win_end, course_meta_json "
            "FROM ngt_active_courses ORDER BY course_id ASC"
        ).fetchall()
        return [
            NightCourseCatalogItem(
                course_id=r[0],
                course_title=r[1],
                skill_track=r[2],
                course_code=r[3],
                ngt_tags=tuple(json.loads(r[4])),
                dropoff_penalty=float(r[5]),
                ngt_base_score=float(r[6]),
                course_exp_pos=int(r[7]),
                course_is_new=bool(r[8]),
                ngt_win_start=r[9],
                ngt_win_end=r[10],
                ngt_meta=json.loads(r[11]),
            )
            for r in ngt_rows
        ]

    def stage_ngt_batch(self, ngt_batch_id: str, ngt_rows: Sequence[Dict[str, Any]], ngt_at: str) -> NightCourseStageSummary:
        ngt_bid = ngt_batch_id.strip()
        if not ngt_bid:
            raise ValueError("NGT_EMPTY_BATCH_ID")
        ngt_ok, ngt_bad = ngt_validate_stage_rows(ngt_rows)
        with self._ngt_conn:
            self._ngt_conn.execute("DELETE FROM ngt_staged_courses WHERE ngt_batch_id = ?", (ngt_bid,))
            for class_item in ngt_ok:
                self._ngt_conn.execute(
                    "INSERT INTO ngt_staged_courses (ngt_batch_id, course_id, ngt_snapshot_json, ngt_updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (ngt_bid, class_item.course_id, json.dumps(class_item.serialize_ngt_item(), ensure_ascii=False), ngt_at),
                )
        return NightCourseStageSummary(ngt_batch_id=ngt_bid, ngt_accepted_n=len(ngt_ok), ngt_rejected_rows=tuple(ngt_bad))

    def _save_ngt_snapshot(self, ngt_gen: int, ngt_act: str, ngt_at: str) -> NightCourseEditionRecord:
        ngt_cur = self.list_ngt_items()
        ngt_blob = ngt_serialize_catalog(ngt_cur)
        self._ngt_conn.execute(
            "INSERT OR REPLACE INTO ngt_catalog_snapshots (ngt_generation, ngt_source_action, ngt_updated_at, ngt_snapshot_json) "
            "VALUES (?, ?, ?, ?)",
            (ngt_gen, ngt_act, ngt_at, ngt_blob),
        )
        return NightCourseEditionRecord(ngt_generation=ngt_gen, ngt_item_n=len(ngt_cur), ngt_source_action=ngt_act, ngt_pub_at=ngt_at)

    def _upsert_ngt_row(self, class_item: NightCourseCatalogItem) -> None:
        self._ngt_conn.execute(
            "INSERT INTO ngt_active_courses "
            "(course_id, course_title, skill_track, course_code, course_tags_json, dropoff_penalty, "
            "ngt_base_score, course_exp_pos, course_is_new, ngt_win_start, ngt_win_end, course_meta_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(course_id) DO UPDATE SET "
            "course_title=excluded.course_title, skill_track=excluded.skill_track, course_code=excluded.course_code, "
            "course_tags_json=excluded.course_tags_json, dropoff_penalty=excluded.dropoff_penalty, "
            "ngt_base_score=excluded.ngt_base_score, course_exp_pos=excluded.course_exp_pos, "
            "course_is_new=excluded.course_is_new, ngt_win_start=excluded.ngt_win_start, "
            "ngt_win_end=excluded.ngt_win_end, course_meta_json=excluded.course_meta_json",
            (
                class_item.course_id,
                class_item.course_title,
                class_item.skill_track,
                class_item.course_code,
                json.dumps(list(class_item.ngt_tags), ensure_ascii=False),
                class_item.dropoff_penalty,
                class_item.ngt_base_score,
                class_item.course_exp_pos,
                1 if class_item.course_is_new else 0,
                class_item.ngt_win_start,
                class_item.ngt_win_end,
                json.dumps(class_item.ngt_meta, ensure_ascii=False),
            ),
        )

    def publish_ngt_batch(self, ngt_batch_id: str, ngt_exp_gen: int, ngt_at: str) -> NightCourseEditionRecord:
        ngt_live = self.current_ngt_cat_gen()
        if int(ngt_exp_gen) != ngt_live:
            raise NightCourseCatalogConflictError(f"NGT_STALE_GENERATION: expected={ngt_exp_gen} live={ngt_live}")
        ngt_staged = self._ngt_conn.execute(
            "SELECT ngt_snapshot_json FROM ngt_staged_courses WHERE ngt_batch_id = ? ORDER BY course_id ASC",
            (ngt_batch_id,),
        ).fetchall()
        if not ngt_staged:
            raise ValueError(f"NGT_EMPTY_STAGE_BATCH: {ngt_batch_id}")
        with self._ngt_conn:
            ngt_has = self._ngt_conn.execute("SELECT 1 FROM ngt_catalog_snapshots WHERE ngt_generation = ?", (ngt_live,)).fetchone()
            if ngt_has is None:
                self._save_ngt_snapshot(ngt_live, "baseline", ngt_at)
            for (ngt_pstr,) in ngt_staged:
                class_item = ngt_deserialize_catalog("[" + ngt_pstr + "]")[0]
                self._upsert_ngt_row(class_item)
            self._ngt_conn.execute("DELETE FROM ngt_staged_courses WHERE ngt_batch_id = ?", (ngt_batch_id,))
            ngt_next = ngt_live + 1
            self._ngt_conn.execute(
                "UPDATE ngt_edition_ledger SET ngt_generation = ?, ngt_updated_at = ? WHERE ngt_domain_slot = ?",
                (ngt_next, ngt_at, "catalog"),
            )
            return self._save_ngt_snapshot(ngt_next, f"publish:{ngt_batch_id}", ngt_at)

    def restore_ngt_generation(self, ngt_target_gen: int, ngt_exp_gen: int, ngt_at: str) -> NightCourseEditionRecord:
        ngt_live = self.current_ngt_cat_gen()
        if int(ngt_exp_gen) != ngt_live:
            raise NightCourseCatalogConflictError(f"NGT_STALE_GENERATION: expected={ngt_exp_gen} live={ngt_live}")
        ngt_snap = self._ngt_conn.execute(
            "SELECT ngt_snapshot_json FROM ngt_catalog_snapshots WHERE ngt_generation = ?",
            (int(ngt_target_gen),),
        ).fetchone()
        if ngt_snap is None:
            raise ValueError(f"NGT_UNKNOWN_SNAPSHOT: {ngt_target_gen}")
        class_items = ngt_deserialize_catalog(ngt_snap[0])
        with self._ngt_conn:
            self._ngt_conn.execute("DELETE FROM ngt_active_courses")
            for class_item in class_items:
                self._upsert_ngt_row(class_item)
            ngt_next = ngt_live + 1
            self._ngt_conn.execute(
                "UPDATE ngt_edition_ledger SET ngt_generation = ?, ngt_updated_at = ? WHERE ngt_domain_slot = ?",
                (ngt_next, ngt_at, "catalog"),
            )
            return self._save_ngt_snapshot(ngt_next, f"restore:{ngt_target_gen}", ngt_at)

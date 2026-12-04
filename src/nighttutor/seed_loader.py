"""职业夜校实训课负反馈召回基线样例数据与脏场景数据装载器。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_NGT_SEED_REL = Path("sample_data/baseline_seed.json")
DEFAULT_NGT_DIRTY_REL = Path("sample_data/dirty_scenario.json")


def locate_ngt_asset(rel_path: Path) -> Path:
    """从当前工作目录或包上级目录定位样例 JSON 文件。"""
    if rel_path.is_file():
        return rel_path
    pkg_root = Path(__file__).resolve().parents[2]
    candidate = pkg_root / rel_path
    if candidate.is_file():
        return candidate
    raise FileNotFoundError(f"NGT_ASSET_NOT_FOUND:{rel_path}")


def load_ngt_dirty_bundle(path: Optional[Path] = None) -> Dict[str, Any]:
    """读取脏数据演练包（含脏查询、零结果查询与含坏行的暂存批次）。"""
    target = Path(path) if path is not None else locate_ngt_asset(DEFAULT_NGT_DIRTY_REL)
    return json.loads(target.read_text(encoding="utf-8"))


def _seed_ngt_is_populated(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT COUNT(1) FROM ngt_active_courses").fetchone()
    return bool(row and int(row[0]) > 0)


def load_ngt_baseline_seed(
    conn: sqlite3.Connection,
    seed_path: Optional[Path] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """幂等装载职业夜校实训课负反馈召回基线词典、主目录、限制项、授权与遥测读数。"""
    if _seed_ngt_is_populated(conn) and not force:
        cat_cnt = int(conn.execute("SELECT COUNT(1) FROM ngt_active_courses").fetchone()[0])
        return {"seeded": False, "reason": "already_populated", "courses_count": cat_cnt}

    target = Path(seed_path) if seed_path is not None else locate_ngt_asset(DEFAULT_NGT_SEED_REL)
    payload = json.loads(target.read_text(encoding="utf-8"))
    init_at = str(payload.get("seeded_at", "2026-12-01T00:00:00Z"))

    with conn:
        if force:
            for tbl in (
                "ngt_lexicon_rules",
                "ngt_active_courses",
                "ngt_staged_courses",
                "ngt_catalog_snapshots",
                "ngt_restriction_rules",
                "ngt_telemetry_feed",
                "ngt_issued_receipts",
                "ngt_runtime_state",
            ):
                conn.execute(f"DELETE FROM {tbl}")
            for slot in ("lexicon", "catalog", "restriction", "telemetry"):
                conn.execute(
                    "INSERT OR REPLACE INTO ngt_edition_ledger (ngt_domain_slot, ngt_generation, ngt_updated_at) VALUES (?, ?, ?)",
                    (slot, 1, init_at),
                )

        for rule in payload.get("lexicon", []):
            conn.execute(
                "INSERT OR REPLACE INTO ngt_lexicon_rules "
                "(ngt_rule_id, ngt_alias_src, ngt_canon_dst, ngt_rule_prio, ngt_equiv_grp, ngt_eff_start, ngt_eff_end) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(rule["rule_id"]),
                    str(rule["source"]),
                    str(rule["canonical"]),
                    int(rule.get("priority", 10)),
                    str(rule.get("equiv_group", "")),
                    str(rule.get("eff_start", "2026-01-01T00:00:00Z")),
                    str(rule.get("eff_end", "2027-01-01T00:00:00Z")),
                ),
            )

        snapshot_items = []
        for row in payload.get("items", []):
            extra = dict(row.get("extra_meta", {}))
            tags = list(row.get("tags", []))
            conn.execute(
                "INSERT OR REPLACE INTO ngt_active_courses "
                "(course_id, course_title, skill_track, course_code, course_tags_json, dropoff_penalty, "
                "ngt_base_score, course_exp_pos, course_is_new, ngt_win_start, ngt_win_end, course_meta_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(row["item_id"]),
                    str(row["title"]),
                    str(row["zone"]),
                    str(row["code"]),
                    json.dumps(tags, ensure_ascii=False),
                    float(row["base_metric"]),
                    float(row["base_score"]),
                    int(row.get("exposure_pos", 1)),
                    1 if row.get("is_new", False) else 0,
                    str(row.get("window_start", "2026-01-01T00:00:00Z")),
                    str(row.get("window_end", "2027-06-01T00:00:00Z")),
                    json.dumps(extra, ensure_ascii=False),
                ),
            )
            snapshot_items.append(
                {
                    "course_id": str(row["item_id"]),
                    "title": str(row["title"]),
                    "skill_track": str(row["zone"]),
                    "spec_code": str(row["code"]),
                    "tags": tags,
                    "dropoff_penalty": float(row["base_metric"]),
                    "ngt_base_score": float(row["base_score"]),
                    "exposure_pos": int(row.get("exposure_pos", 1)),
                    "is_new": bool(row.get("is_new", False)),
                    "window_start": str(row.get("window_start", "2026-01-01T00:00:00Z")),
                    "window_end": str(row.get("window_end", "2027-06-01T00:00:00Z")),
                    "extra_meta": extra,
                }
            )

        conn.execute(
            "INSERT OR REPLACE INTO ngt_catalog_snapshots (ngt_generation, ngt_source_action, ngt_updated_at, ngt_snapshot_json) "
            "VALUES (?, ?, ?, ?)",
            (1, "seed_baseline", init_at, json.dumps(snapshot_items, ensure_ascii=False)),
        )

        for rest in payload.get("restrictions", []):
            conn.execute(
                "INSERT OR REPLACE INTO ngt_restriction_rules "
                "(course_id, ngt_block_reason, ngt_win_start, ngt_win_end, ngt_is_blocked) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    str(rest["item_id"]),
                    str(rest.get("reason", "NGT_HOLD")),
                    str(rest.get("win_start", "2026-01-01T00:00:00Z")),
                    str(rest.get("win_end", "2027-01-01T00:00:00Z")),
                    1 if rest.get("suspended", True) else 0,
                ),
            )

        for grant in payload.get("grants", []):
            uid = str(grant["user_id"]).strip()
            if uid:
                conn.execute(
                    "INSERT OR REPLACE INTO ngt_runtime_state (ngt_state_key, ngt_state_json, ngt_updated_at) "
                    "VALUES (?, ?, ?)",
                    (f"ngt_grant:{uid}", json.dumps(grant, ensure_ascii=False), init_at),
                )

        for pt in payload.get("telemetry", []):
            conn.execute(
                "INSERT INTO ngt_telemetry_feed "
                "(course_id, ngt_obs_val, ngt_obs_unit, ngt_schema_ver, ngt_sampled_at, ngt_arrived_at, "
                "ngt_exp_arm, ngt_arm_impr, ngt_arm_fail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(pt["item_id"]),
                    float(pt["value"]),
                    str(pt.get("unit", "ratio")),
                    str(pt.get("schema_ver", "v2")),
                    str(pt.get("sampled_at", init_at)),
                    str(pt.get("ingested_at", init_at)),
                    str(pt.get("arm", "")),
                    int(pt.get("exposures", 0)),
                    int(pt.get("failures", 0)),
                ),
            )

        conn.execute(
            "INSERT OR REPLACE INTO ngt_runtime_state (ngt_state_key, ngt_state_json, ngt_updated_at) VALUES (?, ?, ?)",
            ("ngt_telemetry_schema", "v2", init_at),
        )

    return {
        "seeded": True,
        "lexicon_count": len(payload.get("lexicon", [])),
        "courses_count": len(payload.get("items", [])),
        "restriction_count": len(payload.get("restrictions", [])),
        "telemetry_count": len(payload.get("telemetry", [])),
        "grant_count": len(payload.get("grants", [])),
    }

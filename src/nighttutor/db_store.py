"""职业夜校实训课负反馈召回 SQLite WAL 持久化存储层。"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Dict, Optional, Tuple

DEFAULT_NGT_DB_REL = Path("data/nighttutor_ledger.sqlite3")
NGT_EDITION_SLOTS: Tuple[str, ...] = ("lexicon", "catalog", "restriction", "telemetry")


def resolve_ngt_db_path(explicit_path: Optional[str] = None) -> Path:
    """按参数与环境变量 NIGHTTUTOR_DB_PATH 解析 SQLite 数据库文件路径。"""
    raw_path = explicit_path or os.environ.get("NIGHTTUTOR_DB_PATH", "").strip()
    if raw_path:
        return Path(raw_path).expanduser()
    return DEFAULT_NGT_DB_REL


def _build_ngt_schema_statements() -> Tuple[str, ...]:
    """构造职业夜校实训课负反馈召回所需的 9 张业务与版本台账表 DDL。"""
    return (
        """
        CREATE TABLE IF NOT EXISTS ngt_edition_ledger (
            ngt_domain_slot TEXT PRIMARY KEY,
            ngt_generation INTEGER NOT NULL,
            ngt_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ngt_lexicon_rules (
            ngt_rule_id TEXT PRIMARY KEY,
            ngt_alias_src TEXT NOT NULL,
            ngt_canon_dst TEXT NOT NULL,
            ngt_rule_prio INTEGER NOT NULL,
            ngt_equiv_grp TEXT NOT NULL,
            ngt_eff_start TEXT NOT NULL,
            ngt_eff_end TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ngt_active_courses (
            course_id TEXT PRIMARY KEY,
            course_title TEXT NOT NULL,
            skill_track TEXT NOT NULL,
            course_code TEXT NOT NULL,
            course_tags_json TEXT NOT NULL,
            dropoff_penalty REAL NOT NULL,
            ngt_base_score REAL NOT NULL,
            course_exp_pos INTEGER NOT NULL,
            course_is_new INTEGER NOT NULL,
            ngt_win_start TEXT NOT NULL,
            ngt_win_end TEXT NOT NULL,
            course_meta_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ngt_staged_courses (
            ngt_batch_id TEXT NOT NULL,
            course_id TEXT NOT NULL,
            ngt_snapshot_json TEXT NOT NULL,
            ngt_updated_at TEXT NOT NULL,
            PRIMARY KEY (ngt_batch_id, course_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ngt_catalog_snapshots (
            ngt_generation INTEGER PRIMARY KEY,
            ngt_source_action TEXT NOT NULL,
            ngt_updated_at TEXT NOT NULL,
            ngt_snapshot_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ngt_restriction_rules (
            course_id TEXT NOT NULL,
            ngt_block_reason TEXT NOT NULL,
            ngt_win_start TEXT NOT NULL,
            ngt_win_end TEXT NOT NULL,
            ngt_is_blocked INTEGER NOT NULL,
            PRIMARY KEY (course_id, ngt_win_start)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ngt_telemetry_feed (
            course_id TEXT NOT NULL,
            ngt_obs_val REAL NOT NULL,
            ngt_obs_unit TEXT NOT NULL,
            ngt_schema_ver TEXT NOT NULL,
            ngt_sampled_at TEXT NOT NULL,
            ngt_arrived_at TEXT NOT NULL,
            ngt_exp_arm TEXT NOT NULL,
            ngt_arm_impr INTEGER NOT NULL,
            ngt_arm_fail INTEGER NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ngt_issued_receipts (
            ngt_receipt_id TEXT PRIMARY KEY,
            ngt_issued_at TEXT NOT NULL,
            ngt_query_text TEXT NOT NULL,
            ngt_outcome_code TEXT NOT NULL,
            ngt_editions_json TEXT NOT NULL,
            ngt_edition_digest TEXT NOT NULL,
            ngt_result_ids_json TEXT NOT NULL,
            ngt_feedback_cnt INTEGER NOT NULL DEFAULT 0,
            ngt_state_epoch INTEGER NOT NULL DEFAULT 0
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ngt_runtime_state (
            ngt_state_key TEXT PRIMARY KEY,
            ngt_state_json TEXT NOT NULL,
            ngt_updated_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_ngt_tel_item ON ngt_telemetry_feed (course_id, ngt_sampled_at)",
        "CREATE INDEX IF NOT EXISTS idx_ngt_rest_item ON ngt_restriction_rules (course_id, ngt_is_blocked)",
    )


class NightSchoolLedger:
    """管理职业夜校实训课负反馈召回的 SQLite WAL 连接、表结构初始化与状态统计。"""

    def __init__(self, db_path: Path) -> None:
        self.ngt_db_path = Path(db_path)
        self.ngt_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._ngt_conn: sqlite3.Connection = sqlite3.connect(
            str(self.ngt_db_path),
            check_same_thread=False,
            timeout=15.0,
        )
        self._ngt_conn.execute("PRAGMA journal_mode=WAL")
        self._ngt_conn.execute("PRAGMA synchronous=NORMAL")
        self._ngt_conn.execute("PRAGMA foreign_keys=ON")
        self._ngt_conn.execute("PRAGMA busy_timeout=5000")
        self.initialize_ngt_schema()

    @property
    def connection(self) -> sqlite3.Connection:
        return self._ngt_conn

    def initialize_ngt_schema(self, init_at: str = "2026-12-01T00:00:00Z") -> None:
        with self._ngt_conn:
            for ddl_sql in _build_ngt_schema_statements():
                self._ngt_conn.execute(ddl_sql)
            self._migrate_ngt_schema()
            for slot_name in NGT_EDITION_SLOTS:
                self._ngt_conn.execute(
                    "INSERT OR IGNORE INTO ngt_edition_ledger (ngt_domain_slot, ngt_generation, ngt_updated_at) VALUES (?, ?, ?)",
                    (slot_name, 1, init_at),
                )

    def _migrate_ngt_schema(self) -> None:
        """对早期快照数据库做幂等列迁移（回执绑定实验状态纪元）。"""
        ngt_cols = {
            str(row[1])
            for row in self._ngt_conn.execute("PRAGMA table_info(ngt_issued_receipts)").fetchall()
        }
        if "ngt_state_epoch" not in ngt_cols:
            self._ngt_conn.execute(
                "ALTER TABLE ngt_issued_receipts ADD COLUMN ngt_state_epoch INTEGER NOT NULL DEFAULT 0"
            )

    def fetch_ngt_counts(self) -> Dict[str, int]:
        """返回关键表当前记录数，用于健康检查与运维巡检。"""
        table_map = {
            "lexicon_rules": "ngt_lexicon_rules",
            "courses": "ngt_active_courses",
            "staged_rows": "ngt_staged_courses",
            "snapshots": "ngt_catalog_snapshots",
            "restrictions": "ngt_restriction_rules",
            "telemetry_points": "ngt_telemetry_feed",
            "receipts": "ngt_issued_receipts",
        }
        counts: Dict[str, int] = {}
        for label, tbl_name in table_map.items():
            row = self._ngt_conn.execute(f"SELECT COUNT(1) FROM {tbl_name}").fetchone()
            counts[label] = int(row[0]) if row else 0
        return counts

    def read_ngt_journal_mode(self) -> str:
        row = self._ngt_conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0]).lower() if row else "unknown"

    def close(self) -> None:
        if self._ngt_conn is not None:
            self._ngt_conn.close()

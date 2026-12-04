import sqlite3
from typing import Any, Dict, List, Sequence

from nighttutor.curriculum_store.contracts import NightCourseCatalogItem
from nighttutor.feedback_decay.contracts import NightCourseSignalBundle, NightCourseTelemetryPoint
from nighttutor.feedback_decay.dropoff_model import (
    ngt_compute_srm_guardrail,
    ngt_convert_to_canonical_unit,
    ngt_resolve_point_in_time_signals,
)


class NightCourseTelemetryService:
    def __init__(self, ngt_conn: sqlite3.Connection) -> None:
        self._ngt_conn = ngt_conn

    def current_ngt_tel_gen(self) -> int:
        ngt_row = self._ngt_conn.execute(
            "SELECT ngt_generation FROM ngt_edition_ledger WHERE ngt_domain_slot = ?",
            ("telemetry",),
        ).fetchone()
        return int(ngt_row[0]) if ngt_row else 1

    def active_ngt_schema(self) -> str:
        ngt_row = self._ngt_conn.execute(
            "SELECT ngt_state_json FROM ngt_runtime_state WHERE ngt_state_key = ?",
            ("ngt_telemetry_schema",),
        ).fetchone()
        return str(ngt_row[0]) if ngt_row else "v2"

    def list_ngt_points(self) -> List[NightCourseTelemetryPoint]:
        ngt_rows = self._ngt_conn.execute(
            "SELECT course_id, ngt_obs_val, ngt_obs_unit, ngt_schema_ver, ngt_sampled_at, ngt_arrived_at, ngt_exp_arm, ngt_arm_impr, ngt_arm_fail "
            "FROM ngt_telemetry_feed ORDER BY ngt_sampled_at ASC, ngt_arrived_at ASC"
        ).fetchall()
        return [
            NightCourseTelemetryPoint(
                course_id=r[0],
                ngt_obs_val=float(r[1]),
                ngt_obs_unit=r[2],
                ngt_schema_ver=r[3],
                ngt_sampled_at=r[4],
                ngt_arrived_at=r[5],
                ngt_exp_arm=r[6],
                ngt_arm_impr=int(r[7]),
                ngt_arm_fail=int(r[8]),
            )
            for r in ngt_rows
        ]

    def ingest_ngt_point(self, ngt_payload: Dict[str, Any], ngt_at: str) -> Dict[str, Any]:
        ngt_tid = str(ngt_payload.get("course_id", ngt_payload.get("item_id", ""))).strip()
        ngt_u = str(ngt_payload.get("unit", "ratio")).strip()
        ngt_sv = str(ngt_payload.get("schema_ver", "v2")).strip()
        ngt_sa = str(ngt_payload.get("sampled_at", ngt_at)).strip()
        ngt_ia = str(ngt_payload.get("ingested_at", ngt_at)).strip()
        ngt_rv = float(ngt_payload.get("value", ngt_payload.get("raw_value", 0.0)))
        ngt_cv, ngt_cu = ngt_convert_to_canonical_unit(ngt_rv, ngt_u)
        ngt_arm = str(ngt_payload.get("arm", "")).strip()
        ngt_exp = int(ngt_payload.get("exposures", 0))
        ngt_fl = int(ngt_payload.get("failures", 0))
        if not ngt_tid:
            raise ValueError("NGT_MISSING_TELEMETRY_ID")
        with self._ngt_conn:
            self._ngt_conn.execute(
                "INSERT INTO ngt_telemetry_feed "
                "(course_id, ngt_obs_val, ngt_obs_unit, ngt_schema_ver, ngt_sampled_at, ngt_arrived_at, ngt_exp_arm, ngt_arm_impr, ngt_arm_fail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ngt_tid, ngt_rv, ngt_u, ngt_sv, ngt_sa, ngt_ia, ngt_arm, ngt_exp, ngt_fl),
            )
            self._ngt_conn.execute(
                "INSERT INTO ngt_runtime_state (ngt_state_key, ngt_state_json, ngt_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(ngt_state_key) DO UPDATE SET ngt_state_json=excluded.ngt_state_json, ngt_updated_at=excluded.ngt_updated_at",
                ("ngt_telemetry_schema", ngt_sv, ngt_at),
            )
            self._ngt_conn.execute(
                "UPDATE ngt_edition_ledger SET ngt_generation = ngt_generation + 1, ngt_updated_at = ? WHERE ngt_domain_slot = ?",
                (ngt_at, "telemetry"),
            )
        return {
            "course_id": ngt_tid,
            "canonical_value": ngt_cv,
            "canonical_unit": ngt_cu,
            "schema_ver": ngt_sv,
            "telemetry_generation": self.current_ngt_tel_gen(),
        }

    def resolve_ngt_bundle(self, class_items: Sequence[NightCourseCatalogItem], ngt_at: str) -> NightCourseSignalBundle:
        ngt_readings = self.list_ngt_points()
        ngt_res = ngt_resolve_point_in_time_signals(class_items, ngt_readings, ngt_at)
        ngt_grd = ngt_compute_srm_guardrail(ngt_readings, ngt_at)
        return NightCourseSignalBundle(
            ngt_tel_gen=self.current_ngt_tel_gen(),
            ngt_active_schema=self.active_ngt_schema(),
            ngt_signals=ngt_res,
            ngt_guardrail=ngt_grd,
        )

"""职业夜校实训课负反馈召回后端服务包。"""

from nighttutor.db_store import NightSchoolLedger, resolve_ngt_db_path
from nighttutor.pipeline import CourseSlatePipeline
from nighttutor.seed_loader import load_ngt_baseline_seed, load_ngt_dirty_bundle

PACKAGE_NAME = "nighttutor"
SERVICE_TITLE = "职业夜校实训课负反馈召回"
DEFAULT_PORT = 18255
DEFAULT_ENDPOINT = "/api/v1/courses"
METRIC_FIELD = "dropoff_penalty"
METRIC_UNIT = "ratio"
ALT_METRIC_UNIT = "pct"
ZONE_FIELD = "skill_track"
ARCHETYPE_MODE = "feedback"
RESULT_COLLECTION_KEY = "course_slate"


def describe_ngt_package() -> dict[str, object]:
    """返回服务包元信息，便于自检与路由清单核对。"""
    return {
        "package": PACKAGE_NAME,
        "title": SERVICE_TITLE,
        "port": DEFAULT_PORT,
        "endpoint": DEFAULT_ENDPOINT,
        "metric": METRIC_FIELD,
        "unit": METRIC_UNIT,
        "zone_field": ZONE_FIELD,
        "mode": ARCHETYPE_MODE,
    }


__all__ = [
    "ARCHETYPE_MODE",
    "DEFAULT_ENDPOINT",
    "DEFAULT_PORT",
    "METRIC_FIELD",
    "METRIC_UNIT",
    "PACKAGE_NAME",
    "RESULT_COLLECTION_KEY",
    "SERVICE_TITLE",
    "ZONE_FIELD",
    "NightSchoolLedger",
    "CourseSlatePipeline",
    "describe_ngt_package",
    "load_ngt_baseline_seed",
    "load_ngt_dirty_bundle",
    "resolve_ngt_db_path",
]

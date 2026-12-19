"""Shared domain constants: categories, Korean labels, and timezone helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
KOREAN_WEEKDAYS = ("월", "화", "수", "목", "금", "토", "일")

# Controlled Category Taxonomy (DB key -> Korean UI display label)
CATEGORIES: list[tuple[str, str]] = [
    ("policy_strategy", "법규 및 전략"),
    ("tech_tools", "기술 및 도구"),
    ("incident_recovery", "사고 및 복구"),
]

DEFAULT_CATEGORY = "policy_strategy"
CATEGORY_LABELS: dict[str, str] = dict(CATEGORIES)
CATEGORY_KEYS: frozenset[str] = frozenset(CATEGORY_LABELS.keys())
LABEL_TO_CATEGORY_KEY: dict[str, str] = {label: key for key, label in CATEGORIES}

# Legacy / alias mappings for graceful fallback
_LEGACY_CATEGORY_MAP: dict[str, str] = {
    "enterprise_supply": "policy_strategy",
    "research_trends": "policy_strategy",
    "other": "policy_strategy",
    "기업 및 공급망": "policy_strategy",
    "연구 및 동향": "policy_strategy",
    "기타": "policy_strategy",
}


def normalize_category(value: str | None) -> str:
    """Map a DB category key or Korean display label to one of the 3 canonical DB keys."""
    if not value:
        return DEFAULT_CATEGORY
    cleaned = value.strip()
    if cleaned in CATEGORY_KEYS:
        return cleaned
    if cleaned in LABEL_TO_CATEGORY_KEY:
        return LABEL_TO_CATEGORY_KEY[cleaned]
    if cleaned in _LEGACY_CATEGORY_MAP:
        return _LEGACY_CATEGORY_MAP[cleaned]
    lowered = cleaned.lower()
    if lowered in CATEGORY_KEYS:
        return lowered
    if lowered in _LEGACY_CATEGORY_MAP:
        return _LEGACY_CATEGORY_MAP[lowered]
    # Fuzzy match for minor whitespace/formatting variations from LLMs
    compact = cleaned.replace(" ", "")
    for label, key in LABEL_TO_CATEGORY_KEY.items():
        if label.replace(" ", "") == compact:
            return key
    return DEFAULT_CATEGORY


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def to_kst_date(iso_timestamp: str) -> str:
    """Convert an ISO-8601 timestamp string to YYYY-MM-DD in Asia/Seoul timezone."""
    dt = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(KST).strftime("%Y-%m-%d")


def format_korean_date(date_str: str) -> str:
    """Format 'YYYY-MM-DD' as 'YYYY-MM-DD (요일)'."""
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        return f"{date_str} ({KOREAN_WEEKDAYS[dt.weekday()]})"
    except ValueError:
        return date_str

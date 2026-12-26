"""Common collector interfaces and data models for Plan A1, Plan A2, and Plan B."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Protocol


def normalize_title(title: str) -> str:
    """Normalize a news title for near-duplicate syndication detection."""
    cleaned = title.lower().strip()
    # Remove punctuation/symbols, keep word chars (including Hangul) and spaces
    cleaned = re.sub(r"[^\w\s]", " ", cleaned, flags=re.UNICODE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def normalized_title_hash(title: str) -> str:
    return hashlib.sha256(normalize_title(title).encode("utf-8")).hexdigest()


@dataclass
class DiscoveredItem:
    source_guid: str
    url: str
    title: str
    published_at: str  # ISO-8601 UTC
    published_date: str  # YYYY-MM-DD in Asia/Seoul
    publisher_name: str | None = None
    google_news_url: str | None = None
    summary_hint: str | None = None

    @property
    def title_hash(self) -> str:
        return normalized_title_hash(self.title)


@dataclass
class CollectResult:
    items: list[DiscoveredItem] = field(default_factory=list)
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False


class SourceCollector(Protocol):
    async def collect(
        self,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> CollectResult:
        ...

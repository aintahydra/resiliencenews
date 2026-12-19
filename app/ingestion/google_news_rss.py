"""Plan A1: Google News Search RSS collector."""

from __future__ import annotations

import asyncio
import calendar
import hashlib
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser
import httpx

from app.constants import to_kst_date, utc_now_iso
from app.ingestion.base import CollectResult, DiscoveredItem
from app.ingestion.extractor import USER_AGENT, validate_url_ssrf

logger = logging.getLogger(__name__)


def parse_entry_datetime(entry: Any) -> str:
    """Parse feedparser entry publication timestamp to ISO-8601 UTC."""
    for attr in ("published_parsed", "updated_parsed"):
        st = getattr(entry, attr, None)
        if st:
            ts = calendar.timegm(st)
            return datetime.fromtimestamp(ts, tz=timezone.utc).replace(microsecond=0).isoformat()
    for attr in ("published", "updated"):
        raw = getattr(entry, attr, None)
        if raw:
            try:
                dt = parsedate_to_datetime(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
            except Exception:
                pass
    return utc_now_iso()


def split_google_news_title(raw_title: str, source_name: str | None) -> tuple[str, str | None]:
    """Strip trailing ' - Publisher' suffix commonly appended by Google News RSS."""
    title = raw_title.strip()
    publisher = source_name.strip() if source_name else None
    if publisher and title.endswith(f" - {publisher}"):
        title = title[: -(len(publisher) + 3)].strip()
    elif " - " in title and not publisher:
        head, tail = title.rsplit(" - ", 1)
        if head and 2 <= len(tail) <= 60:
            title = head.strip()
            publisher = tail.strip()
    return title, publisher


class GoogleNewsRSSCollector:
    """Collects news items from a Google News Search RSS 2.0 feed."""

    def __init__(self, url: str, *, timeout: float = 20.0) -> None:
        self.url = url
        self.timeout = timeout

    async def collect(
        self,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> CollectResult:
        await asyncio.to_thread(validate_url_ssrf, self.url)

        headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml"}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        async with httpx.AsyncClient(
            http2=True, timeout=self.timeout, follow_redirects=True, headers=headers
        ) as client:
            resp = await client.get(self.url)

        if resp.status_code == 304:
            return CollectResult(
                items=[],
                etag=resp.headers.get("etag") or etag,
                last_modified=resp.headers.get("last-modified") or last_modified,
                not_modified=True,
            )

        resp.raise_for_status()
        parsed = await asyncio.to_thread(feedparser.parse, resp.content)
        items: list[DiscoveredItem] = []

        for entry in parsed.entries:
            link = (getattr(entry, "link", None) or "").strip()
            raw_title = (getattr(entry, "title", None) or "").strip()
            if not link or not raw_title:
                continue

            src_obj = getattr(entry, "source", None)
            src_title = getattr(src_obj, "title", None) if src_obj else None
            clean_title, publisher = split_google_news_title(raw_title, src_title)

            guid = (getattr(entry, "id", None) or getattr(entry, "guid", None) or "").strip()
            if not guid:
                guid = hashlib.sha256(f"{link}|{raw_title}".encode("utf-8")).hexdigest()

            pub_iso = parse_entry_datetime(entry)
            pub_date = to_kst_date(pub_iso)
            summary_hint = (getattr(entry, "summary", None) or "").strip() or None

            items.append(
                DiscoveredItem(
                    source_guid=guid,
                    url=link,
                    google_news_url=link,
                    title=clean_title,
                    publisher_name=publisher,
                    published_at=pub_iso,
                    published_date=pub_date,
                    summary_hint=summary_hint,
                )
            )

        return CollectResult(
            items=items,
            etag=resp.headers.get("etag"),
            last_modified=resp.headers.get("last-modified"),
            not_modified=False,
        )

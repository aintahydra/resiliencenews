"""Plan A2: Curated direct RSS/Atom feed collector with optional keyword pre-filtering."""

from __future__ import annotations

import asyncio
import hashlib
import logging

import feedparser
import httpx

from app.constants import to_kst_date
from app.ingestion.base import CollectResult, DiscoveredItem
from app.ingestion.extractor import USER_AGENT, validate_url_ssrf
from app.ingestion.google_news_rss import parse_entry_datetime

logger = logging.getLogger(__name__)


class DirectRSSCollector:
    """Collects news items from standard RSS/Atom feeds with optional keyword filtering."""

    def __init__(
        self,
        url: str,
        *,
        source_name: str | None = None,
        keywords: list[str] | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.url = url
        self.source_name = source_name
        self.keywords = [kw.strip().lower() for kw in (keywords or []) if kw and kw.strip()]
        self.timeout = timeout

    def _matches_keywords(self, title: str, summary: str | None) -> bool:
        if not self.keywords:
            return True
        haystack = f"{title} {summary or ''}".lower()
        return any(kw in haystack for kw in self.keywords)

    async def collect(
        self,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> CollectResult:
        await asyncio.to_thread(validate_url_ssrf, self.url)

        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
        }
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
        feed_title = getattr(parsed.feed, "title", None) or self.source_name
        items: list[DiscoveredItem] = []

        for entry in parsed.entries:
            link = (getattr(entry, "link", None) or "").strip()
            title = (getattr(entry, "title", None) or "").strip()
            if not link or not title:
                continue

            summary_hint = (getattr(entry, "summary", None) or "").strip() or None
            if not self._matches_keywords(title, summary_hint):
                continue

            guid = (getattr(entry, "id", None) or getattr(entry, "guid", None) or "").strip()
            if not guid:
                guid = hashlib.sha256(f"{link}|{title}".encode("utf-8")).hexdigest()

            pub_iso = parse_entry_datetime(entry)
            pub_date = to_kst_date(pub_iso)

            items.append(
                DiscoveredItem(
                    source_guid=guid,
                    url=link,
                    google_news_url=None,
                    title=title,
                    publisher_name=str(feed_title).strip() if feed_title else None,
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

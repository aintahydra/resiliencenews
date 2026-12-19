"""Plan B (Fallback): Optional Playwright-based news collector for non-RSS pages."""

from __future__ import annotations

import hashlib
import logging
from urllib.parse import urljoin

from app.constants import to_kst_date, utc_now_iso
from app.ingestion.base import CollectResult, DiscoveredItem

logger = logging.getLogger(__name__)


class PlaywrightScraperCollector:
    """Fallback browser scraper implementing SourceCollector (requires optional playwright extra)."""

    def __init__(self, url: str, *, source_name: str | None = None, timeout_ms: int = 30000) -> None:
        self.url = url
        self.source_name = source_name
        self.timeout_ms = timeout_ms

    async def collect(
        self,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> CollectResult:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Plan B Playwright collector requires the optional 'playwright' dependency. "
                "Install with: uv pip install -e '.[playwright]' && playwright install chromium"
            ) from exc

        items: list[DiscoveredItem] = []
        now_iso = utc_now_iso()
        now_date = to_kst_date(now_iso)

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.goto(self.url, wait_until="networkidle", timeout=self.timeout_ms)
                anchors = await page.eval_on_selector_all(
                    "article a[href]",
                    """els => els.map(a => ({
                        href: a.getAttribute('href') || '',
                        text: (a.innerText || '').trim()
                    })).filter(x => x.href && x.text.length >= 15)""",
                )
            finally:
                await browser.close()

        seen: set[str] = set()
        for row in anchors:
            full_url = urljoin(self.url, row["href"])
            if full_url in seen:
                continue
            seen.add(full_url)
            title = row["text"]
            guid = hashlib.sha256(f"{full_url}|{title}".encode("utf-8")).hexdigest()
            is_gnews = "news.google.com" in full_url
            items.append(
                DiscoveredItem(
                    source_guid=guid,
                    url=full_url,
                    google_news_url=full_url if is_gnews else None,
                    title=title,
                    publisher_name=self.source_name,
                    published_at=now_iso,
                    published_date=now_date,
                )
            )

        return CollectResult(items=items)

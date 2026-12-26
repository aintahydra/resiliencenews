"""URL normalization, safety validation, and Google News redirect resolution."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

logger = logging.getLogger(__name__)

TRACKING_QUERY_PREFIXES = ("utm_",)
TRACKING_QUERY_KEYS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "oc",
        "ref",
        "ref_src",
        "ref_url",
        "mc_cid",
        "mc_eid",
        "igshid",
        "mkt_tok",
        "ved",
        "usg",
    }
)


def is_safe_http_url(url: str | None) -> bool:
    """Validate that a URL strictly uses http:// or https:// with a non-empty host."""
    if not url or not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)


def is_google_news_url(url: str) -> bool:
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    host = parts.hostname.lower() if parts.hostname else ""
    return host == "news.google.com" and (
        "/rss/articles/" in parts.path or "/articles/" in parts.path or "/read/" in parts.path
    )


def normalize_url(url: str) -> str:
    """Strip tracking parameters, normalize scheme/host casing, remove fragment & default port."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower() or "https"
    hostname = (parts.hostname or "").lower()
    port = parts.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = f"{hostname}:{port}" if port else hostname

    path = parts.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_KEYS
        and not any(k.lower().startswith(pref) for pref in TRACKING_QUERY_PREFIXES)
    ]
    filtered_query.sort()
    query = urlencode(filtered_query, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()


class GoogleNewsURLResolver:
    """2-tier resolver for Google News redirect URLs with per-request rate limiting."""

    def __init__(
        self,
        *,
        min_interval_seconds: float = 1.5,
        max_jitter_seconds: float = 0.5,
        enable_playwright_fallback: bool = False,
    ) -> None:
        self._min_interval = min_interval_seconds
        self._max_jitter = max_jitter_seconds
        self._enable_playwright = enable_playwright_fallback
        self._lock = asyncio.Lock()
        self._last_request_ts = 0.0

    async def resolve(self, url: str) -> str:
        """Resolve a Google News URL to its canonical publisher URL, or normalize direct URLs."""
        if not is_google_news_url(url):
            return normalize_url(url)

        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            wait_for = self._min_interval - elapsed
            if wait_for > 0:
                await asyncio.sleep(wait_for + random.uniform(0.0, self._max_jitter))
            self._last_request_ts = time.monotonic()

        # Tier 1: googlenewsdecoder (batchexecute / token decoding)
        decoded = await self._decode_tier1(url)
        if decoded and is_safe_http_url(decoded) and not is_google_news_url(decoded):
            return normalize_url(decoded)

        # Tier 2: Optional Playwright fallback
        if self._enable_playwright:
            pw_url = await self._decode_tier2_playwright(url)
            if pw_url and is_safe_http_url(pw_url) and not is_google_news_url(pw_url):
                return normalize_url(pw_url)

        raise RuntimeError(f"Could not resolve Google News URL: {url}")

    async def _decode_tier1(self, url: str) -> str | None:
        try:
            import googlenewsdecoder
        except ImportError:
            logger.warning("googlenewsdecoder is not installed.")
            return None

        try:
            # googlenewsdecoder >= 0.2.x provides native async gnews_decoder_async
            if hasattr(googlenewsdecoder, "gnews_decoder_async"):
                result = await googlenewsdecoder.gnews_decoder_async(url, timeout=15.0)
            elif hasattr(googlenewsdecoder, "gnewsdecoder"):
                result = await asyncio.to_thread(googlenewsdecoder.gnewsdecoder, url, None, None, 15.0)
            elif hasattr(googlenewsdecoder, "new_decoderv1"):
                result = await asyncio.to_thread(googlenewsdecoder.new_decoderv1, url, 1)
            else:
                logger.warning("Unsupported googlenewsdecoder version: no known decoder function found.")
                return None

            if isinstance(result, dict) and (result.get("success") or result.get("status")):
                decoded_url = result.get("decoded_url")
                if isinstance(decoded_url, str) and decoded_url:
                    return decoded_url
            logger.debug("googlenewsdecoder failed for %s: %s", url, result)
        except Exception as exc:
            logger.warning("Tier 1 Google News decode error for %s: %s", url, exc)
        return None

    async def _decode_tier2_playwright(self, url: str) -> str | None:
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.debug("Playwright not installed; skipping Tier 2 URL resolution.")
            return None

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page = await browser.new_page()
                    await page.goto(url, wait_until="domcontentloaded", timeout=20000)
                    try:
                        await page.wait_for_url(
                            lambda u: "news.google.com" not in u, timeout=10000
                        )
                    except Exception:
                        pass
                    return page.url
                finally:
                    await browser.close()
        except Exception as exc:
            logger.warning("Tier 2 Playwright decode error for %s: %s", url, exc)
            return None

"""SSRF-safe HTTP article fetcher, Trafilatura/Readability extractor, and source_lang detector."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
import trafilatura
from bs4 import BeautifulSoup
from readability import Document

from app.ingestion.url_resolver import is_safe_http_url, normalize_url

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

PAYWALL_HTTP_STATUSES = frozenset({401, 402, 403, 429})
MAX_REDIRECTS = 5
MIN_EXTRACTED_CHARS = 250
TRAFILATURA_FALLBACK_THRESHOLD = 300

# Signals of anti-bot / CAPTCHA / hard paywall interstitial pages (never bypass!)
INTERSTITIAL_PATTERNS = (
    re.compile(r"verify you are human", re.IGNORECASE),
    re.compile(r"checking your browser before accessing", re.IGNORECASE),
    re.compile(r"enable javascript and cookies to continue", re.IGNORECASE),
    re.compile(r"cf-turnstile|g-recaptcha|h-captcha", re.IGNORECASE),
    re.compile(r"subscribe to continue reading|already a subscriber\? sign in", re.IGNORECASE),
)

HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3131-\u318e]")


class SSRFBlockedError(ValueError):
    """Raised when a target URL resolves to a blocked private/internal IP address."""


class PaywallOrBotGateError(RuntimeError):
    """Raised when a site blocks access via paywall, 401/402/403/429, or anti-bot gate."""

    def __init__(self, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status


@dataclass
class ExtractedArticle:
    text: str
    source_lang: str
    http_status: int
    canonical_url: str | None = None
    title: str | None = None
    publisher_name: str | None = None


def _is_disallowed_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_url_ssrf(url: str) -> None:
    """Resolve DNS for the URL hostname and reject loopback, private, link-local, and reserved IPs."""
    if not is_safe_http_url(url):
        raise SSRFBlockedError(f"Unsupported or invalid URL scheme: {url}")

    parts = urlsplit(url)
    hostname = parts.hostname
    if not hostname:
        raise SSRFBlockedError(f"Missing hostname in URL: {url}")

    lowered = hostname.lower()
    if lowered in ("localhost", "localhost.localdomain") or lowered.endswith(".local"):
        raise SSRFBlockedError(f"Blocked local hostname: {hostname}")

    # Direct IP literal check
    try:
        if _is_disallowed_ip(hostname):
            raise SSRFBlockedError(f"Blocked private/internal IP literal: {hostname}")
        return
    except ValueError:
        pass

    # Resolve hostname via DNS
    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"DNS resolution failed for {hostname}: {exc}") from exc

    if not infos:
        raise SSRFBlockedError(f"No DNS records returned for {hostname}")

    for _, _, _, _, sockaddr in infos:
        ip_str = sockaddr[0]
        # Strip IPv6 scope zone id if present
        if "%" in ip_str:
            ip_str = ip_str.split("%", 1)[0]
        if _is_disallowed_ip(ip_str):
            raise SSRFBlockedError(f"Blocked private/internal IP {ip_str} for host {hostname}")


def detect_source_lang(title: str, text: str) -> str:
    """Detect whether the article is Korean ('ko') or foreign ('en') via Hangul ratio >= 0.15."""
    combined = f"{title or ''}\n{text or ''}"
    non_space = re.sub(r"\s+", "", combined)
    if not non_space:
        return "en"
    hangul_count = len(HANGUL_RE.findall(non_space))
    ratio = hangul_count / len(non_space)
    return "ko" if ratio >= 0.15 else "en"


def _looks_like_interstitial(html: str, extracted_text: str) -> bool:
    if len(extracted_text) >= 600:
        return False
    sample = f"{extracted_text}\n{html[:8000]}"
    return any(pat.search(sample) for pat in INTERSTITIAL_PATTERNS)


def extract_content_from_html(html: str, url: str) -> tuple[str, str | None, str | None]:
    """Extract clean main text, canonical URL, and title from HTML via Trafilatura + Readability."""
    canonical_url: str | None = None
    extracted_title: str | None = None

    soup = BeautifulSoup(html, "lxml")
    canonical_tag = soup.find("link", rel=lambda r: r and "canonical" in (r if isinstance(r, list) else [r]))
    if canonical_tag and canonical_tag.get("href"):
        candidate = urljoin(url, str(canonical_tag["href"]).strip())
        if is_safe_http_url(candidate):
            canonical_url = normalize_url(candidate)

    # Primary: Trafilatura
    text = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_tables=False,
        favor_precision=True,
    ) or ""
    text = text.strip()

    # Fallback: readability-lxml + BeautifulSoup if Trafilatura output is sparse
    if len(text) < TRAFILATURA_FALLBACK_THRESHOLD:
        try:
            doc = Document(html)
            extracted_title = doc.short_title() or None
            summary_html = doc.summary(html_partial=True)
            fallback_soup = BeautifulSoup(summary_html, "lxml")
            paragraphs = [
                p.get_text(" ", strip=True)
                for p in fallback_soup.find_all(["p", "li", "h2", "h3"])
                if p.get_text(" ", strip=True)
            ]
            fallback_text = "\n\n".join(paragraphs).strip()
            if not fallback_text:
                fallback_text = fallback_soup.get_text("\n", strip=True)
            if len(fallback_text) > len(text):
                text = fallback_text
        except Exception as exc:
            logger.debug("Readability fallback error for %s: %s", url, exc)

    if not extracted_title and soup.title and soup.title.string:
        extracted_title = soup.title.string.strip()

    return text, canonical_url, extracted_title


class DomainRateLimiter:
    """Ensures at least min_interval seconds between requests to the same hostname."""

    def __init__(self, min_interval: float = 2.0) -> None:
        self._min_interval = min_interval
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_hit: dict[str, float] = {}

    async def wait(self, url: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        if not host:
            return
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            elapsed = now - self._last_hit.get(host, 0.0)
            if elapsed < self._min_interval:
                await asyncio.sleep(self._min_interval - elapsed)
            self._last_hit[host] = time.monotonic()


class ArticleExtractor:
    """Fetches and extracts article body text with SSRF checks and per-domain rate limiting."""

    def __init__(
        self,
        *,
        rate_limiter: DomainRateLimiter | None = None,
        connect_timeout: float = 10.0,
        read_timeout: float = 20.0,
        min_chars: int = MIN_EXTRACTED_CHARS,
    ) -> None:
        self._rate_limiter = rate_limiter or DomainRateLimiter(min_interval=2.0)
        self._timeout = httpx.Timeout(connect=connect_timeout, read=read_timeout, write=10.0, pool=10.0)
        self._min_chars = min_chars

    async def fetch_and_extract(
        self, url: str, *, fallback_title: str = ""
    ) -> ExtractedArticle:
        html, status_code, final_url = await self._fetch_html_ssrf_safe(url)

        if status_code in PAYWALL_HTTP_STATUSES:
            raise PaywallOrBotGateError(
                f"Access blocked (HTTP {status_code}) for {final_url}",
                http_status=status_code,
            )
        if status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {status_code} fetching {final_url}",
                request=httpx.Request("GET", final_url),
                response=httpx.Response(status_code),
            )

        text, canonical_url, extracted_title = await asyncio.to_thread(
            extract_content_from_html, html, final_url
        )

        if _looks_like_interstitial(html, text):
            raise PaywallOrBotGateError(
                f"Anti-bot or paywall interstitial detected at {final_url}",
                http_status=status_code,
            )

        if len(text) < self._min_chars:
            raise PaywallOrBotGateError(
                f"Extracted text too short ({len(text)} chars < {self._min_chars}) at {final_url}",
                http_status=status_code,
            )

        lang = detect_source_lang(extracted_title or fallback_title, text)
        return ExtractedArticle(
            text=text,
            source_lang=lang,
            http_status=status_code,
            canonical_url=canonical_url or normalize_url(final_url),
            title=extracted_title,
        )

    async def _fetch_html_ssrf_safe(self, url: str) -> tuple[str, int, str]:
        current_url = url
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        async with httpx.AsyncClient(
            http2=True,
            timeout=self._timeout,
            follow_redirects=False,
            headers=headers,
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                await asyncio.to_thread(validate_url_ssrf, current_url)
                await self._rate_limiter.wait(current_url)
                resp = await client.get(current_url)
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location:
                        return resp.text, resp.status_code, current_url
                    current_url = urljoin(current_url, location.strip())
                    continue
                return resp.text, resp.status_code, str(resp.url)

        raise RuntimeError(f"Too many redirects (> {MAX_REDIRECTS}) for {url}")

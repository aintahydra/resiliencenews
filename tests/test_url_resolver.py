"""Tests for URL normalization, tracking param stripping, and Google News resolver."""

from __future__ import annotations

import pytest

from app.ingestion.url_resolver import (
    GoogleNewsURLResolver,
    is_google_news_url,
    is_safe_http_url,
    normalize_url,
    url_hash,
)


def test_normalize_url_strips_tracking_and_fragments():
    u1 = "HTTPS://Example.COM:443/news/article-1/?utm_source=rss&utm_medium=feed&id=42&fbclid=abc#section"
    u2 = "https://example.com/news/article-1?id=42&gclid=xyz"
    assert normalize_url(u1) == "https://example.com/news/article-1?id=42"
    assert normalize_url(u2) == "https://example.com/news/article-1?id=42"
    assert url_hash(u1) == url_hash(u2)


def test_is_safe_http_url():
    assert is_safe_http_url("https://example.com/article") is True
    assert is_safe_http_url("http://example.com/a") is True
    assert is_safe_http_url("javascript:alert(1)") is False
    assert is_safe_http_url("data:text/html,hi") is False
    assert is_safe_http_url("") is False
    assert is_safe_http_url(None) is False


def test_is_google_news_url():
    assert is_google_news_url("https://news.google.com/rss/articles/CBMiTestToken?oc=5") is True
    assert is_google_news_url("https://news.google.com/articles/CBMiTestToken") is True
    assert is_google_news_url("https://www.bleepingcomputer.com/news/security/") is False


@pytest.mark.asyncio
async def test_google_news_resolver_direct_and_mocked_tier1(monkeypatch):
    resolver = GoogleNewsURLResolver(min_interval_seconds=0.0, max_jitter_seconds=0.0)

    # Direct URL bypasses decoder
    direct = await resolver.resolve("https://example.com/post?utm_campaign=x&a=1")
    assert direct == "https://example.com/post?a=1"

    # Mocked Tier 1 Google News decode using googlenewsdecoder 0.2.x gnews_decoder_async
    import googlenewsdecoder

    async def fake_gnews_decoder_async(url: str, timeout: float = 15.0):
        return {
            "success": True,
            "decoded_url": "https://publisher.example.org/cyber-resilience/?utm_source=google&ref=news",
        }

    monkeypatch.setattr(googlenewsdecoder, "gnews_decoder_async", fake_gnews_decoder_async)
    resolved = await resolver.resolve("https://news.google.com/rss/articles/CBMiMock123?oc=5")
    assert resolved == "https://publisher.example.org/cyber-resilience"

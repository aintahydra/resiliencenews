"""Tests for SSRF protection, source language detection, HTML extraction, and pipeline filtering."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.ingestion.base import DiscoveredItem
from app.ingestion.extractor import (
    SSRFBlockedError,
    detect_source_lang,
    extract_content_from_html,
    validate_url_ssrf,
)
from app.ingestion.pipeline import filter_and_cap_items


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1:8080/admin",
        "http://localhost/secret",
        "http://10.0.0.1/internal",
        "http://192.168.1.5/router",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/local",
        "file:///etc/passwd",
        "ftp://example.com/file",
    ],
)
def test_ssrf_blocks_private_and_non_http_urls(blocked_url: str):
    with pytest.raises(SSRFBlockedError):
        validate_url_ssrf(blocked_url)


def test_detect_source_lang():
    assert (
        detect_source_lang(
            "EU 사이버 복원력법(CRA) 가이드라인 발표",
            "유럽연합 집행위원회가 제조사를 위한 사이버 복원력법 이행 지침을 공개했다.",
        )
        == "ko"
    )
    assert (
        detect_source_lang(
            "EU publishes Cyber Resilience Act guidance",
            "The European Commission and ENISA released new operational guidelines for IoT vendors.",
        )
        == "en"
    )


def test_extract_content_from_html():
    html = """
    <!doctype html>
    <html>
      <head>
        <title>Cyber Resilience Guidance Released</title>
        <link rel="canonical" href="https://example.org/news/cra-guidance?utm_source=test" />
      </head>
      <body>
        <article>
          <h1>Cyber Resilience Guidance Released</h1>
          <p>The European Commission and ENISA published comprehensive implementation guidance for the Cyber Resilience Act (CRA) targeting hardware and software manufacturers across Europe.</p>
          <p>Under the new rules, vendors must maintain software bills of materials (SBOMs), deliver timely security patches throughout the product lifecycle, and report actively exploited vulnerabilities within 24 hours.</p>
          <p>Industry experts emphasize that enterprises should audit third-party supply chain recovery capabilities well ahead of the 2027 enforcement deadline.</p>
        </article>
      </body>
    </html>
    """
    text, canonical, title = extract_content_from_html(html, "https://example.org/raw")
    assert "Cyber Resilience Act" in text
    assert "SBOM" in text
    assert canonical == "https://example.org/news/cra-guidance"
    assert title is not None


def test_filter_and_cap_items_enforces_max_age_newest_first_and_cap():
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    items = [
        DiscoveredItem(
            source_guid="old",
            url="https://ex.com/old",
            title="Old Article",
            published_at=(now - timedelta(days=75)).isoformat(),
            published_date="2026-10-05",
        ),
        DiscoveredItem(
            source_guid="mid",
            url="https://ex.com/mid",
            title="Mid Article",
            published_at=(now - timedelta(days=5)).isoformat(),
            published_date="2026-12-14",
        ),
        DiscoveredItem(
            source_guid="newest",
            url="https://ex.com/newest",
            title="Newest Article",
            published_at=(now - timedelta(hours=2)).isoformat(),
            published_date="2026-12-19",
        ),
        DiscoveredItem(
            source_guid="known",
            url="https://ex.com/known",
            title="Already Seen",
            published_at=(now - timedelta(hours=1)).isoformat(),
            published_date="2026-12-19",
        ),
        DiscoveredItem(
            source_guid="third",
            url="https://ex.com/third",
            title="Third Article",
            published_at=(now - timedelta(days=10)).isoformat(),
            published_date="2026-12-09",
        ),
    ]

    selected = filter_and_cap_items(
        items,
        max_age_days=60,
        max_articles_per_run=2,
        known_guid_check=lambda g: g == "known",
        now_utc=now,
    )
    assert [i.source_guid for i in selected] == ["newest", "mid"]

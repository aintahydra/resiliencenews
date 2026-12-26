"""End-to-end tests for IngestionPipeline (llm.enabled toggle, paywall skip, relevance filter)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.config import AppConfig, CollectorConfig, LLMConfig, SourceConfig
from app.constants import to_kst_date
from app.db.database import Database
from app.db.repository import Repository
from app.ingestion.base import CollectResult, DiscoveredItem
from app.ingestion.extractor import ExtractedArticle, PaywallOrBotGateError
from app.ingestion.pipeline import IngestionPipeline
from app.llm.base import ArticleSummary


class FakeCollector:
    def __init__(self, items: list[DiscoveredItem]):
        self._items = items

    async def collect(self, *, etag=None, last_modified=None) -> CollectResult:
        return CollectResult(items=self._items, etag="etag-1")


class FakeResolver:
    async def resolve(self, url: str) -> str:
        return url.replace("https://news.google.com/rss/articles/", "https://publisher.example.com/")


class FakeExtractor:
    async def fetch_and_extract(self, url: str, *, fallback_title: str = "") -> ExtractedArticle:
        if "paywalled" in url:
            raise PaywallOrBotGateError("HTTP 403 paywall", http_status=403)
        return ExtractedArticle(
            text="Detailed cyber resilience article text about operational recovery and EU CRA compliance. " * 10,
            source_lang="en",
            http_status=200,
            canonical_url=url,
            title=fallback_title,
        )


class FakeLLMProvider:
    provider_name = "local"
    concurrency = 1

    async def generate_json(self, system_prompt, user_prompt, schema, *, source_lang):
        if "Climate Fluff" in user_prompt:
            return (
                ArticleSummary(
                    is_relevant=False,
                    relevance_reason="사이버 회복력과 무관한 일반 기후 기사.",
                ),
                "gemma4:31b",
            )
        return (
            ArticleSummary(
                is_relevant=True,
                relevance_reason="사이버 복원력 규제 가이드라인 기사.",
                category="법규 및 전략",
                headline="EU 사이버 복원력법 이행 가이드라인 발표",
                summary="유럽연합이 사이버 복원력법(CRA) 제조사 가이드라인을 공개했다.",
                takeaway="2027년 시행 전 SBOM 체계를 구축해야 한다.",
                organization="ENISA",
                sector="제조·IT",
                region="EU",
                frameworks=["EU CRA"],
                hashtags=["EU_CRA", "ENISA", "SBOM"],
            ),
            "gemma4:31b",
        )


@pytest.mark.asyncio
async def test_pipeline_end_to_end_and_llm_pause_resume(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "pipeline.db"
    db = Database(db_path)
    db.init()
    repo = Repository(db)

    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    today = to_kst_date(now_iso)
    items = [
        DiscoveredItem(
            source_guid="p-relevant",
            url="https://news.google.com/rss/articles/cra-guide",
            google_news_url="https://news.google.com/rss/articles/cra-guide",
            title="EU CRA Implementation Guide",
            publisher_name="ENISA",
            published_at=now_iso,
            published_date=today,
        ),
        DiscoveredItem(
            source_guid="p-irrelevant",
            url="https://news.google.com/rss/articles/climate-fluff",
            google_news_url="https://news.google.com/rss/articles/climate-fluff",
            title="Climate Fluff Unrelated Story",
            publisher_name="Daily",
            published_at=now_iso,
            published_date=today,
        ),
        DiscoveredItem(
            source_guid="p-paywall",
            url="https://news.google.com/rss/articles/paywalled-story",
            google_news_url="https://news.google.com/rss/articles/paywalled-story",
            title="WSJ Paywalled Piece",
            publisher_name="WSJ",
            published_at=now_iso,
            published_date=today,
        ),
    ]

    monkeypatch.setattr("app.ingestion.pipeline.build_collector", lambda _src: FakeCollector(items))

    pipeline = IngestionPipeline(
        repo,
        resolver=FakeResolver(),
        extractor=FakeExtractor(),
        llm_provider_override=FakeLLMProvider(),
    )

    # Cycle 1: [llm].enabled = False -> discovers & extracts, pauses summarization
    cfg_paused = AppConfig(
        llm=LLMConfig(enabled=False, provider="local"),
        collector=CollectorConfig(database=str(db_path)),
        sources=[
            SourceConfig(
                name="Google News",
                url="https://news.google.com/rss/search?q=cyber+resilience",
                enabled=True,
            )
        ],
    )
    res1 = await pipeline.run_cycle(cfg_paused)
    assert res1.discovered == 3
    assert res1.extracted == 2
    assert res1.paywalled == 1
    assert res1.summarized == 0
    assert repo.list_articles()["total"] == 0

    # Cycle 2: [llm].enabled = True -> picks up paused extracted articles without re-fetching
    cfg_enabled = cfg_paused.model_copy(
        update={"llm": LLMConfig(enabled=True, provider="local")}
    )
    res2 = await pipeline.run_cycle(cfg_enabled)
    assert res2.discovered == 0  # Already seen by guid
    assert res2.summarized == 1
    assert res2.filtered_out == 1

    listed = repo.list_articles()
    assert listed["total"] == 1
    assert listed["items"][0]["headline"] == "EU 사이버 복원력법 이행 가이드라인 발표"
    assert listed["items"][0]["llm_model"] == "gemma4:31b"


@pytest.mark.asyncio
async def test_pipeline_retries_previously_failed_url_resolution(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "retry.db"
    db = Database(db_path)
    db.init()
    repo = Repository(db)

    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    today = to_kst_date(now_iso)
    items = [
        DiscoveredItem(
            source_guid="retry-1",
            url="https://news.google.com/rss/articles/cra-retry",
            google_news_url="https://news.google.com/rss/articles/cra-retry",
            title="EU CRA Retry Article",
            publisher_name="ENISA",
            published_at=now_iso,
            published_date=today,
        )
    ]
    monkeypatch.setattr("app.ingestion.pipeline.build_collector", lambda _src: FakeCollector(items))

    class FlakyResolver:
        def __init__(self):
            self.should_fail = True

        async def resolve(self, url: str) -> str:
            if self.should_fail:
                raise RuntimeError("Transient decode failure")
            return "https://publisher.example.com/cra-retry"

    resolver = FlakyResolver()
    pipeline = IngestionPipeline(
        repo,
        resolver=resolver,
        extractor=FakeExtractor(),
        llm_provider_override=FakeLLMProvider(),
    )
    cfg = AppConfig(
        llm=LLMConfig(enabled=True, provider="local"),
        collector=CollectorConfig(database=str(db_path)),
        sources=[
            SourceConfig(
                name="Google News",
                url="https://news.google.com/rss/search?q=cyber+resilience",
                enabled=True,
            )
        ],
    )

    # Cycle 1 fails URL resolution
    res1 = await pipeline.run_cycle(cfg)
    assert res1.failed == 1
    assert res1.summarized == 0

    # Cycle 2 succeeds by retrying the previously failed article
    resolver.should_fail = False
    res2 = await pipeline.run_cycle(cfg)
    assert res2.discovered == 0
    assert res2.extracted == 1
    assert res2.summarized == 1
    assert repo.list_articles()["total"] == 1

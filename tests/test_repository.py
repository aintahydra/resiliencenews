"""Tests for SQLite repository: WAL init, FTS5 trigram Korean search, Tag Cloud exclusion, trends."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from app.config import SourceConfig
from app.constants import KST
from app.db.database import Database
from app.db.repository import Repository
from app.ingestion.base import normalized_title_hash
from app.ingestion.url_resolver import url_hash


def _make_repo(tmp_path: Path) -> Repository:
    db = Database(tmp_path / "test_news.db")
    db.init()
    return Repository(db)


def _seed_article(
    repo: Repository,
    source_id: int,
    *,
    guid: str,
    url: str,
    orig_title: str,
    headline: str,
    summary: str,
    category: str,
    tags: list[str],
    days_ago: int = 0,
    organization: str | None = None,
) -> int:
    dt_kst = datetime.now(KST) - timedelta(days=days_ago)
    pub_iso = dt_kst.isoformat()
    pub_date = dt_kst.strftime("%Y-%m-%d")
    aid = repo.insert_discovered(
        source_id=source_id,
        source_guid=guid,
        google_news_url=None,
        publisher_name="TestMedia",
        original_title=orig_title,
        normalized_title_hash=normalized_title_hash(orig_title),
        published_at=pub_iso,
        published_date=pub_date,
    )
    assert aid is not None
    assert repo.mark_resolved(aid, canonical_url=url, canonical_url_hash=url_hash(url))
    repo.mark_extracted(aid, raw_text="Full extracted article body text " * 20, source_lang="en")
    repo.mark_summarized(
        aid,
        headline=headline,
        category=category,
        summary=summary,
        takeaway="핵심 시사점 테스트",
        organization=organization,
        sector="금융",
        region="EU",
        frameworks=["EU CRA"],
        hashtags=tags,
        llm_provider="local",
        llm_model="gemma4:31b",
        prompt_version="v1",
    )
    return aid


def test_source_sync_and_dedup(tmp_path: Path):
    repo = _make_repo(tmp_path)
    active = repo.sync_sources(
        [
            SourceConfig(
                name="Google News",
                url="https://news.google.com/rss/search?q=cyber+resilience",
                enabled=True,
            )
        ]
    )
    assert len(active) == 1
    sid = active[0]["id"]

    a1 = _seed_article(
        repo,
        sid,
        guid="g1",
        url="https://ex.com/a1",
        orig_title="EU Cyber Resilience Act Update",
        headline="EU 사이버복원력법 업데이트",
        summary="유럽연합이 사이버 복원력법 세부 규정을 발표했다.",
        category="policy_strategy",
        tags=["EU_CRA", "해킹", "금융권해킹"],
    )
    assert repo.exists_by_guid("g1") is True
    assert repo.exists_by_canonical_hash(url_hash("https://ex.com/a1")) is True
    assert (
        repo.exists_similar_title_recent(
            normalized_title_hash("EU Cyber Resilience Act Update!"),
            datetime.now(KST).isoformat(),
        )
        is True
    )
    assert a1 > 0


def test_fts5_trigram_korean_substring_and_short_like_search(tmp_path: Path):
    repo = _make_repo(tmp_path)
    sid = repo.sync_sources([SourceConfig(name="S1", url="https://ex.com/rss", enabled=True)])[0]["id"]

    _seed_article(
        repo,
        sid,
        guid="g1",
        url="https://ex.com/1",
        orig_title="Financial sector hack recovery",
        headline="금융권 랜섬웨어 복구 훈련 실시",
        summary="주요 은행들이 사이버복원력법 기준에 맞춘 공동 복구 훈련을 실시했다.",
        category="incident_recovery",
        tags=["금융권해킹", "해킹", "랜섬웨어복구"],
        organization="금융보안원",
    )
    _seed_article(
        repo,
        sid,
        guid="g2",
        url="https://ex.com/2",
        orig_title="IKEA Supply Chain Resilience",
        headline="IKEA, 공급망 파트너와 회복력 강화",
        summary="Ingka Group이 제3자 리스크 관리를 강화한다.",
        category="policy_strategy",
        tags=["IKEA", "공급망보안"],
        organization="IKEA",
    )

    # 3+ char Korean compound substring search via FTS5 trigram
    res_tri = repo.list_articles(q="복원력")
    assert res_tri["total"] == 1
    assert res_tri["items"][0]["headline"] == "금융권 랜섬웨어 복구 훈련 실시"

    # 2-char Korean substring search via LIKE fallback (finds #금융권해킹 and #해킹)
    res_short = repo.list_articles(q="해킹")
    assert res_short["total"] == 1
    assert res_short["items"][0]["organization"] == "금융보안원"

    # Tag exact filter (case-insensitive)
    res_tag = repo.list_articles(tag="ikea")
    assert res_tag["total"] == 1
    assert res_tag["items"][0]["organization"] == "IKEA"


def test_tag_cloud_whole_tag_case_insensitive_exclusion(tmp_path: Path):
    repo = _make_repo(tmp_path)
    sid = repo.sync_sources([SourceConfig(name="S1", url="https://ex.com/rss", enabled=True)])[0]["id"]

    _seed_article(
        repo,
        sid,
        guid="g1",
        url="https://ex.com/1",
        orig_title="Title 1",
        headline="기사 1",
        summary="요약 1",
        category="incident_recovery",
        tags=["해킹", "금융권해킹", "Cyber", "DORA"],
        days_ago=0,
    )

    # Exclude "해킹" and "cyber": must remove #해킹 and #Cyber, but KEEP #금융권해킹 and #DORA
    cloud = repo.get_tag_cloud(
        period="week",
        exclude_lower=frozenset({"해킹", "cyber"}),
    )
    names = {t["name"] for t in cloud}
    assert "해킹" not in names
    assert "Cyber" not in names
    assert "금융권해킹" in names
    assert "DORA" in names

    # Excluded tags still stay visible on article cards and searchable!
    listed = repo.list_articles(tag="해킹")
    assert listed["total"] == 1
    assert "해킹" in listed["items"][0]["tags"]


def test_trends_and_incremental_updates(tmp_path: Path):
    repo = _make_repo(tmp_path)
    sid = repo.sync_sources([SourceConfig(name="S1", url="https://ex.com/rss", enabled=True)])[0]["id"]

    a1 = _seed_article(
        repo,
        sid,
        guid="g1",
        url="https://ex.com/1",
        orig_title="First",
        headline="첫 번째 기사",
        summary="요약 1",
        category="tech_tools",
        tags=["SBOM"],
        days_ago=1,
    )
    a2 = _seed_article(
        repo,
        sid,
        guid="g2",
        url="https://ex.com/2",
        orig_title="Second",
        headline="두 번째 기사",
        summary="요약 2",
        category="tech_tools",
        tags=["SBOM"],
        days_ago=0,
    )

    upd = repo.get_updates_after(after_id=a1)
    assert len(upd["items"]) == 1
    assert upd["items"][0]["id"] == a2
    assert upd["latest_id"] == a2

    day_trends = repo.get_trends(unit="day")
    assert len(day_trends) == 30
    assert sum(p["count"] for p in day_trends) == 2

    month_trends = repo.get_trends(unit="month")
    assert len(month_trends) == 12
    assert sum(p["count"] for p in month_trends) == 2

    year_trends = repo.get_trends(unit="year")
    assert sum(p["count"] for p in year_trends) == 2

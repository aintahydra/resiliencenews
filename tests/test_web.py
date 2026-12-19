"""Tests for FastAPI Korean SSR views, live reload-free /api/updates, /api/tags hot-reload, RSS & health."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import ConfigManager, SourceConfig
from app.constants import KST
from app.db.database import Database
from app.db.repository import Repository
from app.ingestion.base import normalized_title_hash
from app.ingestion.url_resolver import url_hash
from app.web.main import create_app


def _setup_app(tmp_path: Path):
    cfg_file = tmp_path / "config.toml"
    db_file = tmp_path / "news.db"
    cfg_file.write_text(
        f"""
[server]
host = "127.0.0.1"
port = 8081
site_title = "사이버회복력 정보"
refresh_seconds = 3

[llm]
enabled = true
provider = "local"

[collector]
database = "{db_file.as_posix()}"

[tagcloud]
exclude = ["해킹"]
""",
        encoding="utf-8",
    )
    mgr = ConfigManager(cfg_file)
    db = Database(db_file)
    db.init()
    repo = Repository(db)
    sid = repo.sync_sources([SourceConfig(name="Google News", url="https://news.google.com/rss/search?q=test", enabled=True)])[0]["id"]

    now_kst = datetime.now(KST)
    aid = repo.insert_discovered(
        source_id=sid,
        source_guid="web-g1",
        google_news_url=None,
        publisher_name="Ingka Group",
        original_title="IKEA boosts cyber resilience with partners",
        normalized_title_hash=normalized_title_hash("IKEA boosts cyber resilience with partners"),
        published_at=now_kst.isoformat(),
        published_date=now_kst.strftime("%Y-%m-%d"),
    )
    assert aid is not None
    repo.mark_resolved(
        aid,
        canonical_url="https://ingka.example.com/cyber-resilience",
        canonical_url_hash=url_hash("https://ingka.example.com/cyber-resilience"),
    )
    repo.mark_extracted(aid, raw_text="Body text " * 50, source_lang="en")
    repo.mark_summarized(
        aid,
        headline="IKEA, 파트너사와 공급망 사이버 회복력 강화 협력",
        category="policy_strategy",
        summary="IKEA의 모기업 Ingka Group이 공급망 파트너들과 협력해 제3자 사이버 회복력 기준을 강화했다.",
        takeaway="핵심 공급사 대상 공동 복구 훈련 정례화가 필요하다.",
        organization="IKEA",
        sector="유통·공급망",
        region="글로벌",
        frameworks=["ISO 22301"],
        hashtags=["IKEA", "해킹", "금융권해킹"],
        llm_provider="local",
        llm_model="gemma4:31b",
        prompt_version="v1",
    )

    app = create_app(config_manager=mgr, db=db)
    return TestClient(app), cfg_file, repo, sid, aid


def test_index_detail_health_rss_and_apis(tmp_path: Path):
    client, cfg_file, repo, sid, aid = _setup_app(tmp_path)

    # Index SSR page: clamped refresh_seconds=5 (from 3), Korean title, 4 tabs only, article card
    r = client.get("/")
    assert r.status_code == 200
    assert "사이버회복력 정보" in r.text
    assert 'data-refresh="5"' in r.text
    assert "법규 및 전략" in r.text
    assert "기술 및 도구" in r.text
    assert "사고 및 복구" in r.text
    assert "기업 및 공급망" not in r.text
    assert "연구 및 동향" not in r.text
    assert "data-cat=\"other\"" not in r.text
    assert "IKEA, 파트너사와 공급망 사이버 회복력 강화 협력" in r.text
    assert "#해킹" in r.text  # Excluded tags remain visible on cards!
    assert "https://ingka.example.com/cyber-resilience" in r.text

    # Detail page
    rd = client.get(f"/articles/{aid}")
    assert rd.status_code == 200
    assert "Ingka Group" in rd.text
    assert "ISO 22301" in rd.text
    assert "gemma4:31b" in rd.text

    # 404 on unknown article
    assert client.get("/articles/99999").status_code == 404

    # /api/tags respects [tagcloud].exclude (removes 해킹, keeps 금융권해킹 & IKEA)
    rt = client.get("/api/tags?period=week")
    assert rt.status_code == 200
    tag_names = {t["name"] for t in rt.json()["tags"]}
    assert "해킹" not in tag_names
    assert "금융권해킹" in tag_names
    assert "IKEA" in tag_names

    # Hot reload [tagcloud].exclude and [server].site_title without restart!
    cfg_file.write_text(
        cfg_file.read_text(encoding="utf-8")
        .replace('exclude = ["해킹"]', 'exclude = ["해킹", "ikea"]')
        .replace('site_title = "사이버회복력 정보"', 'site_title = "사이버회복력 뉴스"'),
        encoding="utf-8",
    )
    st = cfg_file.stat()
    os.utime(cfg_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))

    rt2 = client.get("/api/tags?period=week")
    tag_names2 = {t["name"] for t in rt2.json()["tags"]}
    assert "IKEA" not in tag_names2
    assert "금융권해킹" in tag_names2

    r2 = client.get("/")
    assert "사이버회복력 뉴스" in r2.text

    # /api/trends
    rtr = client.get("/api/trends?unit=day")
    assert rtr.status_code == 200
    assert rtr.json()["total"] == 1

    # /api/updates when a new article arrives
    now_kst = datetime.now(KST)
    aid2 = repo.insert_discovered(
        source_id=sid,
        source_guid="web-g2",
        google_news_url=None,
        publisher_name="CISA",
        original_title="New CISA resilience advisory",
        normalized_title_hash=normalized_title_hash("New CISA resilience advisory"),
        published_at=now_kst.isoformat(),
        published_date=now_kst.strftime("%Y-%m-%d"),
    )
    assert aid2 is not None
    repo.mark_resolved(aid2, canonical_url="https://cisa.gov/adv", canonical_url_hash=url_hash("https://cisa.gov/adv"))
    repo.mark_extracted(aid2, raw_text="CISA text " * 40, source_lang="en")
    repo.mark_summarized(
        aid2,
        headline="CISA, 신규 사이버 회복력 권고 발표",
        category="policy_strategy",
        summary="미국 CISA가 핵심 인프라 복원력 권고를 발표했다.",
        takeaway=None,
        organization="CISA",
        sector="공공",
        region="미국",
        frameworks=["NIST CSF"],
        hashtags=["CISA"],
        llm_provider="claude",
        llm_model="claude-sonnet-5-5",
        prompt_version="v1",
    )

    ru = client.get(f"/api/updates?after_id={aid}")
    assert ru.status_code == 200
    upd_data = ru.json()
    assert upd_data["count"] == 1
    assert upd_data["latest_id"] == aid2
    assert "CISA, 신규 사이버 회복력 권고 발표" in upd_data["cards"][0]["html"]
    assert upd_data["category_counts"]["all"] == 2

    # /rss.xml
    rrss = client.get("/rss.xml")
    assert rrss.status_code == 200
    assert "application/rss+xml" in rrss.headers["content-type"]
    assert "CISA, 신규 사이버 회복력 권고 발표" in rrss.text

    # /health
    rh = client.get("/health")
    assert rh.status_code == 200
    hdata = rh.json()
    assert hdata["status"] == "ok"
    assert hdata["total_summarized"] == 2
    assert hdata["llm"]["provider"] == "local"

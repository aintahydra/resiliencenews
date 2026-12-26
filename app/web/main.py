"""FastAPI application: Korean SSR daily feed, detail page, JSON APIs, RSS, and health check."""

from __future__ import annotations

import logging
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from xml.sax.saxutils import escape as xml_escape

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import AppConfig, ConfigManager, get_config
from app.constants import CATEGORIES, CATEGORY_KEYS, CATEGORY_LABELS, format_korean_date
from app.db.database import Database
from app.db.repository import Repository
from app.ingestion.url_resolver import is_safe_http_url

logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


def _group_by_date(articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: OrderedDict[str, dict[str, Any]] = OrderedDict()
    for art in articles:
        d = art["published_date"]
        if d not in groups:
            groups[d] = {
                "date": d,
                "label": art.get("day_label") or format_korean_date(d),
                "articles": [],
            }
        groups[d]["articles"].append(art)
    return list(groups.values())


def _safe_url_filter(url: str | None) -> str:
    """Only allow http:// or https:// URLs in rendered href attributes."""
    if is_safe_http_url(url):
        return str(url).strip()
    return ""


def _build_query_url(
    *,
    category: str | None = None,
    q: str | None = None,
    tag: str | None = None,
    page: int | None = None,
) -> str:
    params: list[tuple[str, str]] = []
    if category and category != "all":
        params.append(("category", category))
    if q and q.strip():
        params.append(("q", q.strip()))
    if tag and tag.strip():
        params.append(("tag", tag.strip()))
    if page and page > 1:
        params.append(("page", str(page)))
    return "/?" + urlencode(params) if params else "/"


def create_app(
    *,
    config_manager: ConfigManager | None = None,
    db: Database | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""

    def load_cfg() -> AppConfig:
        return config_manager.get() if config_manager is not None else get_config()

    initial_cfg = load_cfg()
    database = db or Database(initial_cfg.collector.database)
    database.init()
    repo = Repository(database)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        database.init()
        yield

    app = FastAPI(
        title=initial_cfg.server.site_title,
        lifespan=lifespan,
    )
    app.state.repo = repo
    app.state.db = database
    app.state.load_cfg = load_cfg

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["safe_url"] = _safe_url_filter
    templates.env.globals["build_url"] = _build_query_url
    templates.env.globals["categories"] = CATEGORIES
    templates.env.globals["category_labels"] = CATEGORY_LABELS

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index(
        request: Request,
        category: str = Query(default="all"),
        q: str = Query(default=""),
        tag: str = Query(default=""),
        page: int = Query(default=1, ge=1),
    ):
        cfg = load_cfg()
        active_category = category if category in CATEGORY_KEYS else "all"
        clean_q = q.strip()
        clean_tag = tag.strip().lstrip("#")

        result = repo.list_articles(
            category=active_category,
            q=clean_q or None,
            tag=clean_tag or None,
            page=page,
            per_page=30,
        )
        cat_counts = repo.get_category_counts(q=clean_q or None, tag=clean_tag or None)
        day_groups = _group_by_date(result["items"])

        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "site_title": cfg.server.site_title,
                "refresh_seconds": cfg.server.refresh_seconds,
                "active_category": active_category,
                "q": clean_q,
                "tag": clean_tag,
                "page": result["page"],
                "total_pages": result["total_pages"],
                "total_articles": result["total"],
                "latest_id": result["latest_id"],
                "category_counts": cat_counts,
                "day_groups": day_groups,
            },
        )

    @app.get("/articles/{article_id}", response_class=HTMLResponse)
    async def article_detail(request: Request, article_id: int):
        cfg = load_cfg()
        article = repo.get_article_by_id(article_id)
        if not article:
            raise HTTPException(status_code=404, detail="기사를 찾을 수 없습니다.")

        return templates.TemplateResponse(
            request=request,
            name="detail.html",
            context={
                "site_title": cfg.server.site_title,
                "refresh_seconds": 0,
                "active_category": article["category"],
                "q": "",
                "tag": "",
                "article": article,
            },
        )

    @app.get("/api/updates")
    async def api_updates(
        request: Request,
        after_id: int = Query(default=0, ge=0),
        category: str = Query(default="all"),
        q: str = Query(default=""),
        tag: str = Query(default=""),
    ):
        active_category = category if category in CATEGORY_KEYS else "all"
        clean_q = q.strip()
        clean_tag = tag.strip().lstrip("#")

        upd = repo.get_updates_after(
            after_id=after_id,
            category=active_category,
            q=clean_q or None,
            tag=clean_tag or None,
        )
        cat_counts = repo.get_category_counts(q=clean_q or None, tag=clean_tag or None)

        card_tmpl = templates.get_template("_card.html")
        cards = []
        for art in upd["items"]:
            html = card_tmpl.render(
                article=art,
                request=request,
                is_new=True,
                build_url=_build_query_url,
            )
            cards.append(
                {
                    "id": art["id"],
                    "published_date": art["published_date"],
                    "day_label": art["day_label"],
                    "html": html,
                }
            )

        return JSONResponse(
            {
                "latest_id": upd["latest_id"],
                "count": len(cards),
                "cards": cards,
                "category_counts": cat_counts,
            }
        )

    @app.get("/api/tags")
    async def api_tags(
        period: str = Query(default="week"),
        category: str = Query(default="all"),
    ):
        cfg = load_cfg()
        valid_period = period if period in ("day", "week", "month", "year") else "week"
        active_category = category if category in CATEGORY_KEYS else "all"
        tags = repo.get_tag_cloud(
            period=valid_period,
            category=active_category,
            exclude_lower=cfg.tagcloud.exclude_lower,
        )
        return JSONResponse(
            {
                "period": valid_period,
                "category": active_category,
                "tags": tags,
            }
        )

    @app.get("/api/trends")
    async def api_trends(
        unit: str = Query(default="day"),
        category: str = Query(default="all"),
    ):
        valid_unit = unit if unit in ("day", "month", "year") else "day"
        active_category = category if category in CATEGORY_KEYS else "all"
        series = repo.get_trends(unit=valid_unit, category=active_category)
        return JSONResponse(
            {
                "unit": valid_unit,
                "category": active_category,
                "series": series,
                "total": sum(pt["count"] for pt in series),
            }
        )

    @app.get("/rss.xml")
    async def rss_feed(request: Request):
        cfg = load_cfg()
        result = repo.list_articles(page=1, per_page=30)
        base_url = str(request.base_url).rstrip("/")
        now_rfc822 = format_datetime(datetime.now(timezone.utc))

        items_xml: list[str] = []
        for art in result["items"]:
            link = f"{base_url}/articles/{art['id']}"
            try:
                pub_dt = datetime.fromisoformat(art["published_at"].replace("Z", "+00:00"))
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                pub_rfc822 = format_datetime(pub_dt)
            except ValueError:
                pub_rfc822 = now_rfc822

            desc = art.get("summary") or ""
            if art.get("takeaway"):
                desc = f"{desc}\n\n핵심 시사점: {art['takeaway']}"

            items_xml.append(
                "<item>"
                f"<title>{xml_escape(art.get('headline') or art['original_title'])}</title>"
                f"<link>{xml_escape(link)}</link>"
                f"<guid isPermaLink=\"true\">{xml_escape(link)}</guid>"
                f"<pubDate>{xml_escape(pub_rfc822)}</pubDate>"
                f"<category>{xml_escape(art['category_label'])}</category>"
                f"<description>{xml_escape(desc)}</description>"
                "</item>"
            )

        xml_body = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<rss version="2.0">\n'
            "<channel>\n"
            f"<title>{xml_escape(cfg.server.site_title)}</title>\n"
            f"<link>{xml_escape(base_url)}/</link>\n"
            "<description>사이버 회복력(Cyber Resilience) 관련 한국어 AI 요약 뉴스 피드</description>\n"
            "<language>ko</language>\n"
            f"<lastBuildDate>{xml_escape(now_rfc822)}</lastBuildDate>\n"
            + "\n".join(items_xml)
            + "\n</channel>\n</rss>\n"
        )
        return Response(content=xml_body, media_type="application/rss+xml; charset=utf-8")

    @app.get("/health")
    async def health():
        cfg = load_cfg()
        stats = repo.get_health_stats()
        return JSONResponse(
            {
                "status": "ok",
                "site_title": cfg.server.site_title,
                "llm": {
                    "enabled": cfg.llm.enabled,
                    "provider": cfg.llm.provider,
                },
                "database": "connected",
                "total_summarized": stats["total_summarized"],
                "pending_extracted": stats["pending_extracted"],
                "last_crawl": stats["last_crawl"],
            }
        )

    return app


app = create_app()

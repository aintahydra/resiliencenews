"""End-to-end collection, extraction, deduplication, and LLM summarization pipeline."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import AppConfig, SourceConfig, get_config
from app.constants import CATEGORY_LABELS, DEFAULT_CATEGORY
from app.db.repository import Repository
from app.ingestion.base import DiscoveredItem, SourceCollector
from app.ingestion.direct_rss import DirectRSSCollector
from app.ingestion.extractor import ArticleExtractor, PaywallOrBotGateError, SSRFBlockedError
from app.ingestion.google_news_rss import GoogleNewsRSSCollector
from app.ingestion.playwright_scraper import PlaywrightScraperCollector
from app.ingestion.url_resolver import GoogleNewsURLResolver, normalize_url, url_hash
from app.llm.base import ArticleSummary, LLMProvider
from app.llm.factory import create_llm_provider
from app.llm.prompts import PROMPT_VERSION, SYSTEM_PROMPT, build_user_prompt

logger = logging.getLogger(__name__)


@dataclass
class CycleSummary:
    sources_processed: int = 0
    discovered: int = 0
    extracted: int = 0
    summarized: int = 0
    filtered_out: int = 0
    paywalled: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


def build_collector(source_cfg: SourceConfig) -> SourceCollector:
    ctype = source_cfg.resolved_type
    if ctype == "google_news_rss":
        return GoogleNewsRSSCollector(source_cfg.url)
    if ctype == "playwright":
        return PlaywrightScraperCollector(source_cfg.url, source_name=source_cfg.name)
    return DirectRSSCollector(
        source_cfg.url,
        source_name=source_cfg.name,
        keywords=source_cfg.keywords,
    )


def filter_and_cap_items(
    items: list[DiscoveredItem],
    *,
    max_age_days: int,
    max_articles_per_run: int,
    known_guid_check,
    now_utc: datetime | None = None,
) -> list[DiscoveredItem]:
    """Filter by max_age_days, sort newest-first, skip known GUIDs, and cap per source."""
    now = now_utc or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)

    recent: list[tuple[datetime, DiscoveredItem]] = []
    for item in items:
        try:
            pub_dt = datetime.fromisoformat(item.published_at.replace("Z", "+00:00"))
            if pub_dt.tzinfo is None:
                pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pub_dt = now
        if pub_dt < cutoff:
            continue
        recent.append((pub_dt, item))

    # Sort newest first
    recent.sort(key=lambda pair: pair[0], reverse=True)

    selected: list[DiscoveredItem] = []
    for _, item in recent:
        if len(selected) >= max_articles_per_run:
            break
        if known_guid_check(item.source_guid):
            continue
        selected.append(item)

    return selected


class IngestionPipeline:
    """Runs a full collect -> resolve -> extract -> summarize cycle using hot-reloaded config."""

    def __init__(
        self,
        repo: Repository,
        *,
        resolver: GoogleNewsURLResolver | None = None,
        extractor: ArticleExtractor | None = None,
        llm_provider_override: LLMProvider | None = None,
    ) -> None:
        self.repo = repo
        self.resolver = resolver or GoogleNewsURLResolver()
        self.extractor = extractor or ArticleExtractor()
        self._llm_provider_override = llm_provider_override

    async def run_cycle(self, config: AppConfig | None = None) -> CycleSummary:
        cfg = config or get_config()
        summary = CycleSummary()
        attempted_ids: set[int] = set()

        # Sync [[sources]] from config.toml into DB
        active_source_rows = self.repo.sync_sources(cfg.sources)
        cfg_by_name = {s.name: s for s in cfg.sources if s.enabled}

        for src_row in active_source_rows:
            src_cfg = cfg_by_name.get(src_row["name"])
            if not src_cfg:
                continue
            summary.sources_processed += 1
            await self._process_source(src_row, src_cfg, cfg, summary, attempted_ids)

        # Retry previously failed / incomplete resolve & extract items from earlier cycles (retry_count < 3)
        await self._retry_pending_fetch(cfg, summary, attempted_ids)

        # Summarization phase (also picks up items paused when llm.enabled was false)
        if cfg.llm.enabled:
            await self._summarize_pending(cfg, summary)
        else:
            logger.info("[llm].enabled is false; skipping LLM summarization this cycle.")

        logger.info(
            "Cycle complete: sources=%d discovered=%d extracted=%d summarized=%d filtered=%d paywalled=%d failed=%d",
            summary.sources_processed,
            summary.discovered,
            summary.extracted,
            summary.summarized,
            summary.filtered_out,
            summary.paywalled,
            summary.failed,
        )
        return summary

    async def _process_source(
        self,
        src_row: dict[str, Any],
        src_cfg: SourceConfig,
        cfg: AppConfig,
        summary: CycleSummary,
        attempted_ids: set[int],
    ) -> None:
        source_id = int(src_row["id"])
        run_id = self.repo.start_crawl_run(source_id)
        src_discovered = 0
        src_extracted = 0
        src_failed = 0
        src_error: str | None = None

        try:
            collector = build_collector(src_cfg)
            result = await collector.collect(
                etag=src_row.get("etag"),
                last_modified=src_row.get("last_modified"),
            )
            self.repo.update_source_fetch_state(
                source_id,
                etag=result.etag,
                last_modified=result.last_modified,
            )

            if result.not_modified:
                logger.info("Source '%s' returned 304 Not Modified.", src_cfg.name)
                self.repo.finish_crawl_run(run_id)
                return

            candidates = filter_and_cap_items(
                result.items,
                max_age_days=cfg.collector.max_age_days,
                max_articles_per_run=cfg.collector.max_articles_per_run,
                known_guid_check=self.repo.exists_by_guid,
            )
            logger.info(
                "Source '%s': %d feed items -> %d new candidates (max_age=%dd, cap=%d)",
                src_cfg.name,
                len(result.items),
                len(candidates),
                cfg.collector.max_age_days,
                cfg.collector.max_articles_per_run,
            )

            for item in candidates:
                # 72-hour near-identical title dedup before fetching/LLM
                if self.repo.exists_similar_title_recent(item.title_hash, item.published_at):
                    logger.debug("Skipping syndicated duplicate title: %s", item.title)
                    continue

                article_id = self.repo.insert_discovered(
                    source_id=source_id,
                    source_guid=item.source_guid,
                    google_news_url=item.google_news_url,
                    publisher_name=item.publisher_name,
                    original_title=item.title,
                    normalized_title_hash=item.title_hash,
                    published_at=item.published_at,
                    published_date=item.published_date,
                )
                if article_id is None:
                    continue
                attempted_ids.add(article_id)
                src_discovered += 1
                summary.discovered += 1

                outcome = await self._resolve_and_extract(
                    article_id=article_id,
                    target_url=item.url,
                    already_resolved=False,
                    title=item.title,
                    cfg=cfg,
                    summary=summary,
                )
                if outcome == "extracted":
                    src_extracted += 1
                elif outcome == "failed":
                    src_failed += 1

        except Exception as exc:
            src_error = str(exc)
            logger.exception("Source '%s' collection failed: %s", src_cfg.name, exc)
            summary.errors.append(f"{src_cfg.name}: {exc}")
        finally:
            self.repo.finish_crawl_run(
                run_id,
                discovered_count=src_discovered,
                extracted_count=src_extracted,
                failed_count=src_failed,
                error_summary=src_error,
            )

    async def _resolve_and_extract(
        self,
        *,
        article_id: int,
        target_url: str,
        already_resolved: bool,
        title: str,
        cfg: AppConfig,
        summary: CycleSummary,
    ) -> str:
        resolved_url = target_url
        if not already_resolved:
            try:
                resolved_url = await self.resolver.resolve(target_url)
            except Exception as exc:
                logger.warning("URL resolution failed for article %d: %s", article_id, exc)
                self.repo.mark_failed(article_id, error_message=f"URL resolve error: {exc}")
                summary.failed += 1
                return "failed"

            resolved_hash = url_hash(resolved_url)
            if not self.repo.mark_resolved(
                article_id,
                canonical_url=resolved_url,
                canonical_url_hash=resolved_hash,
            ):
                logger.debug("Duplicate canonical URL skipped for article %d", article_id)
                summary.filtered_out += 1
                return "duplicate"

        try:
            extracted = await self.extractor.fetch_and_extract(
                resolved_url, fallback_title=title
            )
        except PaywallOrBotGateError as exc:
            logger.info(
                "Paywall/bot gate/thin content for article %d (%s): %s",
                article_id,
                resolved_url,
                exc,
            )
            self.repo.mark_paywalled(
                article_id,
                http_status=exc.http_status,
                error_message=str(exc),
            )
            summary.paywalled += 1
            if cfg.collector.paywall_policy == "headline_only":
                self.repo.mark_summarized(
                    article_id,
                    headline=title,
                    category=DEFAULT_CATEGORY,
                    summary="원문 접근 제한(유료 구독 또는 접근 차단)으로 본문을 수집하지 못했습니다. 자세한 내용은 원문 링크를 확인하세요.",
                    takeaway=None,
                    organization=None,
                    sector=None,
                    region=None,
                    frameworks=[],
                    hashtags=[],
                    llm_provider="none",
                    llm_model="headline_only",
                    prompt_version=PROMPT_VERSION,
                )
            return "paywalled"
        except SSRFBlockedError as exc:
            logger.warning("SSRF blocked URL for article %d: %s", article_id, exc)
            self.repo.mark_failed(article_id, error_message=str(exc))
            summary.failed += 1
            return "failed"
        except Exception as exc:
            logger.warning("Extraction failed for article %d (%s): %s", article_id, resolved_url, exc)
            self.repo.mark_failed(article_id, error_message=f"Extraction error: {exc}")
            summary.failed += 1
            return "failed"

        canon_url = normalize_url(extracted.canonical_url) if extracted.canonical_url else None
        canon_hash = url_hash(canon_url) if canon_url else None
        self.repo.mark_extracted(
            article_id,
            raw_text=extracted.text,
            source_lang=extracted.source_lang,
            http_status=extracted.http_status,
            canonical_url=canon_url,
            canonical_url_hash=canon_hash,
            publisher_name=extracted.publisher_name,
        )
        summary.extracted += 1
        return "extracted"

    async def _retry_pending_fetch(
        self,
        cfg: AppConfig,
        summary: CycleSummary,
        attempted_ids: set[int],
    ) -> None:
        pending = [
            row
            for row in self.repo.get_articles_pending_fetch(limit=cfg.collector.max_articles_per_run)
            if int(row["id"]) not in attempted_ids
        ]
        if not pending:
            return
        logger.info("Retrying %d previously failed/incomplete articles for URL resolve & extraction.", len(pending))
        for row in pending:
            article_id = int(row["id"])
            canon = row.get("canonical_url")
            gnews = row.get("google_news_url")
            target_url = canon or gnews
            if not target_url:
                self.repo.mark_failed(article_id, error_message="No URL available for retry")
                continue
            await self._resolve_and_extract(
                article_id=article_id,
                target_url=target_url,
                already_resolved=bool(canon),
                title=row["original_title"],
                cfg=cfg,
                summary=summary,
            )

    async def _summarize_pending(self, cfg: AppConfig, summary: CycleSummary) -> None:
        pending = self.repo.get_articles_pending_summarization(limit=100)
        if not pending:
            return

        try:
            provider = self._llm_provider_override or create_llm_provider(cfg.llm)
        except Exception as exc:
            logger.error("Failed to initialize LLM provider '%s': %s", cfg.llm.provider, exc)
            summary.errors.append(f"LLM init error: {exc}")
            return

        sem = asyncio.Semaphore(max(1, provider.concurrency))

        async def _worker(article: dict[str, Any]) -> None:
            async with sem:
                await self._summarize_one(article, provider, summary)

        await asyncio.gather(*(_worker(a) for a in pending))

    async def _summarize_one(
        self,
        article: dict[str, Any],
        provider: LLMProvider,
        summary: CycleSummary,
    ) -> None:
        article_id = int(article["id"])
        source_lang = article.get("source_lang") or "en"
        user_prompt = build_user_prompt(
            title=article["original_title"],
            publisher=article.get("publisher_name"),
            published_date=article["published_date"],
            source_lang=source_lang,
            body_text=article["raw_text"],
        )

        last_err: Exception | None = None
        for attempt in range(3):
            try:
                result, model_used = await provider.generate_json(
                    SYSTEM_PROMPT,
                    user_prompt,
                    ArticleSummary,
                    source_lang=source_lang,
                )
                if not result.is_relevant:
                    self.repo.mark_filtered_out(
                        article_id,
                        reason=result.relevance_reason or "Not relevant to cyber resilience",
                        llm_provider=provider.provider_name,
                        llm_model=model_used,
                        prompt_version=PROMPT_VERSION,
                    )
                    summary.filtered_out += 1
                    return

                headline = result.headline.strip() or article["original_title"]
                body_summary = result.summary.strip()
                if not body_summary:
                    raise ValueError("LLM returned empty summary for relevant article")

                self.repo.mark_summarized(
                    article_id,
                    headline=headline,
                    category=result.category,
                    summary=body_summary,
                    takeaway=result.takeaway,
                    organization=result.organization,
                    sector=result.sector,
                    region=result.region,
                    frameworks=result.frameworks,
                    hashtags=result.hashtags,
                    llm_provider=provider.provider_name,
                    llm_model=model_used,
                    prompt_version=PROMPT_VERSION,
                )
                summary.summarized += 1
                logger.info(
                    "Summarized article %d [%s] (%s/%s): %s",
                    article_id,
                    CATEGORY_LABELS.get(result.category, result.category),
                    provider.provider_name,
                    model_used,
                    headline,
                )
                return
            except Exception as exc:
                last_err = exc
                err_desc = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                if attempt < 2:
                    backoff = 2.0 * (2**attempt)
                    logger.warning(
                        "LLM error for article %d (attempt %d/3, retrying in %.1fs): %s",
                        article_id,
                        attempt + 1,
                        backoff,
                        err_desc,
                    )
                    await asyncio.sleep(backoff)

        final_desc = f"{type(last_err).__name__}: {last_err}" if last_err and str(last_err) else type(last_err).__name__
        logger.error("LLM summarization failed permanently for article %d: %s", article_id, final_desc)
        self.repo.mark_failed(article_id, error_message=f"LLM error: {final_desc}")
        summary.failed += 1

    async def resummarize(
        self,
        *,
        article_id: int | None = None,
        limit: int = 200,
        config: AppConfig | None = None,
    ) -> CycleSummary:
        cfg = config or get_config()
        summary = CycleSummary()
        articles = self.repo.get_articles_for_resummarize(article_id=article_id, limit=limit)
        if not articles:
            return summary

        provider = self._llm_provider_override or create_llm_provider(cfg.llm)
        sem = asyncio.Semaphore(max(1, provider.concurrency))

        async def _worker(article: dict[str, Any]) -> None:
            async with sem:
                await self._summarize_one(article, provider, summary)

        await asyncio.gather(*(_worker(a) for a in articles))
        return summary

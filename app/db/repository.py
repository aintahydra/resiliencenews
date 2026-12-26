"""Repository layer for sources, articles, tags, FTS5 trigram search, trends, and crawl runs."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import SourceConfig
from app.constants import (
    CATEGORIES,
    CATEGORY_KEYS,
    CATEGORY_LABELS,
    DEFAULT_CATEGORY,
    KST,
    format_korean_date,
    normalize_category,
    utc_now_iso,
)
from app.db.database import Database


def _normalize_tag(tag: str) -> str:
    cleaned = tag.strip().lstrip("#").strip()
    cleaned = re.sub(r"\s+", "_", cleaned)
    return cleaned[:48]


def _escape_fts_trigram(query: str) -> str:
    """Escape a user query for safe FTS5 trigram phrase matching."""
    escaped = query.replace('"', '""')
    return f'"{escaped}"'


def _escape_like(query: str) -> str:
    return query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Repository:
    """All SQLite reads and writes for the Cyber Resilience News Aggregator."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Sources
    # ------------------------------------------------------------------
    def sync_sources(self, sources: list[SourceConfig]) -> list[dict[str, Any]]:
        """Sync [[sources]] from config.toml into the sources table and return active rows."""
        configured_names: set[str] = set()
        with self.db.connect() as conn:
            for src in sources:
                configured_names.add(src.name)
                conn.execute(
                    """
                    INSERT INTO sources (name, collector_type, url, enabled)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        collector_type = excluded.collector_type,
                        url = excluded.url,
                        enabled = excluded.enabled
                    """,
                    (src.name, src.resolved_type, src.url, 1 if src.enabled else 0),
                )
            if configured_names:
                placeholders = ",".join("?" for _ in configured_names)
                conn.execute(
                    f"UPDATE sources SET enabled = 0 WHERE name NOT IN ({placeholders})",
                    tuple(configured_names),
                )
            else:
                conn.execute("UPDATE sources SET enabled = 0")

            rows = conn.execute(
                "SELECT * FROM sources WHERE enabled = 1 ORDER BY id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_source_by_name(self, name: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM sources WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None

    def update_source_fetch_state(
        self,
        source_id: int,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        last_fetched_at: str | None = None,
    ) -> None:
        ts = last_fetched_at or utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE sources
                SET etag = COALESCE(?, etag),
                    last_modified = COALESCE(?, last_modified),
                    last_fetched_at = ?
                WHERE id = ?
                """,
                (etag, last_modified, ts, source_id),
            )

    # ------------------------------------------------------------------
    # Crawl Runs
    # ------------------------------------------------------------------
    def start_crawl_run(self, source_id: int | None) -> int:
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO crawl_runs (started_at, source_id) VALUES (?, ?)",
                (utc_now_iso(), source_id),
            )
            return int(cur.lastrowid)

    def finish_crawl_run(
        self,
        run_id: int,
        *,
        discovered_count: int = 0,
        extracted_count: int = 0,
        summarized_count: int = 0,
        filtered_count: int = 0,
        failed_count: int = 0,
        error_summary: str | None = None,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE crawl_runs
                SET finished_at = ?,
                    discovered_count = ?,
                    extracted_count = ?,
                    summarized_count = ?,
                    filtered_count = ?,
                    failed_count = ?,
                    error_summary = ?
                WHERE id = ?
                """,
                (
                    utc_now_iso(),
                    discovered_count,
                    extracted_count,
                    summarized_count,
                    filtered_count,
                    failed_count,
                    error_summary,
                    run_id,
                ),
            )

    # ------------------------------------------------------------------
    # Deduplication & Article Lifecycle
    # ------------------------------------------------------------------
    def exists_by_guid(self, source_guid: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM articles WHERE source_guid = ? LIMIT 1",
                (source_guid,),
            ).fetchone()
        return row is not None

    def exists_by_canonical_hash(
        self, canonical_url_hash: str, *, exclude_article_id: int | None = None
    ) -> bool:
        with self.db.connect() as conn:
            if exclude_article_id is not None:
                row = conn.execute(
                    "SELECT 1 FROM articles WHERE canonical_url_hash = ? AND id != ? LIMIT 1",
                    (canonical_url_hash, exclude_article_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT 1 FROM articles WHERE canonical_url_hash = ? LIMIT 1",
                    (canonical_url_hash,),
                ).fetchone()
        return row is not None

    def exists_similar_title_recent(
        self,
        normalized_title_hash: str,
        published_at: str,
        *,
        window_hours: int = 72,
        exclude_article_id: int | None = None,
    ) -> bool:
        try:
            pub_dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        except ValueError:
            pub_dt = datetime.now(timezone.utc)
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        lower = (pub_dt - timedelta(hours=window_hours)).replace(microsecond=0).isoformat()
        upper = (pub_dt + timedelta(hours=window_hours)).replace(microsecond=0).isoformat()
        with self.db.connect() as conn:
            if exclude_article_id is not None:
                row = conn.execute(
                    """
                    SELECT 1 FROM articles
                    WHERE normalized_title_hash = ?
                      AND published_at BETWEEN ? AND ?
                      AND id != ?
                    LIMIT 1
                    """,
                    (normalized_title_hash, lower, upper, exclude_article_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT 1 FROM articles
                    WHERE normalized_title_hash = ?
                      AND published_at BETWEEN ? AND ?
                    LIMIT 1
                    """,
                    (normalized_title_hash, lower, upper),
                ).fetchone()
        return row is not None

    def insert_discovered(
        self,
        *,
        source_id: int,
        source_guid: str,
        google_news_url: str | None,
        publisher_name: str | None,
        original_title: str,
        normalized_title_hash: str,
        published_at: str,
        published_date: str,
    ) -> int | None:
        """Insert a discovered article; returns article ID or None if source_guid already exists."""
        with self.db.connect() as conn:
            try:
                cur = conn.execute(
                    """
                    INSERT INTO articles (
                        source_id, source_guid, google_news_url, publisher_name,
                        original_title, normalized_title_hash, published_at, published_date,
                        discovered_at, status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'discovered')
                    """,
                    (
                        source_id,
                        source_guid,
                        google_news_url,
                        publisher_name,
                        original_title,
                        normalized_title_hash,
                        published_at,
                        published_date,
                        utc_now_iso(),
                    ),
                )
                return int(cur.lastrowid)
            except sqlite3.IntegrityError:
                return None

    def mark_resolved(
        self,
        article_id: int,
        *,
        canonical_url: str,
        canonical_url_hash: str,
    ) -> bool:
        """Update article to resolved; returns False if canonical_url_hash collides with existing."""
        with self.db.connect() as conn:
            try:
                conn.execute(
                    """
                    UPDATE articles
                    SET canonical_url = ?,
                        canonical_url_hash = ?,
                        status = 'resolved',
                        error_message = NULL
                    WHERE id = ?
                    """,
                    (canonical_url, canonical_url_hash, article_id),
                )
                return True
            except sqlite3.IntegrityError:
                # Duplicate canonical URL already exists; mark this duplicate filtered_out
                conn.execute(
                    """
                    UPDATE articles
                    SET status = 'filtered_out',
                        error_message = 'Duplicate canonical URL'
                    WHERE id = ?
                    """,
                    (article_id,),
                )
                return False

    def mark_extracted(
        self,
        article_id: int,
        *,
        raw_text: str,
        source_lang: str,
        http_status: int | None = 200,
        canonical_url: str | None = None,
        canonical_url_hash: str | None = None,
        publisher_name: str | None = None,
    ) -> None:
        with self.db.connect() as conn:
            if canonical_url and canonical_url_hash:
                # Only overwrite canonical URL if it doesn't conflict with another row
                conflict = conn.execute(
                    "SELECT 1 FROM articles WHERE canonical_url_hash = ? AND id != ? LIMIT 1",
                    (canonical_url_hash, article_id),
                ).fetchone()
                if conflict:
                    canonical_url = None
                    canonical_url_hash = None
            conn.execute(
                """
                UPDATE articles
                SET raw_text = ?,
                    source_lang = ?,
                    http_status = ?,
                    canonical_url = COALESCE(?, canonical_url),
                    canonical_url_hash = COALESCE(?, canonical_url_hash),
                    publisher_name = COALESCE(?, publisher_name),
                    status = 'extracted',
                    error_message = NULL
                WHERE id = ?
                """,
                (
                    raw_text,
                    source_lang,
                    http_status,
                    canonical_url,
                    canonical_url_hash,
                    publisher_name,
                    article_id,
                ),
            )

    def mark_paywalled(
        self,
        article_id: int,
        *,
        http_status: int | None,
        error_message: str,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE articles
                SET status = 'paywalled',
                    http_status = ?,
                    error_message = ?
                WHERE id = ?
                """,
                (http_status, error_message[:500], article_id),
            )

    def mark_failed(
        self,
        article_id: int,
        *,
        error_message: str,
        http_status: int | None = None,
        increment_retry: bool = True,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE articles
                SET status = 'failed',
                    http_status = COALESCE(?, http_status),
                    error_message = ?,
                    retry_count = retry_count + ?
                WHERE id = ?
                """,
                (http_status, error_message[:500], 1 if increment_retry else 0, article_id),
            )

    def mark_filtered_out(
        self,
        article_id: int,
        *,
        reason: str,
        llm_provider: str | None = None,
        llm_model: str | None = None,
        prompt_version: str | None = None,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE articles
                SET status = 'filtered_out',
                    error_message = ?,
                    llm_provider = COALESCE(?, llm_provider),
                    llm_model = COALESCE(?, llm_model),
                    prompt_version = COALESCE(?, prompt_version),
                    summarized_at = ?
                WHERE id = ?
                """,
                (reason[:500], llm_provider, llm_model, prompt_version, utc_now_iso(), article_id),
            )
            conn.execute("DELETE FROM articles_fts WHERE rowid = ?", (article_id,))

    def mark_summarized(
        self,
        article_id: int,
        *,
        headline: str,
        category: str,
        summary: str,
        takeaway: str | None,
        organization: str | None,
        sector: str | None,
        region: str | None,
        frameworks: list[str],
        hashtags: list[str],
        llm_provider: str,
        llm_model: str,
        prompt_version: str,
    ) -> None:
        cat_key = normalize_category(category)
        clean_frameworks = [f.strip() for f in frameworks if f and f.strip()]
        seen_tags: set[str] = set()
        clean_tags: list[str] = []
        for raw_tag in hashtags:
            tag = _normalize_tag(raw_tag)
            if not tag:
                continue
            low = tag.lower()
            if low not in seen_tags:
                seen_tags.add(low)
                clean_tags.append(tag)

        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE articles
                SET headline = ?,
                    category = ?,
                    summary = ?,
                    takeaway = ?,
                    organization = ?,
                    sector = ?,
                    region = ?,
                    frameworks_json = ?,
                    llm_provider = ?,
                    llm_model = ?,
                    prompt_version = ?,
                    summarized_at = ?,
                    status = 'summarized',
                    error_message = NULL
                WHERE id = ?
                """,
                (
                    headline.strip(),
                    cat_key,
                    summary.strip(),
                    takeaway.strip() if takeaway else None,
                    organization.strip() if organization else None,
                    sector.strip() if sector else None,
                    region.strip() if region else None,
                    json.dumps(clean_frameworks, ensure_ascii=False),
                    llm_provider,
                    llm_model,
                    prompt_version,
                    utc_now_iso(),
                    article_id,
                ),
            )

            # Replace tags
            conn.execute("DELETE FROM article_tags WHERE article_id = ?", (article_id,))
            for tag in clean_tags:
                low = tag.lower()
                conn.execute(
                    "INSERT OR IGNORE INTO tags (name, name_lower) VALUES (?, ?)",
                    (tag, low),
                )
                row = conn.execute(
                    "SELECT id FROM tags WHERE name_lower = ?",
                    (low,),
                ).fetchone()
                if row:
                    conn.execute(
                        "INSERT OR IGNORE INTO article_tags (article_id, tag_id) VALUES (?, ?)",
                        (article_id, row["id"]),
                    )

            # Sync FTS5 index
            self._upsert_fts(conn, article_id, clean_tags)

    def _upsert_fts(
        self, conn: sqlite3.Connection, article_id: int, tags: list[str]
    ) -> None:
        row = conn.execute(
            """
            SELECT headline, original_title, summary, takeaway, organization, publisher_name
            FROM articles WHERE id = ?
            """,
            (article_id,),
        ).fetchone()
        if not row:
            return
        conn.execute("DELETE FROM articles_fts WHERE rowid = ?", (article_id,))
        conn.execute(
            """
            INSERT INTO articles_fts (
                rowid, headline, original_title, summary, takeaway,
                organization, publisher_name, tags_text
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                article_id,
                row["headline"] or "",
                row["original_title"] or "",
                row["summary"] or "",
                row["takeaway"] or "",
                row["organization"] or "",
                row["publisher_name"] or "",
                " ".join(tags),
            ),
        )

    def get_articles_pending_fetch(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return discovered/resolved or retryable failed items that do not have raw_text yet."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM articles
                WHERE (
                    status IN ('discovered', 'resolved')
                    OR (status = 'failed' AND retry_count < 3 AND raw_text IS NULL)
                )
                ORDER BY published_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_articles_pending_summarization(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return extracted items (and retryable failed items that already have raw_text)."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM articles
                WHERE (status = 'extracted' OR (status = 'failed' AND retry_count < 3 AND raw_text IS NOT NULL))
                  AND raw_text IS NOT NULL
                  AND LENGTH(raw_text) > 0
                ORDER BY published_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_articles_for_resummarize(
        self, *, article_id: int | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            if article_id is not None:
                rows = conn.execute(
                    "SELECT * FROM articles WHERE id = ? AND raw_text IS NOT NULL",
                    (article_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM articles
                    WHERE raw_text IS NOT NULL AND LENGTH(raw_text) > 0
                    ORDER BY published_at DESC, id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def link_related_articles(
        self, primary_article_id: int, related_article_id: int, relation_type: str = "same_story"
    ) -> None:
        if primary_article_id == related_article_id:
            return
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO article_links (
                    primary_article_id, related_article_id, relation_type, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (primary_article_id, related_article_id, relation_type, utc_now_iso()),
            )

    # ------------------------------------------------------------------
    # Web Queries (Feed, Detail, Search, Tag Cloud, Trends, Live Updates)
    # ------------------------------------------------------------------
    def _build_filter_clause(
        self,
        *,
        category: str | None = None,
        q: str | None = None,
        tag: str | None = None,
        after_id: int | None = None,
    ) -> tuple[str, list[Any]]:
        clauses = ["a.status = 'summarized'"]
        params: list[Any] = []

        if category and category != "all" and category in CATEGORY_KEYS:
            clauses.append("a.category = ?")
            params.append(category)

        if tag and tag.strip():
            clean_tag = _normalize_tag(tag).lower()
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM article_tags atg
                    JOIN tags t ON t.id = atg.tag_id
                    WHERE atg.article_id = a.id AND t.name_lower = ?
                )
                """
            )
            params.append(clean_tag)

        if q and q.strip():
            query = q.strip()
            if len(query) >= 3:
                # Use FTS5 trigram index
                clauses.append(
                    "a.id IN (SELECT rowid FROM articles_fts WHERE articles_fts MATCH ?)"
                )
                params.append(_escape_fts_trigram(query))
            else:
                # 1-2 character query fallback via parameterized LIKE
                like_pat = f"%{_escape_like(query)}%"
                clauses.append(
                    """
                    (
                        COALESCE(a.headline, '') LIKE ? ESCAPE '\\'
                        OR COALESCE(a.original_title, '') LIKE ? ESCAPE '\\'
                        OR COALESCE(a.summary, '') LIKE ? ESCAPE '\\'
                        OR COALESCE(a.takeaway, '') LIKE ? ESCAPE '\\'
                        OR COALESCE(a.organization, '') LIKE ? ESCAPE '\\'
                        OR COALESCE(a.publisher_name, '') LIKE ? ESCAPE '\\'
                        OR EXISTS (
                            SELECT 1 FROM article_tags atg2
                            JOIN tags t2 ON t2.id = atg2.tag_id
                            WHERE atg2.article_id = a.id
                              AND t2.name LIKE ? ESCAPE '\\'
                        )
                    )
                    """
                )
                params.extend([like_pat] * 7)

        if after_id is not None:
            clauses.append("a.id > ?")
            params.append(after_id)

        return " AND ".join(clauses), params

    def _hydrate_articles(
        self, conn: sqlite3.Connection, rows: list[sqlite3.Row]
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        article_ids = [r["id"] for r in rows]
        placeholders = ",".join("?" for _ in article_ids)
        tag_rows = conn.execute(
            f"""
            SELECT atg.article_id, t.name
            FROM article_tags atg
            JOIN tags t ON t.id = atg.tag_id
            WHERE atg.article_id IN ({placeholders})
            ORDER BY t.id ASC
            """,
            tuple(article_ids),
        ).fetchall()

        tags_map: dict[int, list[str]] = {}
        for tr in tag_rows:
            tags_map.setdefault(tr["article_id"], []).append(tr["name"])

        result: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["tags"] = tags_map.get(item["id"], [])
            try:
                item["frameworks"] = (
                    json.loads(item["frameworks_json"]) if item.get("frameworks_json") else []
                )
            except (TypeError, ValueError):
                item["frameworks"] = []
            cat = normalize_category(item.get("category"))
            item["category"] = cat
            item["category_label"] = CATEGORY_LABELS[cat]
            item["day_label"] = format_korean_date(item["published_date"])
            result.append(item)
        return result

    def list_articles(
        self,
        *,
        category: str | None = None,
        q: str | None = None,
        tag: str | None = None,
        page: int = 1,
        per_page: int = 30,
    ) -> dict[str, Any]:
        page = max(1, page)
        per_page = max(1, min(100, per_page))
        offset = (page - 1) * per_page

        where_sql, params = self._build_filter_clause(category=category, q=q, tag=tag)
        with self.db.connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM articles a WHERE {where_sql}",
                tuple(params),
            ).fetchone()[0]

            latest_row = conn.execute(
                "SELECT COALESCE(MAX(id), 0) FROM articles WHERE status = 'summarized'"
            ).fetchone()
            latest_id = int(latest_row[0]) if latest_row else 0

            rows = conn.execute(
                f"""
                SELECT a.*
                FROM articles a
                WHERE {where_sql}
                ORDER BY a.published_date DESC, a.published_at DESC, a.id DESC
                LIMIT ? OFFSET ?
                """,
                tuple(params + [per_page, offset]),
            ).fetchall()
            items = self._hydrate_articles(conn, rows)

        total_pages = max(1, (total + per_page - 1) // per_page)
        return {
            "items": items,
            "total": total,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
            "latest_id": latest_id,
        }

    def get_updates_after(
        self,
        *,
        after_id: int,
        category: str | None = None,
        q: str | None = None,
        tag: str | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        where_sql, params = self._build_filter_clause(
            category=category, q=q, tag=tag, after_id=after_id
        )
        with self.db.connect() as conn:
            latest_row = conn.execute(
                "SELECT COALESCE(MAX(id), 0) FROM articles WHERE status = 'summarized'"
            ).fetchone()
            latest_id = int(latest_row[0]) if latest_row else 0

            rows = conn.execute(
                f"""
                SELECT a.*
                FROM articles a
                WHERE {where_sql}
                ORDER BY a.published_date DESC, a.published_at DESC, a.id DESC
                LIMIT ?
                """,
                tuple(params + [limit]),
            ).fetchall()
            items = self._hydrate_articles(conn, rows)

        return {"items": items, "latest_id": max(latest_id, after_id)}

    def get_category_counts(
        self, *, q: str | None = None, tag: str | None = None
    ) -> dict[str, int]:
        where_sql, params = self._build_filter_clause(category=None, q=q, tag=tag)
        counts: dict[str, int] = {"all": 0}
        for key, _ in CATEGORIES:
            counts[key] = 0

        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT COALESCE(a.category, '{DEFAULT_CATEGORY}') AS cat, COUNT(*) AS cnt
                FROM articles a
                WHERE {where_sql}
                GROUP BY cat
                """,
                tuple(params),
            ).fetchall()

        total = 0
        for row in rows:
            cat = normalize_category(row["cat"])
            cnt = int(row["cnt"])
            counts[cat] = counts.get(cat, 0) + cnt
            total += cnt
        counts["all"] = total
        return counts

    def get_article_by_id(self, article_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT a.*, s.name AS source_name
                FROM articles a
                LEFT JOIN sources s ON s.id = a.source_id
                WHERE a.id = ? AND a.status = 'summarized'
                """,
                (article_id,),
            ).fetchone()
            if not row:
                return None
            article = self._hydrate_articles(conn, [row])[0]

            # Explicit linked articles first
            linked_rows = conn.execute(
                """
                SELECT a.* FROM articles a
                JOIN article_links l
                  ON (l.related_article_id = a.id AND l.primary_article_id = ?)
                  OR (l.primary_article_id = a.id AND l.related_article_id = ?)
                WHERE a.status = 'summarized' AND a.id != ?
                ORDER BY a.published_at DESC
                LIMIT 10
                """,
                (article_id, article_id, article_id),
            ).fetchall()

            related = self._hydrate_articles(conn, linked_rows)
            if not related and article["tags"]:
                # Fallback: articles sharing tags within ±7 days
                tag_placeholders = ",".join("?" for _ in article["tags"])
                lower_tags = [t.lower() for t in article["tags"]]
                sim_rows = conn.execute(
                    f"""
                    SELECT a.*, COUNT(DISTINCT t.id) AS shared_tags
                    FROM articles a
                    JOIN article_tags atg ON atg.article_id = a.id
                    JOIN tags t ON t.id = atg.tag_id
                    WHERE a.status = 'summarized'
                      AND a.id != ?
                      AND t.name_lower IN ({tag_placeholders})
                    GROUP BY a.id
                    ORDER BY shared_tags DESC, a.published_date DESC
                    LIMIT 5
                    """,
                    tuple([article_id] + lower_tags),
                ).fetchall()
                related = self._hydrate_articles(conn, sim_rows)

            article["related_articles"] = related
            return article

    def get_tag_cloud(
        self,
        *,
        period: str = "week",
        category: str | None = None,
        exclude_lower: frozenset[str] = frozenset(),
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        days_map = {"day": 1, "week": 7, "month": 30, "year": 365}
        days = days_map.get(period, 7)
        today_kst = datetime.now(KST).date()
        cutoff = (today_kst - timedelta(days=days - 1)).isoformat()

        clauses = ["a.status = 'summarized'", "a.published_date >= ?"]
        params: list[Any] = [cutoff]

        if category and category != "all" and category in CATEGORY_KEYS:
            clauses.append("a.category = ?")
            params.append(category)

        if exclude_lower:
            placeholders = ",".join("?" for _ in exclude_lower)
            clauses.append(f"t.name_lower NOT IN ({placeholders})")
            params.extend(sorted(exclude_lower))

        where_sql = " AND ".join(clauses)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT t.name, COUNT(DISTINCT atg.article_id) AS count
                FROM tags t
                JOIN article_tags atg ON atg.tag_id = t.id
                JOIN articles a ON a.id = atg.article_id
                WHERE {where_sql}
                GROUP BY t.id
                ORDER BY count DESC, t.name ASC
                LIMIT ?
                """,
                tuple(params + [limit]),
            ).fetchall()

        tags = [{"name": r["name"], "count": int(r["count"])} for r in rows]
        if tags:
            max_cnt = max(t["count"] for t in tags)
            min_cnt = min(t["count"] for t in tags)
            span = max(1, max_cnt - min_cnt)
            for t in tags:
                weight = (t["count"] - min_cnt) / span if max_cnt != min_cnt else 0.5
                t["weight"] = round(weight, 3)
        return tags

    def get_trends(
        self,
        *,
        unit: str = "day",
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        today_kst = datetime.now(KST).date()
        clauses = ["status = 'summarized'"]
        params: list[Any] = []

        if category and category != "all" and category in CATEGORY_KEYS:
            clauses.append("category = ?")
            params.append(category)

        if unit == "month":
            # Last 12 months
            start_year = today_kst.year
            start_month = today_kst.month - 11
            while start_month <= 0:
                start_month += 12
                start_year -= 1
            cutoff = f"{start_year:04d}-{start_month:02d}-01"
            clauses.append("published_date >= ?")
            params.append(cutoff)
            group_expr = "SUBSTR(published_date, 1, 7)"
        elif unit == "year":
            group_expr = "SUBSTR(published_date, 1, 4)"
        else:
            unit = "day"
            cutoff = (today_kst - timedelta(days=29)).isoformat()
            clauses.append("published_date >= ?")
            params.append(cutoff)
            group_expr = "published_date"

        where_sql = " AND ".join(clauses)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT {group_expr} AS bucket, COUNT(*) AS count
                FROM articles
                WHERE {where_sql}
                GROUP BY bucket
                ORDER BY bucket ASC
                """,
                tuple(params),
            ).fetchall()

        counts_by_bucket = {r["bucket"]: int(r["count"]) for r in rows}

        if unit == "day":
            series: list[dict[str, Any]] = []
            for i in range(29, -1, -1):
                d = (today_kst - timedelta(days=i)).isoformat()
                series.append({"label": d, "count": counts_by_bucket.get(d, 0)})
            return series

        if unit == "month":
            series = []
            y, m = today_kst.year, today_kst.month - 11
            while m <= 0:
                m += 12
                y -= 1
            for _ in range(12):
                key = f"{y:04d}-{m:02d}"
                series.append({"label": key, "count": counts_by_bucket.get(key, 0)})
                m += 1
                if m > 12:
                    m = 1
                    y += 1
            return series

        return [{"label": k, "count": v} for k, v in sorted(counts_by_bucket.items())]

    def get_health_stats(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            total_summarized = conn.execute(
                "SELECT COUNT(*) FROM articles WHERE status = 'summarized'"
            ).fetchone()[0]
            pending_extracted = conn.execute(
                "SELECT COUNT(*) FROM articles WHERE status = 'extracted'"
            ).fetchone()[0]
            last_run = conn.execute(
                """
                SELECT started_at, finished_at, discovered_count, extracted_count,
                       summarized_count, filtered_count, failed_count, error_summary
                FROM crawl_runs
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()
        return {
            "total_summarized": int(total_summarized),
            "pending_extracted": int(pending_extracted),
            "last_crawl": dict(last_run) if last_run else None,
        }

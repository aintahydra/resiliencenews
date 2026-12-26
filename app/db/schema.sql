-- Cyber Resilience News Aggregator SQLite Schema (WAL + FTS5 trigram)

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    collector_type TEXT NOT NULL,
    url TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    etag TEXT,
    last_modified TEXT,
    last_fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    source_guid TEXT NOT NULL UNIQUE,
    google_news_url TEXT,
    canonical_url TEXT,
    canonical_url_hash TEXT UNIQUE,
    publisher_name TEXT,
    original_title TEXT NOT NULL,
    normalized_title_hash TEXT,
    source_lang TEXT,
    published_at TEXT NOT NULL,
    published_date TEXT NOT NULL,
    discovered_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'discovered',
    retry_count INTEGER NOT NULL DEFAULT 0,
    http_status INTEGER,
    error_message TEXT,
    raw_text TEXT,
    headline TEXT,
    category TEXT,
    summary TEXT,
    takeaway TEXT,
    organization TEXT,
    sector TEXT,
    region TEXT,
    frameworks_json TEXT,
    llm_provider TEXT,
    llm_model TEXT,
    prompt_version TEXT,
    summarized_at TEXT
);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    name_lower TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS article_tags (
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (article_id, tag_id)
);

CREATE TABLE IF NOT EXISTS article_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    primary_article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    related_article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL DEFAULT 'same_story',
    created_at TEXT NOT NULL,
    UNIQUE (primary_article_id, related_article_id)
);

CREATE TABLE IF NOT EXISTS crawl_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    source_id INTEGER REFERENCES sources(id),
    discovered_count INTEGER NOT NULL DEFAULT 0,
    extracted_count INTEGER NOT NULL DEFAULT 0,
    summarized_count INTEGER NOT NULL DEFAULT 0,
    filtered_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    error_summary TEXT
);

-- Standalone FTS5 virtual table using trigram tokenizer for Korean substring/compound-word search.
-- rowid matches articles.id.
CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
    headline,
    original_title,
    summary,
    takeaway,
    organization,
    publisher_name,
    tags_text,
    tokenize = 'trigram'
);

CREATE INDEX IF NOT EXISTS idx_articles_pub ON articles(published_date DESC, published_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
CREATE INDEX IF NOT EXISTS idx_articles_category ON articles(category);
CREATE INDEX IF NOT EXISTS idx_articles_title_hash ON articles(normalized_title_hash, published_at);
CREATE INDEX IF NOT EXISTS idx_article_tags_tag ON article_tags(tag_id, article_id);
CREATE INDEX IF NOT EXISTS idx_crawl_runs_started ON crawl_runs(started_at DESC);

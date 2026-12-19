# Overall Design: Cyber Resilience News Aggregator (`resiliencenews`)

- **Document ID**: `DESIGN_01_OVERALL`
- **Status**: Draft (Rev. 2 — aligned with `config.toml` & Korean UI)
- **Date**: 2026-12-18
- **Reference UI**: `http://161.33.45.195:8080/`
- **Site Title / Display Language**: `사이버회복력 정보` (Korean UI & Korean summaries)

---

## 1. Overview & Goals

### 1.1 Purpose
Build a lightweight, self-hosted web application (`사이버회복력 정보`) that continuously collects, extracts, summarizes, and presents **cyber resilience** news articles in a clean, scannable daily feed modeled after `http://161.33.45.195:8080/`.

Each article is fetched from its original source (including English-language global news via Google News RSS as well as Korean sources), translated/distilled into a concise **single-paragraph Korean summary** (plus category, structured metadata, key takeaway, and hashtags) using a configurable LLM backend—either a **local Ollama instance** (`provider = "local"`, with separate models for Korean vs. foreign-language articles) or **Anthropic Claude** (`provider = "claude"`).

### 1.2 Reference Site UX Analysis (`http://161.33.45.195:8080/`)
Inspecting the reference site reveals a fast, content-first, server-rendered architecture with zero SPA bloat:

| Reference Feature | Behavior Observed | Planned Adaptation for `resiliencenews` |
|---|---|---|
| **Sticky Top Header** | Brand link, section navigation with counts, full-text search with clear (`×`) button, light/dark theme toggle, collapsible sidebar toggle | Identical clean header branded with `[server].site_title` (`사이버회복력 정보`) |
| **Collapsible Side Pane** | Tag Cloud (일간 / 주간 / 월간 / 연간) + Collected Article Volume Trend Chart (날짜별 / 월별 / 연도별 + 표로 보기) | Include both widgets backed by lightweight JSON endpoints; Tag Cloud honors `[tagcloud].exclude` |
| **Category Tabs** | Horizontal filter tabs with item counts (`전체`, plus domain-specific subcategories) | Korean Cyber Resilience categories (e.g., `전체`, `법규 및 전략`, `기술 및 도구`, `사고 및 복구`, `기업 및 공급망`, `기타`) |
| **Chronological Daily Feed** | Articles grouped under `YYYY-MM-DD (요일)` headings; cards with Korean title, category badge, `<dl>` metadata, 1-paragraph Korean AI summary, `#해시태그`, and publisher source link | Same card layout; add optional 1-line **핵심 시사점** highlight and original title attribution |
| **Detail View** | `/articles/{id}` displaying full metadata and linked coverage from multiple outlets | Support single-article and clustered multi-source detail view |
| **Auto-Refresh (No Reload)** | Periodic lightweight poll showing newly collected items without a full page reload | Controlled by `[server].refresh_seconds` (0 disables; `< 5` clamped to `5`; applies on next page load) |
| **Theming & Accessibility** | CSS custom properties (`data-theme="dark|light"`), semantic HTML, responsive drawer on `< 900px` | Keep zero-framework vanilla CSS + small progressive-enhancement JS |

### 1.3 Key Design Goals
1. **Reliable News Discovery**: Combine **Google News Search RSS** (configured in `[[sources]]`) with optional curated direct RSS feeds and a pluggable browser-based Plan B fallback.
2. **Unified `config.toml` with Hot Reload**: Centralize server, LLM, collector, tag cloud, and source settings in a single `config.toml` (with secrets in `.env`), applying runtime changes (LLM provider, tag cloud exclusions, refresh interval) without restarting the server.
3. **Dual-Backend LLM Summarization (`local` & `claude`)**: Support local **Ollama** (routing Korean vs. foreign-language articles to `model` and `foreign_model` respectively) and **Anthropic Claude** (`claude_model` with configurable `think_level`), all producing Korean summaries.
4. **Grounded, High-Signal Summaries**: Filter out irrelevant noise/PR fluff and prevent LLM hallucinations when full article text cannot be fetched (e.g., paywalls).
5. **Low Operational Overhead**: Single-host deployment using Python 3.12 (stdlib `tomllib`) + SQLite (`data/news.db`, WAL + FTS5).

---

## 2. System Architecture

The system consists of two loosely coupled components sharing a SQLite database (`data/news.db`) and a single `config.toml`:
1. **Ingestion & Summarization Worker**: Runs every `[collector].interval_minutes` (default 30 min), re-reads `config.toml` at the start of each cycle, discovers new items from enabled `[[sources]]`, resolves redirects, extracts article text, runs LLM summarization/translation into Korean (when `[llm].enabled = true`), and writes structured records to SQLite.
2. **Web Server (FastAPI + Jinja2)**: Binds to `[server].host`:`[server].port` (`0.0.0.0:8081`), serves Korean SSR HTML pages and lightweight JSON endpoints (tag cloud, trend stats, live incremental updates), and re-reads hot-reloadable keys (`site_title`, `refresh_seconds`, `[tagcloud].exclude`) on page load / API call without restart.

```mermaid
flowchart TD
    CFG["config.toml + .env<br/>(Hot-reloaded per cycle / page load)"]

    subgraph Sources["1. News Discovery ([[sources]])"]
        A1["Plan A1: Google News Search RSS"]
        A2["Plan A2: Direct Cyber/Gov RSS Feeds"]
        B1["Plan B (Fallback): Playwright Scraper"]
    end

    subgraph Pipeline["2. Collector & Enrichment Worker"]
        D["Age Filter (max_age_days) & Deduplicator"]
        R["Google News Redirect Resolver"]
        E["Article Fetcher & Text Extractor (Trafilatura)"]
        LANG["Source Language Detector (ko vs foreign)"]
        L["LLM Summarizer & Translator (-> Korean)"]
    end

    subgraph LLM["LLM Providers ([llm].provider)"]
        O["local: Ollama (127.0.0.1:11434)<br/>model / foreign_model"]
        C["claude: Anthropic API<br/>claude_model + think_level"]
    end

    subgraph Storage["3. Storage"]
        DB[("SQLite: data/news.db<br/>(WAL + FTS5)")]
    end

    subgraph Web["4. Web Application (0.0.0.0:8081)"]
        API["FastAPI + Jinja2 SSR (Korean UI)"]
        UI["Browser UI (Cards, Search, Tag Cloud, Trends, Live Refresh)"]
    end

    CFG -.-> Pipeline
    CFG -.-> API
    A1 --> D
    A2 --> D
    B1 -.-> D
    D --> R --> E --> LANG --> L
    L <--> O
    L <--> C
    L --> DB
    DB --> API --> UI
```

---

## 3. News Acquisition Strategy (Plan A + Plan B)

### 3.1 Plan A1 (Primary): Google News Search RSS
Although dedicated third-party "cyber resilience only" RSS feeds are scarce, **Google News natively provides an RSS 2.0 feed for any search query** by inserting `/rss/` into the search URL:

```toml
[[sources]]
name = "Google News"
url = "https://news.google.com/rss/search?q=%22cyber+resilience%22&hl=en-US&gl=US&ceid=US:en"
enabled = true
```

This delivers the same search results as the interactive `news.google.com/search` page in structured XML (`title`, `link`, `guid`, `pubDate`, `source`) without needing browser automation for discovery. Additional Google News queries (e.g., `"cyber resiliency"`, `"operational resilience" cybersecurity`, `"Cyber Resilience Act" OR "DORA"`, or Korean queries like `사이버회복력 OR 사이버복원력`) can be added simply as extra `[[sources]]` entries in `config.toml`.

> **Note on Usage Terms**: Google News RSS XML includes a personal/non-commercial notice. For personal or internal team dashboards this works well; if the site is ever commercialized, prioritize Plan A2 (direct publisher RSS feeds) or licensed news APIs (e.g., GDELT, NewsAPI, Event Registry).

#### Critical Technical Detail: Resolving Google News Redirect URLs
Google News RSS `<link>` values look like:
`https://news.google.com/rss/articles/CBMi...`

Since mid-2024, these links do **not** return a simple HTTP `302` redirect to the publisher; an HTTP client receives a `200 OK` HTML splash page using an encrypted token (`AU_yqL...`) resolved client-side via Google's `batchexecute` RPC.

Therefore, the pipeline includes a dedicated **URL Resolver** component with a 2-tier strategy:
1. **Tier 1 (Fast, Lightweight)**: Use `googlenewsdecoder` (or direct decoding of `data-n-a-sg` / `data-n-a-ts` tokens via Google News's `batchexecute` `Fbv4je` call) with per-request jitter/rate limiting (e.g., 1 request every 1.5–2 seconds).
2. **Tier 2 (Fallback)**: If Tier 1 fails due to format changes, optionally resolve via a headless Playwright browser context (following the client-side navigation to `page.url`).
3. **Cache Forever**: Once resolved, persist `canonical_url` mapped to `source_guid` in SQLite so the same Google News link is never resolved twice.

### 3.2 Plan A2 (Complementary): Curated Direct RSS Feeds + Topic Filter
Any standard RSS/Atom feed can be added directly to `[[sources]]` in `config.toml`. The collector automatically detects the collector type from the URL (`news.google.com/rss/` -> `google_news_rss`; otherwise -> standard `rss`), with optional `type` and `keywords` fields supported on `[[sources]]` entries for general cybersecurity feeds:

| Source Type | Example Feeds | Filtering Rule |
|---|---|---|
| **Gov / Standards** | CISA News & Advisories, ENISA News, NCSC UK, NIST Cybersecurity Insights, KISA | Optional `keywords` pre-filter (`resilience`, `recovery`, `continuity`, `CRA`, `DORA`, `NIS2`, `복원력`, `회복력`) + LLM relevance check |
| **Security Media** | BleepingComputer, The Record, Dark Reading, SecurityWeek, 보안뉴스, 데일리시큐 | Optional `keywords` pre-filter + LLM relevance check |
| **Vendor / Research** | Dedicated resilience/continuity blogs (optional, user-configurable) | Filtered against pure marketing via LLM relevance gate |

### 3.3 Plan B (Fallback): Pluggable Web Scraper (`news.google.com/search`)
Define a common `SourceCollector` interface (`collect() -> list[DiscoveredItem]`) so that a Playwright-based collector for `https://news.google.com/search?q=cyber%20resilience...` (or other non-RSS pages) can be plugged in via `type = "playwright"` on a `[[sources]]` entry if RSS feeds are ever unavailable. Plan B reuses the exact same downstream filtering, extraction, and LLM summarization stages.

### 3.4 Collection Bounds, Fetching, Extraction & Error Handling
During each collection cycle (`[collector].interval_minutes = 30`):

1. **Feed Filtering & Capping (Per Source)**:
   - Discard any feed item whose `pubDate` is older than `[collector].max_age_days` (default `60` days).
   - Sort remaining undiscovered items **newest first** (`pubDate DESC`).
   - Process at most `[collector].max_articles_per_run` (default `30`) items **per source** per cycle.
2. **HTTP Fetch**:
   - Use `httpx` (async, HTTP/2 enabled) with sensible timeouts (`connect=10s, read=20s`), realistic `User-Agent`, redirect limit (`max_redirects=5`), and per-domain rate limiting (min 2s between hits to the same host).
   - **SSRF Protection**: Validate resolved IP addresses before connecting; block loopback, link-local, and RFC1918 private ranges (re-checking on redirects).
   - Respect `ETag` / `If-Modified-Since` on RSS feeds.
3. **Main Content Extraction & Source Language Detection**:
   - Primary extractor: **`trafilatura`** (extracts clean body text, title, author, publication date, and canonical `<link rel="canonical">`).
   - Fallback extractor: **`readability-lxml`** + `BeautifulSoup` if `trafilatura` returns sparse output (`< 300` chars).
   - **Language Detection (`source_lang`)**: Inspect the extracted title + body text (e.g., Hangul character ratio threshold `>= 0.15` -> `"ko"`, otherwise `"foreign"` / ISO code such as `"en"`). This drives local Ollama model routing (`model` vs. `foreign_model`).
4. **Paywalls, Anti-Bot Gates & Failures**:
   - Do **not** attempt to bypass CAPTCHAs, anti-bot challenges, or hard paywalls.
   - If a site returns `401`/`402`/`403`/`429`, a CAPTCHA page, or extracted text `< 250` characters:
     - Mark `status = "paywalled"` or `"failed"` with `http_status` and `error_message`.
     - Default policy: `skip` (do not publish thin/unverified cards or let the LLM fabricate details from headlines alone); optionally configurable to `headline_only` with an explicit notice.

### 3.5 Deduplication & Story Clustering
1. **Stage 1 — Exact / URL Dedup (Before Fetching & LLM)**:
   - Strip tracking query parameters (`utm_*`, `fbclid`, `gclid`, `oc`, `ref`) and normalize host/path.
   - Deduplicate against stored `source_guid` and `canonical_url_hash`.
   - Near-identical normalized title hash within a 72-hour window skips duplicate wire syndications (e.g., Yahoo Finance republishing the same article).
2. **Stage 2 — Story Clustering (Phase 3 Enhancement)**:
   - Group multiple outlets reporting the same event (title similarity + overlapping entities within a 3-day window) under a single primary story card with a "관련 기사" list on the detail page, matching `http://161.33.45.195:8080/incidents/{id}`.

---

## 4. LLM Summarization & Enrichment Pipeline

### 4.1 Dual-Backend Provider Architecture (`local` & `claude`)
The `[llm]` section of `config.toml` is re-read at the start of every collection cycle so switching between `local` and `claude` (or changing models/parameters) takes effect on the **next collection cycle without restarting the service**.

If `[llm].enabled = false`, the collector still discovers, resolves, and extracts articles (storing them with `status = "extracted"`), pausing LLM summarization until re-enabled.

```python
class LLMProvider(Protocol):
    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[BaseModel],
        *,
        source_lang: str,
    ) -> tuple[BaseModel, str]:  # (parsed_result, actual_model_used)
        ...
```

| `[llm].provider` | Backend & Auth | Model Selection | Key Parameters from `config.toml` |
|---|---|---|---|
| `"local"` | Local Ollama HTTP API (`/api/chat`); bare `host:port` in `endpoint` (e.g. `127.0.0.1:11434`) is normalized to `http://127.0.0.1:11434` | **Language-routed**:<br/>- Korean article (`source_lang == "ko"`) -> `model` (e.g. `solar:10.7b`)<br/>- Non-Korean article -> `foreign_model` (e.g. `gemma4:31b`) | `timeout_seconds = 180`<br/>`num_ctx = 8192` (`options.num_ctx`)<br/>`think = false` (passed to Ollama to suppress reasoning trace on thinking-capable models)<br/>`format: <json_schema>` (structured JSON output)<br/>Concurrency: `1` (serial to avoid VRAM contention) |
| `"claude"` | Anthropic Messages API (`ANTHROPIC_API_KEY` loaded from `.env` at startup) | Uses `claude_model` (e.g. `claude-sonnet-5-5`) for **all** articles regardless of source language | `think_level = "low"` (mapped to Anthropic thinking effort/budget; `"off"`/`"none"` disables thinking)<br/>Structured output via tool-use / JSON schema<br/>Concurrency: `3–4` |

*(The `LLMProvider` protocol remains cleanly extensible if additional providers such as OpenAI are needed later.)*

### 4.2 Single-Pass Enrichment Schema (Korean Output)
Regardless of whether the source article is in English or Korean, the LLM produces a single Pydantic-validated JSON object in **Korean**:

```json
{
  "is_relevant": true,
  "relevance_reason": "EU 사이버 복원력법(CRA) 이행 가이드라인 및 IoT 제조사 준수 일정을 다룸.",
  "category": "법규 및 전략",
  "headline": "EU, 사이버 복원력법(CRA) 제조사 이행 가이드라인 공개",
  "summary": "유럽연합 집행위원회와 ENISA가 사이버 복원력법(CRA)의 단계적 시행을 앞두고 하드웨어·소프트웨어 제조사를 위한 실무 가이드라인을 발표했다. 문서에는 제품 수명주기 전반의 보안 업데이트 제공 의무, SBOM(소프트웨어 자재명세서) 관리 기준, 그리고 악용 중인 취약점에 대한 24시간 내 조기 보고 절차가 구체적으로 담겼다. 규정은 2027년 전면 적용될 예정이며, EU 역내 판매 기업은 공급망 전반의 복원력 점검이 필요하다.",
  "takeaway": "EU 시장 대상 제품 벤더는 2027년 전면 시행 전 SBOM 생성 및 취약점 24시간 보고 체계를 정비해야 한다.",
  "organization": "European Commission / ENISA",
  "sector": "제조·IoT·소프트웨어",
  "region": "EU",
  "frameworks": ["EU CRA", "NIS2"],
  "hashtags": ["사이버복원력법", "EU_CRA", "SBOM", "ENISA", "취약점보고"]
}
```

### 4.3 Controlled Category Taxonomy (Korean UI Tabs)
Mapped directly to the horizontal category tabs in the Korean UI (aligned with the reference site's tab bar):

| Category Key (DB) | Display Label (Korean) | Scope |
|---|---|---|
| `policy_strategy` | `법규 및 전략` | Laws, mandates, national strategies, frameworks, standards, governance (EU CRA, DORA, NIS2, NIST, ISO 22301) |
| `tech_tools` | `기술 및 도구` | Immutable backups, recovery automation, resilience testing/chaos engineering, AI for resilience, technical architectures (filtered against pure marketing) |
| `incident_recovery` | `사고 및 복구` | Major outages, ransomware/cyberattacks with operational impact, crisis response and recovery lessons |
| `enterprise_supply` | `기업 및 공급망` | Enterprise resilience initiatives, third-party/vendor supply-chain resilience, sector collaborations |
| `research_trends` | `연구 및 동향` | Industry surveys, maturity benchmarks, analyst reports, cyber resilience trend studies |
| `other` | `기타` | Relevant cyber resilience items that do not cleanly fit the above |

*(Exact tab count and labels can be tightened—e.g., consolidating into 3–4 tabs such as `법규 및 전략`, `기술 및 도구`, `사고 및 복구`, `기타`—before Phase 1 coding; see §10.)*

### 4.4 Prompt Engineering, Korean Translation & Quality Guardrails
- **Strict Grounding**: Instruct the model to rely *exclusively* on the provided article text, never invent dates, metrics, or entity names, and return `null` for metadata fields not explicitly stated.
- **Natural Korean Translation & Terminology**:
  - Translate and summarize foreign-language articles into clear, news-briefing-style Korean (declarative `~했다` / `~이다` style matching `http://161.33.45.195:8080/`).
  - Keep standard international acronyms, vendor names, and regulation codes intact (e.g., `DORA`, `NIS2`, `CRA`, `NIST CSF`, `SBOM`, `IKEA`, `CISA`).
  - Always store `original_title` alongside the Korean `headline` so readers see the original headline next to the publisher link.
- **Noise Rejection**: Set `is_relevant = false` for unrelated articles (e.g., physical climate resilience without a cyber angle, thin promotional press releases with zero substance). Rejected items are saved as `status = 'filtered_out'` so they are never reprocessed.
- **Context Budgeting**: Truncate extracted text cleanly at paragraph boundaries to fit well within Ollama's `num_ctx = 8192` (e.g., cap article body at ~10,000–12,000 characters, leaving generous headroom for system prompt, JSON schema, and Korean output).
- **Hashtag Normalization**: Generate 3–5 concise hashtags without leading `#` or spaces; generic tags listed in `[tagcloud].exclude` remain stored on the article for card display and search, and are filtered only when rendering the Tag Cloud.
- **Provenance & Retries**: Record `llm_provider` (`local` | `claude`), actual `llm_model` (`solar:10.7b`, `gemma4:31b`, `claude-sonnet-5-5`), and `prompt_version`. Retry up to 2 times on malformed JSON or transient HTTP/API errors with exponential backoff.

---

## 5. Data Model & Storage (`data/news.db`, SQLite + FTS5)

SQLite at `[collector].database` (`data/news.db`) in **WAL (Write-Ahead Logging)** mode allows concurrent web reads while the collector writes, requires zero external DB infrastructure, and supports fast full-text search via **FTS5**.

### 5.1 Entity Relationship Overview

```mermaid
erDiagram
    sources ||--o{ articles : discovers
    articles ||--o{ article_tags : has
    tags ||--o{ article_tags : labels
    articles ||--o{ article_links : clusters
    crawl_runs ||--o{ sources : tracks
```

### 5.2 Core Tables

#### `sources` (Synced from `[[sources]]` in `config.toml`)
| Column | Type | Description |
|---|---|---|
| `id` | `INTEGER PK` | Auto-increment ID |
| `name` | `TEXT UNIQUE` | Source name from `config.toml` (e.g., `Google News`) |
| `collector_type` | `TEXT` | `google_news_rss` \| `rss` \| `playwright` |
| `url` | `TEXT NOT NULL` | Feed or search URL |
| `enabled` | `INTEGER` | `1` or `0` (synced from `config.toml`) |
| `etag` / `last_modified` | `TEXT` | HTTP conditional GET headers |
| `last_fetched_at` | `TEXT` | ISO-8601 UTC timestamp |

#### `articles` (Primary news items)
| Column | Type | Description |
|---|---|---|
| `id` | `INTEGER PK` | Auto-increment ID |
| `source_id` | `INTEGER FK` | Originating collector (`sources.id`) |
| `source_guid` | `TEXT UNIQUE` | RSS `<guid>` or fallback hash for idempotency |
| `google_news_url` | `TEXT` | Original redirect URL (if from Google News) |
| `canonical_url` | `TEXT` | Resolved & normalized publisher URL |
| `canonical_url_hash` | `TEXT UNIQUE` | SHA-256 of normalized canonical URL |
| `publisher_name` | `TEXT` | Publisher display name (e.g., `Ingka Group`, `BleepingComputer`) |
| `original_title` | `TEXT NOT NULL` | Raw title from feed/page |
| `source_lang` | `TEXT` | Detected source language (`ko`, `en`, `other`) for Ollama model routing |
| `published_at` | `TEXT NOT NULL` | ISO-8601 UTC publication date |
| `published_date` | `TEXT NOT NULL` | `YYYY-MM-DD` (in `Asia/Seoul` timezone) indexed for daily grouping |
| `discovered_at` | `TEXT NOT NULL` | First seen timestamp |
| `status` | `TEXT NOT NULL` | Pipeline state (see §5.3) |
| `retry_count` | `INTEGER DEFAULT 0` | Retry counter for transient failures |
| `http_status` | `INTEGER` | Last fetch HTTP status code |
| `error_message` | `TEXT` | Diagnostic message on failure |
| `raw_text` | `TEXT` | Extracted clean article text (retained for re-summarization) |
| `headline` | `TEXT` | Korean display headline generated by LLM |
| `category` | `TEXT` | Controlled category key (see §4.3) |
| `summary` | `TEXT` | Single-paragraph Korean LLM summary |
| `takeaway` | `TEXT` | Optional 1-sentence Korean resilience takeaway |
| `organization` | `TEXT` | Primary organization/entity (nullable) |
| `sector` | `TEXT` | Industry sector (nullable) |
| `region` | `TEXT` | Country/region (nullable) |
| `frameworks_json` | `TEXT` | JSON array of mentioned standards/laws (e.g., `["EU CRA", "DORA"]`) |
| `llm_provider` | `TEXT` | `local` \| `claude` |
| `llm_model` | `TEXT` | Actual model used (`solar:10.7b`, `gemma4:31b`, `claude-sonnet-5-5`) |
| `prompt_version` | `TEXT` | e.g., `v1` |
| `summarized_at` | `TEXT` | ISO-8601 UTC timestamp |

#### `tags` & `article_tags`
- `tags(id INTEGER PK, name TEXT UNIQUE, name_lower TEXT UNIQUE)` — `name_lower` enables exact, case-insensitive whole-tag exclusion against `[tagcloud].exclude`.
- `article_tags(article_id INTEGER FK, tag_id INTEGER FK, PRIMARY KEY(article_id, tag_id))` — supports fast period-windowed Tag Cloud aggregation (`day` / `week` / `month` / `year`) and tag co-occurrence queries.

#### `articles_fts` (SQLite FTS5 Virtual Table — Korean-Friendly)
- Indexes `headline`, `original_title`, `summary`, `takeaway`, `organization`, `publisher_name`, and concatenated tag names.
- Uses the **`trigram` tokenizer** (built into modern SQLite 3) so Korean compound words and substrings (e.g., searching `해킹` finds `#금융권해킹`, searching `복원력` finds `사이버복원력법`) match cleanly without requiring external Korean morphological analyzers; for 1–2 character queries, fall back to a parameterized `LIKE` filter on the same columns.

#### `crawl_runs` (Operational Audit Log)
- Tracks `started_at`, `finished_at`, `source_id`, `discovered_count`, `extracted_count`, `summarized_count`, `filtered_count`, `failed_count`, and `error_summary`.

### 5.3 Article Processing State Machine

```mermaid
stateDiagram-v2
    [*] --> discovered
    discovered --> resolved: URL decoded / direct URL
    discovered --> failed: Resolver error
    resolved --> extracted: Text >= min_chars
    resolved --> paywalled: 401/402/403 or thin text
    resolved --> failed: Timeout / 404 / 5xx
    extracted --> summarized: LLM enabled & is_relevant = true
    extracted --> filtered_out: LLM enabled & is_relevant = false
    extracted --> failed: LLM error (retryable)
```

Transient `failed` items are retried automatically (capped at `retry_count < 3`) on subsequent cycles without re-fetching already `summarized` or `filtered_out` items. Items left in `extracted` when `[llm].enabled = false` are automatically picked up on the next cycle once `[llm].enabled = true`.

---

## 6. Web UI & UX Design (Korean UI)

### 6.1 Page Layout (Modeled on `http://161.33.45.195:8080/`)

```text
+---------------------------------------------------------------------------------+
| [=] 사이버회복력 정보                           [기사 검색 (기업, 키워드)... ×] ☀ 🌙 |
+-----------------------+---------------------------------------------------------+
| 사이드 패널 (토글)    | [ 새 기사 N건이 추가되었습니다 ] (자동 삽입 / 강조 표시)  |
|                       |                                                         |
| 태그 클라우드         | 카테고리 탭: 전체 (142) | 법규 및 전략 (45) | 기술 및 도구 (38) ... |
|  [일간|주간|월간|연간]|                                                         |
|  #EU_CRA  #DORA       | | 2026-12-18 (금)                                       |
|  #공급망보안 #NIS2    | +-----------------------------------------------------+ |
|  #랜섬웨어복구        | | IKEA, 파트너사와 공급망 사이버 회복력 강화 협력  [기업 및 공급망] |
|                       | | 기관: IKEA · 지역: 글로벌 · 표준: ISO 22301         | |
| 수집 기사 수          | | IKEA의 모기업 Ingka Group이 주요 공급망 파트너들과  | |
|  [날짜별|월별|연도별] | | 협력해 제3자 사이버 회복력 기준을 강화하기로 했다.    | |
|  [  막대/선 차트  ]   | | ... (사실 기반 1문단 한국어 요약) ...               | |
|  > 표로 보기          | | 핵심 시사점: 핵심 공급사 대상 공동 복구 훈련 정례화. | |
|                       | | #IKEA #공급망보안 #제3자리스크                      | |
|                       | | Ingka Group · IKEA joins forces with partners... -> | |
|                       | +-----------------------------------------------------+ |
|                       |                                                         |
|                       | | 2026-12-17 (목)                                       |
|                       | +-----------------------------------------------------+ |
|                       | | ...                                                 | |
+-----------------------+---------------------------------------------------------+
| 푸터: Google News 및 RSS 기사를 AI가 한국어로 요약했습니다. 정확한 내용은 원문을 확인하세요.
+---------------------------------------------------------------------------------+
```

### 6.2 Core UI Interactions & `config.toml` Runtime Rules
- **Theme Persistence**: Inline `<head>` script reads `localStorage.theme` (falling back to `prefers-color-scheme`) before first paint to prevent theme flicker.
- **Responsive Drawer**: Side pane is pinned open on desktop (`>= 900px`, state remembered in `localStorage`) and collapses to a slide-over drawer with `Esc`/outside-click dismissal on narrow screens.
- **Tag Cloud Exclusion (`[tagcloud].exclude`)**:
  - Applied dynamically on every `/api/tags` request by re-reading `config.toml` (no restart needed).
  - Matching is **whole-tag, case-insensitive**: `"해킹"` excludes `#해킹` from the Tag Cloud while preserving `#금융권해킹`.
  - Excluded tags **remain visible on article cards** and **remain searchable** when clicked or typed into the search box.
- **Auto-Refresh Without Reload (`[server].refresh_seconds`)**:
  - Value is injected into the rendered page (e.g., `<div id="live" data-latest-id="..." data-refresh="600">`), re-read from `config.toml` on each page load (no restart needed).
  - Rules: `0` disables auto-refresh completely; values `1..4` are raised to `5`.
  - On each tick, `app.js` polls `/api/updates?after_id=<latest_id>&category=<cat>&q=<q>`. When new summarized articles exist, they are fetched as rendered HTML fragments (or JSON) and prepended seamlessly into the matching `<section class="day">` with a brief `.flash` highlight (and side-pane Tag Cloud / Trend Chart redraw), showing new items **without requiring a page reload**.
- **Search & Filtering**:
  - Full-text search (`?q=...`) queries SQLite FTS5 (`trigram`) across Korean headlines, original titles, summaries, takeaways, entities, and hashtags.
  - Clicking any `#해시태그` or Tag Cloud term filters by tag (`?q=...` or `?tag=...`).
  - Category tabs (`?category=...`) display per-category counts and preserve/clear search cleanly via the `×` button.
- **Pagination**: Date- or cursor-based pagination (e.g., 30 articles per page or "이전 기사 더 보기") to keep initial HTML fast.

### 6.3 Routes & API Endpoints

| Method & Path | Response | Purpose |
|---|---|---|
| `GET /` | HTML (SSR) | Main Korean chronological feed (`?category=`, `?q=`, `?tag=`, `?page=`) |
| `GET /articles/{id}` | HTML (SSR) | Article detail view with full metadata, source attribution, and related articles |
| `GET /api/updates?after_id=N&category=all&q=` | JSON | New articles since `after_id` (HTML card snippets + updated counts) for reload-free auto-refresh |
| `GET /api/tags?period=week&category=all` | JSON | Weighted tag list for the Tag Cloud widget (filtered by `[tagcloud].exclude`) |
| `GET /api/trends?unit=day&category=all` | JSON | Time-series article counts for the Volume Trend Chart + accessible table |
| `GET /rss.xml` (Phase 3) | RSS 2.0 XML | Outbound curated Korean Cyber Resilience RSS feed |
| `GET /health` | JSON | Health check (DB connectivity, active LLM provider, last crawl age) |

---

## 7. Technology Stack & Project Structure

### 7.1 Recommended Stack
- **Language**: Python 3.12 (uses stdlib `tomllib` for `config.toml` parsing — no YAML parser needed).
- **Web Framework**: **FastAPI** + **Jinja2** + **Uvicorn** (async-ready, fast SSR, lightweight JSON endpoints).
- **Frontend**: Vanilla CSS (CSS variables for dark/light mode, `"Noto Sans KR"` / system font stack) + Vanilla JS (~250–350 LOC for theme, drawer, tag cloud, SVG trend chart, reload-free auto-refresh). Zero Node build toolchain.
- **Database**: **SQLite 3** (`sqlite3` / `aiosqlite`) at `data/news.db` with WAL mode + FTS5 (`trigram`).
- **Configuration & Secrets**: `tomllib` (stdlib) + `pydantic` + `python-dotenv` (loads `.env` at startup for `ANTHROPIC_API_KEY`).
- **RSS & Extraction**: `feedparser`, `httpx`, `googlenewsdecoder`, `trafilatura`, `beautifulsoup4`.
- **Optional Plan B**: `playwright` (installed as an optional extra only if browser scraping/resolution is enabled).
- **LLM Clients**: `httpx` (for Ollama local REST API) and `anthropic` (for Claude API).

### 7.2 Proposed Directory Structure

```text
resiliencenews/
├── design/
│   └── DESIGN_01_OVERALL.md
├── config.toml                   # Active runtime configuration (gitignored or customized)
├── config.example.toml           # Committed template matching config.toml schema
├── .env                          # Secrets (ANTHROPIC_API_KEY, gitignored)
├── .env.example
├── app/
│   ├── __init__.py
│   ├── config.py                 # TOML loader (mtime-cached hot reload) + validation + .env startup load
│   ├── db/
│   │   ├── schema.sql            # Tables, indexes, FTS5 trigram virtual table & triggers
│   │   ├── database.py           # Connection management / WAL init / migrations
│   │   └── repository.py         # CRUD, FTS search, tag cloud (with exclude), trend & incremental queries
│   ├── ingestion/
│   │   ├── base.py               # SourceCollector protocol & DiscoveredItem model
│   │   ├── google_news_rss.py    # Plan A1: Google News Search RSS collector
│   │   ├── direct_rss.py         # Plan A2: Standard RSS/Atom collector + optional keyword pre-filter
│   │   ├── playwright_scraper.py # Plan B: Optional headless browser fallback
│   │   ├── url_resolver.py       # Google News redirect decoder + URL normalizer
│   │   ├── extractor.py          # SSRF-safe HTTP fetcher + Trafilatura + source_lang detector
│   │   └── pipeline.py           # collect -> filter(max_age/max_per_run) -> resolve -> extract -> summarize
│   ├── llm/
│   │   ├── base.py               # LLMProvider protocol & ArticleSummary Pydantic schema
│   │   ├── prompts.py            # Versioned Korean summarization/translation prompt templates
│   │   ├── local_ollama.py       # Local Ollama client (model / foreign_model, num_ctx, think, timeout)
│   │   ├── claude.py             # Anthropic Claude client (claude_model, think_level)
│   │   └── factory.py            # Instantiates provider from freshly loaded [llm] config
│   ├── web/
│   │   ├── main.py               # FastAPI app, Korean SSR routes, JSON APIs
│   │   ├── templates/
│   │   │   ├── base.html         # Header, theme init, drawer shell, footer
│   │   │   ├── index.html        # Category tabs, daily grouped article cards
│   │   │   ├── _card.html        # Reusable card partial (SSR + reload-free auto-refresh)
│   │   │   └── detail.html       # Article detail page
│   │   └── static/
│   │       ├── style.css         # Light/dark variables, responsive layout
│   │       └── app.js            # Theme, drawer, tag cloud, trend SVG, reload-free auto-refresh
│   └── worker.py                 # CLI: run-once, daemon, re-summarize
├── data/
│   └── news.db                   # SQLite database (gitignored)
├── tests/
│   ├── test_config.py
│   ├── test_url_resolver.py
│   ├── test_extractor.py
│   ├── test_llm_providers.py
│   ├── test_repository.py
│   └── test_web.py
├── pyproject.toml
└── README.md
```

---

## 8. Configuration, Operations & Security

### 8.1 Configuration Schema (`config.toml` + `.env`)

All operational settings live in a single `config.toml`; API keys live in `.env` (loaded once at startup via `python-dotenv`).

```toml
[server]
host = "0.0.0.0"
port = 8081
site_title = "사이버회복력 정보"
# How often (seconds) an open list page checks for new items and shows them without a reload.
# 0 turns auto-refresh off; values below 5 are raised to 5. Applies on the next page load.
refresh_seconds = 600

[llm]
enabled = true
# Which LLM writes the extractions and summaries (applies on the next collection cycle, no restart):
#   "local"  - Ollama at `endpoint` with `model` / `foreign_model` below
#   "claude" - Anthropic API; key from ANTHROPIC_API_KEY (.env is loaded at startup); uses `claude_model` for all articles
provider = "local"
#provider = "claude"
claude_model = "claude-sonnet-5-5"
think_level = "low"

# --- local (Ollama) settings ---
endpoint = "127.0.0.1:11434"
model = "solar:10.7b"
foreign_model = "gemma4:31b"
timeout_seconds = 180
num_ctx = 8192
think = false

[collector]
interval_minutes = 30
max_articles_per_run = 30   # per source, newest first
max_age_days = 60           # ignore older feed items
database = "data/news.db"

[tagcloud]
# Tags left out of the tag cloud because they are too common to be informative. Whole tags only, case-insensitive:
# "해킹" removes the tag #해킹 but keeps #금융권해킹. Applies on the next page load (no restart).
# Tags are still shown on the cards and stay searchable.
exclude = ["공격", "해킹", "사이버", "해커", "보안", "유출", "개인정보", "감염", "사이버회복력", "사이버복원력", "회복력", "복원력"]

[[sources]]
name = "Google News"
url = "https://news.google.com/rss/search?q=%22cyber+resilience%22&hl=en-US&gl=US&ceid=US:en"
enabled = true
```

`.env` (secrets only):
```env
ANTHROPIC_API_KEY=sk-ant-...
```

#### Config Reload Behavior Matrix

| Setting | When Changes Take Effect | Notes |
|---|---|---|
| `[server].host`, `[server].port` | Server restart | Bound when Uvicorn starts |
| `[collector].database` | Process restart | DB file path opened at startup |
| `.env` (`ANTHROPIC_API_KEY`) | Process restart | Loaded into environment at startup |
| `[server].site_title`, `[server].refresh_seconds` | **Next page load** (no restart) | Clamps `0 < refresh_seconds < 5` to `5` |
| `[tagcloud].exclude` | **Next page load / API call** (no restart) | Case-insensitive whole-tag match |
| `[llm].*` (`enabled`, `provider`, models, params) | **Next collection cycle** (no restart) | Re-read at start of each collector run |
| `[collector].interval_minutes`, `max_articles_per_run`, `max_age_days`, `[[sources]]` | **Next collection cycle** (no restart) | Syncs `sources` table and updates sleep interval |

The config loader checks `config.toml`'s file modification time (`os.stat().st_mtime_ns`) so unchanged reads are served from memory with negligible overhead while edits are picked up immediately on the next request or cycle. If a syntax error occurs during a live edit, the loader logs a clear error and falls back to the last valid configuration rather than crashing the server.

### 8.2 Scheduling & Resource Budgeting
- **Cadence**: Default `[collector].interval_minutes = 30` (re-checked after each cycle).
- **Per-Source Cap & Age Cutoff**: Each cycle ignores items older than `max_age_days = 60` and caps processing at `max_articles_per_run = 30` per source (newest first), keeping local Ollama GPU/CPU load and Claude API costs predictable.
- **Process Supervision**: Run via `systemd` (or `docker compose`):
  - Web server: `uvicorn app.web.main:app --host <server.host> --port <server.port>` (default `0.0.0.0:8081`) — or a single launcher `python -m app` that reads `[server].host`/`port` directly from `config.toml`.
  - Collector worker: `python -m app.worker daemon` (or `systemd` timer running `python -m app.worker run-once` every 30 min).

### 8.3 Security & Reliability Safeguards
- **XSS Prevention**: Rely on Jinja2 auto-escaping everywhere; validate that `canonical_url` begins strictly with `http://` or `https://` before rendering `<a href>`.
- **SSRF Protection**: Before fetching any discovered URL, resolve DNS and reject private, loopback, multicast, and link-local IP ranges; re-check after redirects.
- **Secrets Hygiene**: Keep `ANTHROPIC_API_KEY` solely in `.env` (gitignored); never log authorization headers or keys.
- **Backup**: SQLite Online Backup API (`sqlite3 data/news.db ".backup data/news.backup.db"`) snapshots the database daily with zero downtime.

---

## 9. Phased Implementation Roadmap

### Phase 1 — Core MVP (End-to-End Working Pipeline & Korean Feed)
- Set up project scaffolding (`pyproject.toml`, `config.example.toml`, `.env.example`, hot-reloading `app/config.py` using `tomllib`, SQLite `data/news.db` schema + FTS5 `trigram`).
- Implement **Plan A1** (`google_news_rss.py` + `url_resolver.py` + `extractor.py` with `source_lang` detection + `max_age_days` / newest-first `max_articles_per_run` capping).
- Implement `LLMProvider` abstraction with **`local` (Ollama)** (dual-model `model` / `foreign_model`, `num_ctx`, `think`, `timeout_seconds`) and **`claude` (Anthropic)** (`claude_model`, `think_level`), plus Korean structured JSON prompt (`v1`).
- Implement `worker.py` (`run-once` & `daemon`) and Korean FastAPI + Jinja2 daily feed (`사이버회복력 정보` on port `8081`) with category badges, Korean summaries, hashtags, and original source links.
- Add unit tests for `config.toml` hot reload & clamping, URL normalization, repository CRUD/FTS, and mocked `local`/`claude` LLM providers.

### Phase 2 — Reference UI Parity & Extended Feeds
- Build the complete reference UX:
  - Light/dark theme switcher, sticky header, search bar with clear (`×`) button.
  - Collapsible side pane with **태그 클라우드** (일간/주간/월간/연간, honoring `[tagcloud].exclude`) and **수집 기사 수** trend chart (날짜별/월별/연도별 SVG + 표로 보기).
  - Category tabs with live counts and reload-free auto-refresh (`[server].refresh_seconds` + `/api/updates`).
  - Article detail page (`/articles/{id}`).
- Add **Plan A2** support for additional direct RSS feeds in `[[sources]]` (with optional `keywords` pre-filter).
- Add `systemd` / Docker deployment files and operational logging (`crawl_runs`).

### Phase 3 — Resilience & Advanced Features (Optional)
- Add **Plan B** (`playwright_scraper.py`) as an optional fallback collector/resolver.
- Implement multi-source **story clustering** (merging duplicate coverage into a single card with "관련 기사" links).
- Add **태그 간 관계 그래프** view (analogous to the reference site's `?section=graph`).
- Expose an outbound `/rss.xml` feed of summarized cyber resilience articles.

---

## 10. Open Decisions Before Phase 1 Implementation

With language (Korean UI & summaries), configuration (`config.toml` + `.env`), server port (`8081`), database path (`data/news.db`), and LLM providers (`local` Ollama & `claude`) now decided, only a few small details remain to confirm before Phase 1 coding:

1. **Category Tabs**: Should we use the 6 Korean categories listed in §4.3 (`법규 및 전략`, `기술 및 도구`, `사고 및 복구`, `기업 및 공급망`, `연구 및 동향`, `기타`), or a simpler 3–4 tab set (e.g., `법규 및 전략`, `기술 및 도구`, `사고 및 복구`, `기타`)?
2. **Paywalled Articles**: When an article from Google News is behind a paywall (e.g., WSJ, Boston Globe), should the pipeline **skip it** (default) or **display a headline-only link**?
3. **Worker Process Model**: Prefer running the collector as a **separate process / CLI** (`python -m app.worker daemon`) or as an **in-process background task** started automatically with the FastAPI web server (single command to start everything)?
4. **Initial `[[sources]]`**: Start with just the single `Google News` entry from your `config.toml`, or also include pre-configured (commented-out or enabled) direct RSS feeds (e.g., CISA, ENISA, BleepingComputer, 보안뉴스)?

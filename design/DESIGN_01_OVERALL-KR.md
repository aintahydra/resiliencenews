# 전체 설계서: 사이버 복원력 뉴스 애그리게이터 (`resiliencenews`)

- **문서 ID**: `DESIGN_01_OVERALL-KR`
- **상태**: 초안 (Draft)
- **작성일**: 2026-12-17
- **참고 UI**: `http://161.33.45.195:8080/`
- **영문 원본**: [`DESIGN_01_OVERALL.md`](./DESIGN_01_OVERALL.md)

---

## 1. 개요 및 목표

### 1.1 목적
`http://161.33.45.195:8080/`을 모델로 하여 **사이버 복원력(Cyber Resilience)** 관련 뉴스 기사를 지속적으로 수집·추출·요약하고, 한눈에 읽기 쉬운 일별 피드 형태로 제공하는 경량 자체 호스팅(Self-hosted) 웹 애플리케이션을 구축한다.

각 기사는 원문 사이트에서 본문을 추출한 뒤, 설정 가능한 LLM 백엔드—**Ollama 기반 로컬 모델** 또는 **외부 LLM API(Claude, OpenAI, OpenAI 호환 엔드포인트)**—를 통해 간결한 **한 문단 요약**(및 카테고리, 구조화 메타데이터, 핵심 시사점, 해시태그)으로 정제하여 제공한다.

### 1.2 참고 사이트 UX 분석 (`http://161.33.45.195:8080/`)
참고 사이트를 분석한 결과, 무거운 SPA 프레임워크 없이 빠르고 콘텐츠 중심적인 서버 사이드 렌더링(SSR) 아키텍처로 구성되어 있다.

| 참고 사이트 기능 | 관찰된 동작 | `resiliencenews` 적용 계획 |
|---|---|---|
| **고정 상단 헤더 (Sticky Header)** | 브랜드 링크, 건수 배지가 포함된 섹션 내비게이션, 지우기(`×`) 버튼이 있는 전체 검색, 라이트/다크 테마 전환, 사이드 패널 토글 | 사이버 복원력 브랜딩을 적용하여 동일한 깔끔한 헤더 구조 유지 |
| **접이식 사이드 패널** | 태그 클라우드(일간/주간/월간/연간) + 수집 기사 수 추이 차트(날짜별/월별/연도별 + 접근성 표 보기) | 경량 JSON API와 연동되는 두 위젯 모두 구현 |
| **카테고리 탭** | 항목 건수가 표시되는 가로 필터 탭(`전체` 및 도메인별 하위 분류) | 사이버 복원력 도메인에 맞게 재구성(예: `전체`, `규제·정책`, `전략·프레임워크`, `사고·복구`, `기업·공급망`, `기술·도구`, `연구·리포트`) |
| **날짜별 연대기 피드** | `YYYY-MM-DD (요일)` 헤딩 아래 카드 나열; 제목, 카테고리 배지, `<dl>` 메타데이터, 1문단 AI 요약, `#해시태그`, 원문 매체 링크 | 동일한 카드 레이아웃 유지; 선택적 1줄 **핵심 시사점(Takeaway)** 강조 추가 |
| **상세 보기** | `/articles/{id}`에서 전체 메타데이터 및 복수 매체의 관련 기사 링크 표시 | 단일 기사 및 클러스터링된 다중 출처 상세 페이지 지원 |
| **실시간 갱신 배너** | 주기적인 경량 폴링으로 새 기사 감지 시 방해되지 않는 "새 기사 있음" 배너 표시 | 설정 가능한 갱신 주기의 동일 폴링 방식 적용 |
| **테마 및 접근성** | CSS 커스텀 프로퍼티(`data-theme="dark\|light"`), 시맨틱 HTML, `< 900px` 반응형 드로어 | 프레임워크 없는 순수 CSS + 경량 점진적 향상(Progressive Enhancement) JS 유지 |

### 1.3 핵심 설계 목표
1. **신뢰할 수 있는 뉴스 수집**: 별도 HTML 스크래핑 없이 활용 가능한 **Google News 검색 RSS**를 중심으로, 엄선된 직접 RSS 피드와 선택적 브라우저 기반 Plan B 폴백을 결합한다.
2. **LLM 제공자 독립성**: 환경 변수 및 설정 변경만으로 로컬 **Ollama**와 클라우드 API(**Anthropic Claude**, **OpenAI GPT**, **Gemini**, OpenAI 호환 프록시)를 손쉽게 전환할 수 있도록 추상화한다.
3. **사실 기반 고품질 요약**: 관련 없는 노이즈나 홍보성 보도자료를 걸러내고, 유료 장벽(Paywall) 등으로 본문 수집이 불가능한 경우 LLM의 환각(Hallucination)을 원천 차단한다.
4. **낮은 운영 부담**: Python + SQLite(WAL + FTS5) 기반 단일 호스트 배포; 수집 워커와 웹 서버를 분리하여 웹 조회가 항상 즉각 응답하도록 보장한다.

---

## 2. 시스템 아키텍처

시스템은 단일 SQLite 데이터베이스를 공유하는 두 개의 느슨하게 결합된 프로세스로 나뉜다.
1. **수집 및 요약 파이프라인 (백그라운드 워커 / 스케줄 CLI)**: 기사 URL 발견, 리다이렉트 해석, 본문 추출, LLM 요약·분류를 수행하고 구조화된 데이터를 SQLite에 저장한다.
2. **웹 서버 (FastAPI + Jinja2)**: SQLite에서 직접 데이터를 읽어 SSR HTML 페이지와 경량 JSON 엔드포인트(태그 클라우드, 추이 통계, 최신 상태)를 제공한다.

```mermaid
flowchart TD
    subgraph Sources["1. 뉴스 탐색 (Discovery)"]
        A1["Plan A1: Google News 검색 RSS"]
        A2["Plan A2: 보안·공공기관 직접 RSS 피드"]
        B1["Plan B (폴백): Playwright 스크래퍼"]
    end

    subgraph Pipeline["2. 수집 및 요약 워커"]
        D["URL 정규화 및 중복 제거"]
        R["Google News 리다이렉트 해석기"]
        E["기사 수집 및 본문 추출기 (Trafilatura)"]
        L["LLM 요약 및 분류기"]
    end

    subgraph LLM["LLM 제공자 (플러그인 구조)"]
        O["Ollama (로컬 HTTP)"]
        C["Anthropic Claude API"]
        G["OpenAI / 호환 API"]
    end

    subgraph Storage["3. 저장소"]
        DB[("SQLite (WAL + FTS5)")]
    end

    subgraph Web["4. 웹 애플리케이션"]
        API["FastAPI + Jinja2 SSR"]
        UI["브라우저 UI (카드, 검색, 태그 클라우드, 추이)"]
    end

    A1 --> D
    A2 --> D
    B1 -.-> D
    D --> R --> E --> L
    L <--> O
    L <--> C
    L <--> G
    L --> DB
    DB --> API --> UI
```

---

## 3. 뉴스 수집 전략 (Plan A + Plan B)

### 3.1 Plan A1 (기본): Google News 검색 RSS
"사이버 복원력 전용" 외부 RSS 피드는 드물지만, **Google News는 모든 검색 쿼리에 대해 기본 RSS 2.0 피드를 제공**한다. 검색 URL 경로에 `/rss/`만 추가하면 된다.

```text
https://news.google.com/rss/search?q=%22cyber+resilience%22&hl=en-US&gl=US&ceid=US:en
```

이를 통해 브라우저 자동화 없이도 `news.google.com/search` 화면과 동일한 검색 결과를 구조화된 XML(`title`, `link`, `guid`, `pubDate`, `source`)로 안정적으로 받아볼 수 있다.

**권장 다중 쿼리 시드 구성** (`when:7d` 연산자로 최신 기사 집중 수집):
- `"cyber resilience" when:7d`
- `"cyber resiliency" when:7d`
- `"security risk tolerance`

#### 핵심 기술 고려사항: Google News 리다이렉트 URL 해석
Google News RSS의 `<link>` 값은 다음과 같은 형태를 갖는다.
`https://news.google.com/rss/articles/CBMi...`

2024년 중반 이후 이 링크는 언론사로 바로 이동하는 단순 HTTP `302` 리다이렉트를 반환하지 않고, 암호화된 토큰(`AU_yqL...`)이 포함된 `200 OK` HTML 중간 페이지를 반환한 뒤 클라이언트 측에서 Google `batchexecute` RPC로 원문 URL을 해석한다.

따라서 파이프라인에 2단계 전략을 갖춘 전용 **URL 해석기(URL Resolver)**를 둔다.
1. **1단계 (경량·고속)**: `googlenewsdecoder` 라이브러리(또는 HTML의 `data-n-a-sg` / `data-n-a-ts` 토큰을 이용한 Google News `batchexecute` `Fbv4je` 호출)를 사용하여 요청 간 지연/지터(예: 1.5~2초 간격)를 두고 원문 URL을 해석한다.
2. **2단계 (폴백)**: Google 포맷 변경 등으로 1단계가 실패하면 선택적으로 헤드리스 Playwright 브라우저 컨텍스트로 클라이언트 리다이렉트를 따라가 최종 `page.url`을 확보한다.
3. **영구 캐싱**: 한 번 해석된 `canonical_url`은 `source_guid`와 매핑하여 SQLite에 영구 저장함으로써 동일한 Google News 링크를 다시 해석하지 않는다.

### 3.2 Plan A2 (보완): 엄선된 직접 RSS 피드 + 주제 필터
수집 안정성을 높이고 Google News 의존도를 줄이며 공신력 있는 1차 기관 발표를 빠르게 반영하기 위해, 표준 RSS/Atom 피드와 **키워드 사전 필터**(LLM 호출 전 고속 정규식/키워드 검사)를 함께 지원한다.

| 출처 유형 | 예시 피드 | 필터링 규칙 |
|---|---|---|
| **정부·표준 기관** | CISA News & Advisories, ENISA News, NCSC UK, NIST Cybersecurity Insights | 키워드 사전 필터(`resilience`, `recovery`, `continuity`, `CRA`, `DORA`, `NIS2`, `ransomware recovery`, `backup`) + LLM 관련성 판정 |
| **보안 전문 매체** | BleepingComputer, The Record, Dark Reading, SecurityWeek, Help Net Security | 키워드 사전 필터 + LLM 관련성 판정 |
| **벤더·리서치** | 복원력·연속성 전문 블로그 (선택, 사용자 설정) | 홍보성 글 억제를 위해 별도 태그 또는 낮은 가중치 부여 |

모든 피드(Google News RSS 쿼리 및 직접 RSS)는 `config/feeds.yaml`에 선언적으로 관리하여 코드 수정 없이 추가·일시중지·튜닝할 수 있게 한다.

### 3.3 Plan B (폴백): 플러그인 방식 웹 스크래퍼 (`news.google.com/search`)
공통 `SourceCollector` 인터페이스(`collect() -> list[DiscoveredItem]`)를 정의하여, RSS 피드가 제한되거나 부족할 경우 `https://news.google.com/search?q=cyber%20resilience...` 등 비-RSS 페이지를 수집하는 Playwright 기반 수집기를 즉시 끼워 넣을 수 있게 한다. Plan B 역시 동일한 후속 중복 제거·본문 추출·LLM 요약 파이프라인을 재사용한다.

### 3.4 기사 수집, 본문 추출 및 오류 처리
언론사의 `canonical_url`이 확보되면 다음 단계를 수행한다.

1. **HTTP 수집**:
   - `httpx`(비동기, HTTP/2 활성화)를 사용하며 적절한 타임아웃(`connect=10s, read=20s`), 정상적인 `User-Agent`, 리다이렉트 상한(`max_redirects=5`), 도메인별 속도 제한(동일 호스트 최소 2초 간격)을 적용한다.
   - **SSRF 방지**: 연결 전 DNS 해석 IP를 검사하여 루프백, 링크-로컬, RFC1918 사설 대역을 차단한다.
   - RSS 피드 요청 시 `ETag` / `If-Modified-Since` 조건부 GET을 준수한다.
2. **본문 텍스트 추출**:
   - 주 추출기: **`trafilatura`** (뉴스 기사 정확도가 높으며 내비게이션·광고를 제거한 본문, 제목, 저자, 발행일, `<link rel="canonical">`을 추출).
   - 보조 추출기: `trafilatura` 추출 결과가 너무 짧을 경우(`300`자 미만) **`readability-lxml`** + `BeautifulSoup`으로 재시도.
3. **유료 장벽(Paywall), 안티봇 및 실패 처리**:
   - CAPTCHA, 안티봇 챌린지, 유료 장벽은 우회하지 않는다.
   - `401`/`402`/`403`/`429` 응답, CAPTCHA 페이지, 또는 추출 텍스트 `250`자 미만인 경우:
     - `extraction_status = "paywalled"` 또는 `"fetch_failed"`로 상태와 HTTP 코드를 기록한다.
     - 설정 가능한 정책 적용:
       - `skip` (기본값): 본문 확인이 안 된 빈약한 카드는 게시하지 않음.
       - `headline_only`: LLM 추측 요약 대신 "본문 확인 불가(유료/접근 제한)" 안내와 함께 원문 링크만 선택적으로 표시.

### 3.5 중복 제거 및 기사 클러스터링
1. **1단계 — 정확/URL 중복 제거 (수집 및 LLM 호출 전)**:
   - 추적 쿼리 파라미터(`utm_*`, `fbclid`, `gclid`, `oc`, `ref`)를 제거하고 호스트/경로를 정규화한다.
   - 기존 저장된 `source_guid` 및 `canonical_url_hash`와 대조하여 중복을 차단한다.
   - 72시간 내 거의 동일한 정규화 제목(소문자 영숫자 해시)은 신디케이션 중복(예: Yahoo Finance 재배포 기사)으로 간주하여 생략한다.
2. **2단계 — 스토리 클러스터링 (Phase 2/3 확장)**:
   - 동일 사안을 다룬 복수 매체 기사(3일 윈도우 내 TF-IDF/트라이그램 제목 유사도 + 공통 개체명 기반)를 하나의 대표 카드로 묶고 상세 페이지에 "관련 기사" 목록을 표시한다(`http://161.33.45.195:8080/incidents/{id}`와 동일한 패턴).

---

## 4. LLM 요약 및 보강 파이프라인

### 4.1 플러그인형 제공자(Provider) 아키텍처
환경 변수나 `config/settings.yaml` 변경만으로 로컬 Ollama와 클라우드 API를 교체할 수 있도록 최소한의 추상 인터페이스를 정의한다.

```python
class LLMProvider(Protocol):
    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[BaseModel],
    ) -> BaseModel: ...
```

| 제공자 (`LLM_PROVIDER`) | 엔드포인트 / SDK | 구조화 출력 방식 | 권장 모델 | 동시 처리 수 |
|---|---|---|---|---|
| `ollama` | 로컬 HTTP (`http://localhost:11434/api/chat`) | `format: <json_schema>` (Ollama 기본 구조화 출력) | `qwen2.5:14b`, `llama3.1:8b`, `gemma3:12b` | 1–2 |
| `openai` | OpenAI SDK (`OPENAI_API_KEY`, OpenRouter/vLLM용 `OPENAI_BASE_URL` 지원) | `response_format` / Structured Outputs | `gpt-4o-mini`, `gpt-4.1-mini` | 4–5 |
| `anthropic` | Anthropic SDK (`ANTHROPIC_API_KEY`) | Tool-use / JSON 스키마 출력 | `claude-haiku-4-5`, `claude-sonnet-4-5` | 4–5 |
| `gemini` (선택) | Google GenAI SDK (`GEMINI_API_KEY`) | `response_schema` | `gemini-2.5-flash` | 4–5 |

### 4.2 단일 호출 구조화 출력 스키마
기사당 여러 번 LLM을 호출하지 않고, Pydantic으로 검증되는 단일 JSON 응답으로 모든 필드를 한 번에 생성한다.

```json
{
  "is_relevant": true,
  "relevance_reason": "IoT 벤더를 대상으로 한 EU 사이버 복원력법(CRA) 준수 일정을 다룸.",
  "category": "Regulation & Policy",
  "headline": "EU, 사이버 복원력법(CRA) 이행 가이드라인 발표",
  "summary": "기사에 명시된 핵심 사실만을 근거로 누가 무엇을 발표/수행했는지, 사이버 복원력 관점에서 왜 중요한지, 주요 수치나 일정을 3~5문장(약 70~120단어 또는 한국어 200~350자)의 한 문단으로 요약한 텍스트.",
  "takeaway": "EU 시장에 하드웨어·소프트웨어를 공급하는 벤더는 2027년 시행에 앞서 SBOM 및 취약점 보고 절차를 정비해야 한다.",
  "organization": "European Commission / ENISA",
  "sector": "Cross-sector / IoT",
  "region": "EU",
  "frameworks": ["EU CRA", "NIS2"],
  "hashtags": ["CyberResilienceAct", "EU", "SBOM", "Compliance"]
}
```

### 4.3 통제된 카테고리 분류체계
상단 내비게이션 탭(참고 사이트의 분류 탭에 대응)과 1:1 매핑된다.
1. `Regulation & Policy` (규제·정책) — 법령, 규제 의무, 정부 전략 (EU CRA, DORA, NIS2, SEC, 국가 복원력 정책 등).
2. `Strategy & Frameworks` (전략·프레임워크) — 표준, 거버넌스, 아키텍처, NIST/ISO/CISA 가이드 및 플레이북.
3. `Incidents & Recovery` (사고·복구) — 주요 서비스 장애, 운영 영향이 큰 사이버 공격 및 복구 교훈.
4. `Enterprise & Supply Chain` (기업·공급망) — 기업 차원의 복원력 강화 이니셔티브, 제3자·공급망 리스크 관리, 산업 협력.
5. `Tech & Tools` (기술·도구) — 불변 백업, 복구 훈련/카오스 엔지니어링, 복원력 AI 기술 및 제품 동향(순수 홍보성 제외).
6. `Research & Reports` (연구·리포트) — 산업 설문, 벤치마크, 위협·복원력 동향 보고서.

### 4.4 프롬프트 설계 및 품질 가드레일
- **엄격한 사실 근거(Grounding)**: 제공된 기사 본문에 명시된 내용만 사용하도록 지시하고, 날짜·수치·공격자 등을 절대 추측하지 않으며 언급되지 않은 메타데이터는 `null`을 반환하게 한다.
- **노이즈 필터링**: 사이버와 무관한 일반 재난 복구 기사나 실질 내용이 없는 단순 홍보성 글은 `is_relevant: false`로 판정하고 `status = 'filtered_out'`으로 기록하여 재처리를 방지한다.
- **입력 토큰 제어**: 추출된 본문은 문단 경계 기준으로 약 8,000~12,000자(~2,000~3,000 토큰) 이내로 절단하여 로컬 Ollama 추론 속도와 클라우드 API 비용을 안정적으로 유지한다.
- **출력 언어 설정 가능**: `SUMMARY_LANGUAGE` 설정(`en`, `ko` 등)에 따라 `headline`, `summary`, `takeaway`, `hashtags` 언어를 제어하며, 원문 출처 확인을 위해 `original_title`은 그대로 보존한다.
- **프롬프트·모델 이력 관리**: 모든 요약 기사에 `llm_provider`, `llm_model`, `prompt_version`을 함께 저장하여 프롬프트나 모델 개선 시 선택적으로 재요약할 수 있게 한다.
- **검증 및 재시도**: JSON 파싱 오류나 일시적 `429`/`5xx` 오류 시 지수 백오프(Exponential Backoff)로 최대 2회 재시도한다.

---

## 5. 데이터 모델 및 저장소 (SQLite + FTS5)

**WAL(Write-Ahead Logging)** 모드의 SQLite는 백그라운드 워커의 쓰기 작업과 웹 서버의 동시 읽기를 충돌 없이 지원하며, 별도 DB 서버 운영이 필요 없고 **FTS5**를 통해 고속 전문 검색(Full-Text Search)을 제공한다.

### 5.1 개체 관계 개요 (ER 다이어그램)

```mermaid
erDiagram
    sources ||--o{ articles : discovers
    articles ||--o{ article_tags : has
    tags ||--o{ article_tags : labels
    articles ||--o{ article_links : clusters
    crawl_runs ||--o{ sources : tracks
```

### 5.2 핵심 테이블

#### `sources` (설정된 RSS 피드 / 수집기)
| 컬럼 | 타입 | 설명 |
|---|---|---|
| `id` | `INTEGER PK` | 자동 증가 ID |
| `name` | `TEXT UNIQUE` | 식별 가능한 소스 이름 (예: `gnews-cyber-resilience`) |
| `collector_type` | `TEXT` | `google_news_rss` \| `rss` \| `playwright` |
| `url` | `TEXT NOT NULL` | 피드 또는 검색 URL |
| `enabled` | `INTEGER` | 활성화 여부 (`1` 또는 `0`) |
| `etag` / `last_modified` | `TEXT` | HTTP 조건부 GET 헤더 |
| `last_fetched_at` | `TEXT` | ISO-8601 UTC 최근 수집 시각 |

#### `articles` (주요 뉴스 기사)
| 컬럼 | 타입 | 설명 |
|---|---|---|
| `id` | `INTEGER PK` | 자동 증가 ID |
| `source_id` | `INTEGER FK` | 최초 발견 수집기 (`sources.id`) |
| `source_guid` | `TEXT UNIQUE` | RSS `<guid>` 또는 멱등성 보장을 위한 대체 해시 |
| `google_news_url` | `TEXT` | Google News 원본 리다이렉트 URL (해당 시) |
| `canonical_url` | `TEXT` | 해석 및 정규화된 언론사 원문 URL |
| `canonical_url_hash` | `TEXT UNIQUE` | 정규화된 `canonical_url`의 SHA-256 해시 |
| `publisher_name` | `TEXT` | 언론사/발행처 표시명 (예: `Ingka Group`, `BleepingComputer`) |
| `original_title` | `TEXT NOT NULL` | 피드/원문 원본 제목 |
| `published_at` | `TEXT NOT NULL` | ISO-8601 UTC 발행 일시 |
| `published_date` | `TEXT NOT NULL` | 표시 시간대 기준 `YYYY-MM-DD` (일별 그룹핑 인덱스) |
| `discovered_at` | `TEXT NOT NULL` | 최초 발견 시각 |
| `status` | `TEXT NOT NULL` | 파이프라인 처리 상태 (§5.3 참조) |
| `http_status` | `INTEGER` | 마지막 HTTP 응답 코드 |
| `error_message` | `TEXT` | 실패 시 진단 메시지 |
| `raw_text` | `TEXT` | 추출된 정제 본문 (재요약 지원용; 필요 시 보관 기간 정리 가능) |
| `headline` | `TEXT` | LLM이 정제/번역한 표시 제목 |
| `category` | `TEXT` | 통제된 카테고리 분류명 |
| `summary` | `TEXT` | LLM 생성 1문단 요약 |
| `takeaway` | `TEXT` | 선택적 1줄 복원력 시사점 |
| `organization` | `TEXT` | 주요 관련 기관/기업 (nullable) |
| `sector` | `TEXT` | 산업 분야 (nullable) |
| `region` | `TEXT` | 국가/지역 (nullable) |
| `frameworks_json` | `TEXT` | 언급된 표준·법령 JSON 배열 (예: `["DORA", "NIST CSF"]`) |
| `llm_provider` | `TEXT` | 사용된 제공자 (`ollama`, `anthropic`, `openai`) |
| `llm_model` | `TEXT` | 사용된 모델명 (`qwen2.5:14b`, `claude-haiku-4-5` 등) |
| `prompt_version` | `TEXT` | 프롬프트 버전 (예: `v1`) |
| `summarized_at` | `TEXT` | ISO-8601 UTC 요약 완료 시각 |

#### `tags` 및 `article_tags`
- `tags(id INTEGER PK, name TEXT UNIQUE, slug TEXT UNIQUE)`
- `article_tags(article_id INTEGER FK, tag_id INTEGER FK, PRIMARY KEY(article_id, tag_id))`
- 기간별(`day` / `week` / `month` / `year`) 태그 클라우드 집계 및 태그 동시 출현(Co-occurrence) 조회를 고속으로 처리한다.

#### `articles_fts` (SQLite FTS5 가상 테이블)
- `headline`, `original_title`, `summary`, `takeaway`, `organization`, `publisher_name`, 연결된 태그 문자열을 색인하며, SQLite 트리거 또는 트랜잭션 쓰기로 동기화를 유지한다.

#### `crawl_runs` (운영 감사 로그)
- 실행별 `started_at`, `finished_at`, `source_id`, `discovered_count`, `extracted_count`, `summarized_count`, `filtered_count`, `failed_count`, 오류 요약을 기록한다.

### 5.3 기사 처리 상태 머신

```mermaid
stateDiagram-v2
    [*] --> discovered
    discovered --> resolved: URL 해석 완료 / 직접 URL
    discovered --> failed: 해석 오류
    resolved --> extracted: 본문 길이 >= 최소 기준
    resolved --> paywalled: 401/402/403 또는 본문 부족
    resolved --> failed: 타임아웃 / 404 / 5xx
    extracted --> summarized: LLM is_relevant = true
    extracted --> filtered_out: LLM is_relevant = false
    extracted --> failed: LLM 오류 (재시도 가능)
```

일시적인 `failed` 항목은 후속 워커 실행 시 최대 횟수(예: `retry_count < 3`) 내에서 자동 재시도하며, 이미 `summarized` 또는 `filtered_out` 상태인 항목은 다시 수집하지 않는다.

---

## 6. 웹 UI 및 UX 설계

### 6.1 페이지 레이아웃 (`http://161.33.45.195:8080/` 기반)

```text
+---------------------------------------------------------------------------------+
| [=] 사이버 복원력 뉴스      [전체 | 규제·정책 | 전략 | ...]  [검색... ×]  ☀ 🌙  |
+-----------------------+---------------------------------------------------------+
| 사이드 패널 (토글)    | [ 새 기사가 수집되었습니다 (클릭하여 새로고침) ] (숨김) |
|                       |                                                         |
| 태그 클라우드         | 카테고리 탭: 전체 (142) | 규제·정책 (38) | 전략 (41)      |
|  [일간|주간|월간|연간]|                                                         |
|  #DORA  #NIS2         | | 2026-12-17 (목)                                       |
|  #SupplyChain #CRA    | +-----------------------------------------------------+ |
|  #RansomwareRecovery  | | 기사 요약 제목                        [기업·공급망] | |
|                       | | 기관: IKEA · 지역: Global · 표준: ISO 22301         | |
| 수집 기사 수          | | 핵심 배경, 전개 내용, 사이버 복원력 관점의 영향을   | |
|  [날짜별|월별|연도별] | | 한 문단으로 명료하게 정리한 LLM 요약 본문...        | |
|  [  막대/선 차트  ]   | | 핵심 시사점: 실무 관점의 간결한 복원력 포인트.      | |
|  > 표로 보기          | | #SupplyChain #ThirdPartyRisk #IKEA                  | |
|                       | | Ingka Group · 원문 제목 ->                          | |
|                       | +-----------------------------------------------------+ |
|                       |                                                         |
|                       | | 2026-12-16 (수)                                       |
|                       | +-----------------------------------------------------+ |
|                       | | ...                                                 | |
+-----------------------+---------------------------------------------------------+
| 푸터: AI가 원문 기사를 바탕으로 요약했습니다. 정확한 내용은 원문을 확인하세요.  |
+---------------------------------------------------------------------------------+
```

### 6.2 주요 UI 인터랙션
- **테마 유지**: `<head>` 내 인라인 스크립트가 첫 렌더링 전에 `localStorage.theme`(미설정 시 `prefers-color-scheme`)을 적용해 화면 깜빡임(FOUC)을 방지한다.
- **반응형 드로어**: 데스크톱(`>= 900px`)에서는 사이드 패널을 고정 개폐(상태를 `localStorage`에 저장)하고, 모바일/좁은 화면에서는 슬라이드 드로어로 동작하며 바깥 클릭 및 `Esc` 키로 닫을 수 있다.
- **검색 및 필터링**:
  - 전문 검색(`?q=...`)은 SQLite FTS5로 제목, 요약, 기관명, 해시태그를 통합 검색한다.
  - 카드 내 `#해시태그` 또는 태그 클라우드 항목 클릭 시 해당 태그로 즉시 필터링(`?tag=...` 또는 `?q=...`)한다.
  - 카테고리 탭(`?category=...`) 전환 시 검색 상태를 일관되게 유지하거나 지우기(`×`) 버튼으로 초기화한다.
- **페이지네이션**: 초기 로딩 속도를 유지하기 위해 커서 또는 날짜 기반 페이지네이션(예: 페이지당 30건 또는 "이전 날짜 더 보기")을 제공한다.
- **실시간 갱신 알림**: `app.js`가 5~10분마다 `/api/status`를 조회하여 최신 기사 ID·건수에 변화가 있으면 `.new-banner`를 노출해 읽기 흐름을 끊지 않고 새로고침을 안내한다.

### 6.3 라우트 및 API 엔드포인트

| 메서드 및 경로 | 응답 형식 | 용도 |
|---|---|---|
| `GET /` | HTML (SSR) | 메인 연대기 피드 (`?category=`, `?q=`, `?tag=`, `?page=` 지원) |
| `GET /articles/{id}` | HTML (SSR) | 기사 상세 보기 (전체 메타데이터, 원문 출처, 관련 기사) |
| `GET /api/tags?period=week&category=all` | JSON | 태그 클라우드 위젯용 가중치 태그 목록 |
| `GET /api/trends?unit=day&category=all` | JSON | 수집 기사 수 추이 차트 및 표용 시계열 집계 |
| `GET /api/status` | JSON | 최신 기사 ID, 총 건수, 마지막 수집 시각 (실시간 갱신 배너용) |
| `GET /rss.xml` (Phase 3) | RSS 2.0 XML | 요약된 사이버 복원력 기사를 외부로 배포하는 RSS 피드 |
| `GET /health` | JSON | 헬스 체크 (DB 연결 및 최근 수집 경과 시간 확인) |

---

## 7. 기술 스택 및 프로젝트 구조

### 7.1 권장 기술 스택
- **언어**: Python 3.12 (현재 로컬 환경과 일치; RSS, 본문 추출, LLM SDK 생태계가 가장 풍부).
- **웹 프레임워크**: **FastAPI** + **Jinja2** + **Uvicorn** (비동기 지원, 빠른 SSR, 내부 JSON API 관리 용이).
- **프론트엔드**: 순수 CSS(다크/라이트 변수) + 순수 JS(테마, 드로어, 태그 클라우드, SVG 추이 차트, 실시간 폴링 약 200~300줄). 별도 Node 빌드 과정 불필요.
- **데이터베이스**: **SQLite 3** (`sqlite3` / `aiosqlite`) — WAL 모드 + FTS5.
- **RSS 및 추출**: `feedparser`, `httpx`, `googlenewsdecoder`, `trafilatura`, `beautifulsoup4`, `pydantic`.
- **선택적 Plan B**: `playwright` (브라우저 스크래핑/해석을 활성화할 때만 선택 설치).
- **LLM 클라이언트**: `httpx` (Ollama REST API용), `openai`, `anthropic` (필요한 제공자만 선택 또는 함께 설치).
- **스케줄링**: 내장 CLI(`python -m app.worker run-once`)를 **systemd timer**, **cron**, 또는 경량 데몬 모드(`--daemon --interval 60m`)로 실행.

### 7.2 제안 디렉터리 구조

```text
resiliencenews/
├── design/
│   ├── DESIGN_01_OVERALL.md
│   └── DESIGN_01_OVERALL-KR.md
├── config/
│   ├── feeds.yaml                # Google News RSS 쿼리 및 직접 RSS 피드 설정
│   └── settings.example.yaml     # 기본 앱, 추출 및 LLM 설정 예시
├── app/
│   ├── __init__.py
│   ├── config.py                 # Pydantic Settings (YAML + .env 오버라이드)
│   ├── db/
│   │   ├── schema.sql            # 테이블, 인덱스, FTS5 가상 테이블 및 트리거
│   │   ├── database.py           # 연결 관리 / WAL 초기화 / 마이그레이션
│   │   └── repository.py         # CRUD, FTS 검색, 태그 클라우드 및 추이 쿼리
│   ├── ingestion/
│   │   ├── base.py               # SourceCollector 프로토콜 및 DiscoveredItem 모델
│   │   ├── google_news_rss.py    # Plan A1: Google News 검색 RSS 수집기
│   │   ├── direct_rss.py         # Plan A2: 일반 RSS/Atom 수집기 + 키워드 사전 필터
│   │   ├── playwright_scraper.py # Plan B: 선택적 헤드리스 브라우저 폴백
│   │   ├── url_resolver.py       # Google News 리다이렉트 해석 및 URL 정규화
│   │   ├── extractor.py          # SSRF 안전 HTTP 수집기 + Trafilatura 본문 추출
│   │   └── pipeline.py           # collect -> resolve -> extract -> summarize 오케스트레이션
│   ├── llm/
│   │   ├── base.py               # LLMProvider 프로토콜 및 ArticleSummary 스키마
│   │   ├── prompts.py            # 버전 관리되는 시스템/사용자 프롬프트 템플릿
│   │   ├── ollama_provider.py    # 로컬 Ollama HTTP 클라이언트
│   │   ├── openai_provider.py    # OpenAI / OpenAI 호환 클라이언트
│   │   ├── anthropic_provider.py # Anthropic Claude 클라이언트
│   │   └── factory.py            # 설정 기반 LLM 제공자 팩토리
│   ├── web/
│   │   ├── main.py               # FastAPI 앱, SSR 라우트, JSON API
│   │   ├── templates/
│   │   │   ├── base.html         # 헤더, 테마 초기화, 사이드 드로어, 푸터
│   │   │   ├── index.html        # 카테고리 탭, 날짜별 기사 카드 목록
│   │   │   └── detail.html       # 기사 상세 페이지
│   │   └── static/
│   │       ├── style.css         # 라이트/다크 변수, 반응형 스타일
│   │       └── app.js            # 테마, 드로어, 태그 클라우드, 추이 SVG, 폴링
│   └── worker.py                 # CLI: run-once, daemon, re-summarize, backfill
├── data/
│   └── resiliencenews.db         # SQLite 데이터베이스 (gitignore 대상)
├── tests/
│   ├── test_url_resolver.py
│   ├── test_extractor.py
│   ├── test_llm_providers.py
│   ├── test_repository.py
│   └── test_web.py
├── .env.example
├── pyproject.toml
└── README.md
```

---

## 8. 설정, 운영 및 보안

### 8.1 환경 설정 예시 (`.env` + `config/feeds.yaml`)
```env
# 웹 서버
APP_HOST=0.0.0.0
APP_PORT=8080
DISPLAY_TIMEZONE=Asia/Seoul
SUMMARY_LANGUAGE=ko

# 데이터베이스
DATABASE_PATH=./data/resiliencenews.db

# LLM 제공자: ollama | openai | anthropic
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen2.5:14b

# 클라우드 API 설정 (LLM_PROVIDER=openai 또는 anthropic 사용 시)
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
ANTHROPIC_API_KEY=
ANTHROPIC_MODEL=claude-haiku-4-5

# 수집 제어
FETCH_INTERVAL_MINUTES=60
MAX_ARTICLES_PER_RUN=30
PAYWALL_POLICY=skip
```

### 8.2 스케줄링 및 리소스 제어
- **수집 주기**: 기본 **60분 간격**(설정 가능). 사이버 복원력 뉴스는 초 단위 속보보다는 꾸준한 동향 성격이 강하므로, 시간 단위 수집이 신선도·원본 서버 예의·LLM 비용 면에서 균형이 좋다.
- **실행당 처리 상한**: `MAX_ARTICLES_PER_RUN`(예: 30건)을 두어 초기 기동이나 기사 급증 시 로컬 Ollama 부하나 클라우드 API 비용 급증을 방지한다.
- **프로세스 관리**: `systemd` 또는 `docker compose`로 두 경량 서비스를 분리 운영한다.
  - `resiliencenews-web.service` (`uvicorn app.web.main:app --host 0.0.0.0 --port 8080`)
  - `resiliencenews-worker.timer` (매시간 `python -m app.worker run-once`)

### 8.3 보안 및 신뢰성 안전장치
- **XSS 방지**: Jinja2 자동 이스케이핑을 전면 사용하고, `<a href>` 렌더링 전 `canonical_url`이 반드시 `http://` 또는 `https://`로 시작하는지 검증한다.
- **SSRF 방지**: 외부 URL 요청 전 DNS를 해석해 사설/루프백/멀티캐스트/링크-로컬 IP 대역을 차단하고 리다이렉트 후에도 재검증한다.
- **시크릿 관리**: API 키는 gitignore된 `.env`에만 보관하며, 로그에 인증 헤더나 키가 출력되지 않도록 한다.
- **백업**: SQLite Online Backup API(`sqlite3 .backup`)로 무중단 일일 스냅샷 백업을 수행할 수 있다.

---

## 9. 단계별 구현 로드맵

### Phase 1 — 핵심 MVP (수집~요약~웹 출력 종단간 동작)
- 프로젝트 골격 구성 (`pyproject.toml`, 설정 로더, SQLite 스키마 + FTS5).
- **Plan A1** 구현 (`google_news_rss.py` + `url_resolver.py` + `extractor.py`).
- **Ollama**, **OpenAI**, **Anthropic** 지원 `LLMProvider` 추상화 및 구조화 JSON 프롬프트(`v1`) 구현.
- `worker.py`(`run-once` CLI) 및 기본 FastAPI + Jinja2 일별 피드(`/`) 구현(카테고리 배지, 1문단 요약, 해시태그, 원문 링크).
- URL 정규화, DB CRUD/FTS, 모킹된 LLM 응답 파싱 단위 테스트 작성.

### Phase 2 — 참고 UI 완성 및 하이브리드 피드 확장
- 참고 사이트 수준의 전체 UX 구현:
  - 라이트/다크 테마 전환, 고정 헤더, 지우기(`×`) 버튼 포함 검색창.
  - 접이식 사이드 패널: **태그 클라우드**(일간/주간/월간/연간) 및 **수집 기사 수 추이 차트**(날짜별/월별/연도별 SVG + 표).
  - 건수 포함 카테고리 탭 및 실시간 갱신 폴링 배너.
  - 기사 상세 페이지(`/articles/{id}`).
- **Plan A2**(엄선된 직접 RSS 피드 + 키워드 사전 필터) 추가.
- `systemd` / Docker 배포 파일 및 수집 실행 로그(`crawl_runs`) 정비.

### Phase 3 — 확장성 및 고도화 기능 (선택)
- **Plan B**(`playwright_scraper.py`) 선택적 폴백 수집기/해석기 추가.
- 다중 매체 **스토리 클러스터링**(동일 사안 기사를 하나의 카드로 묶고 "관련 기사" 링크 제공).
- **태그 간 관계 그래프** 뷰 추가(참고 사이트의 `?section=graph` 대응).
- 요약된 사이버 복원력 기사를 외부 RSS 리더로 구독할 수 있는 `/rss.xml` 엔드포인트 제공.

---

## 10. Phase 1 구현 전 확인 사항

구현을 시작하기 전에 다음 항목에 대한 선호를 확인해 주시면 반영하겠습니다.
1. **UI 및 요약 언어**: 웹 UI와 LLM 요약을 **한국어**(참고 사이트와 동일)로 할지, **영어**(미국 Google News 피드 기준)로 할지, 아니면 설정으로 전환 가능하게(기본값 지정) 할까요?
2. **기본 LLM 백엔드**: Phase 1 테스트 시 로컬 **Ollama**(사용할 모델명 포함), **Claude**, **OpenAI** 중 어떤 제공자를 우선 기본값으로 설정할까요?
3. **유료 기사(Paywall) 처리**: Google News에서 발견된 기사가 유료 장벽 뒤에 있을 때 **건너뛰기(기본)**로 할지, **제목·원문 링크만 표시**할까요?
4. **카테고리 분류**: 제안한 6개 카테고리(`규제·정책`, `전략·프레임워크`, `사고·복구`, `기업·공급망`, `기술·도구`, `연구·리포트`)가 원하시는 분류 방향과 맞을까요?

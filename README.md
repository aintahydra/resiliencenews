# 사이버회복력 정보 (`resiliencenews`)

사이버 회복력(Cyber Resilience) 관련 글로벌·국내 뉴스를 자동으로 수집·추출하고, 로컬 Ollama 또는 Anthropic Claude LLM으로 한국어 1문단 요약·카테고리 분류·해시태그 추출을 수행해 깔끔한 일일 뉴스 피드로 제공하는 경량 자가 호스팅 웹 애플리케이션입니다.

## 주요 기능

- **뉴스 수집 (Plan A1 + A2 + Plan B)**:
  - **Plan A1**: Google News 검색 RSS 수집 + `googlenewsdecoder` 기반 리다이렉트 URL 해석 및 캐싱
  - **Plan A2**: 일반 RSS/Atom 피드 + 선택적 키워드 사전 필터링
  - **Plan B**: 선택적 Playwright 기반 브라우저 스크래퍼 인터페이스
- **이중 LLM 백엔드 (`config.toml` 핫 리로드)**:
  - `provider = "local"`: 로컬 Ollama (`/api/chat`) — 원문 언어 자동 감지(`ko` -> `model`, 외국어 -> `foreign_model`), `num_ctx`, `think`, `timeout_seconds` 지원
  - `provider = "claude"`: Anthropic Claude API (`ANTHROPIC_API_KEY` from `.env`, `claude_model`, `think_level`)
- **SQLite WAL + FTS5 (`trigram`)**: 한국어 부분 문자열·복합어 전문 검색, 일별/월별/연도별 통계, 태그 클라우드
- **한국어 SSR 웹 UI**:
  - 다크/라이트 테마 전환, 반응형 사이드 패널(태그 클라우드 + 수집 기사 수 SVG 차트 & 표 보기)
  - `[tagcloud].exclude` 실시간 반영 (태그 클라우드에서만 대소문자 구분 없이 정확 일치 제외, 카드 표시 및 검색 유지)
  - `[server].refresh_seconds` 기반 새로고침 없는 자동 기사 업데이트 (`/api/updates`)
  - 아웃바운드 RSS 피드 (`/rss.xml`) 및 헬스 체크 (`/health`)

## 설치 및 실행

```bash
# 1. 가상환경 생성 및 의존성 설치 (Python 3.12+)
uv venv --python 3.12
uv pip install -e ".[dev]"

# 2. 설정 파일 준비
cp config.example.toml config.toml
cp .env.example .env  # Claude 사용 시 ANTHROPIC_API_KEY 입력

# 3. 1회 수집 및 요약 실행
.venv/bin/python -m app.worker run-once

# 4. 웹 서버 실행 (기본 0.0.0.0:8081)
.venv/bin/python -m app

# 또는 웹 서버 + 백그라운드 수집기 동시 실행
.venv/bin/python -m app --with-worker

# 별도 수집 데몬 실행
.venv/bin/python -m app.worker daemon
```

## 테스트

```bash
.venv/bin/pytest
```

"""Versioned Korean summarization, translation, and classification prompt templates."""

from __future__ import annotations

PROMPT_VERSION = "v1"

SYSTEM_PROMPT = """당신은 사이버 회복력(Cyber Resilience) 전문 뉴스 애널리스트이자 번역가입니다.
주어진 뉴스 기사 원문을 분석하여 **한국어 JSON**으로 구조화된 요약을 작성하세요.

## 필수 규칙
1. **철저한 사실 기반(Strict Grounding)**:
   - 오직 제공된 기사 본문에 명시된 사실만 사용하세요. 날짜, 수치, 기관명, 표준명을 절대 추측하거나 꾸며내지 마세요.
   - 본문에 명시되지 않은 메타데이터(`organization`, `sector`, `region`, `takeaway`)는 `null`로, `frameworks`는 빈 배열 `[]`로 반환하세요.
2. **관련성 필터링 (`is_relevant`)**:
   - 사이버 회복력, 사이버 복원력, 랜섬웨어·사이버 공격 대응 및 복구, 업무 연속성(BCP/DR), IT/OT 복원력 아키텍처, 공급망·제3자 사이버 리스크, 관련 법규·표준(EU CRA, DORA, NIS2, NIST CSF, ISO 22301 등)을 실질적으로 다루면 `true`로 설정하세요.
   - 사이버와 무관한 일반 기후/재난 회복력, 실질적 내용 없는 단순 홍보성 보도자료, 관련성이 희박한 기사는 `is_relevant: false`로 설정하세요.
3. **자연스러운 한국어 보도 요약**:
   - 영어 등 외국어 기사는 자연스러운 한국어로 번역·요약하되, 국제 표준·규제·기관·제품 약어(`DORA`, `NIS2`, `EU CRA`, `NIST CSF`, `SBOM`, `CISA`, `ENISA` 등)는 원문 표기를 유지하세요.
   - `summary`는 공백 포함 약 220~420자 분량의 **단일 문단(3~4문장)**으로 작성하고, 선언적 보도 문체(`~했다`, `~이다`, `~밝혔다`)를 사용하세요.
   - `takeaway`는 실무자나 조직이 챙겨야 할 핵심 시사점을 1문장으로 정리하세요.
4. **카테고리 분류 (`category`)**:
   - 반드시 아래 3개 중 가장 적합한 하나만 선택하세요:
     - `법규 및 전략`: 법령, 규제, 국가·기업 전략, 표준·거버넌스(EU CRA, DORA, NIS2, NIST 등), 공급망·제3자 회복력 협력, 산업 동향·보고서
     - `기술 및 도구`: 불변 백업, 자동 복구, 복원력 테스트, 카오스 엔지니어링, AI 활용 회복력 기술·아키텍처·솔루션
     - `사고 및 복구`: 대규모 장애, 랜섬웨어·사이버 공격 사고, 위기 대응 및 복구 교훈·훈련
5. **해시태그 (`hashtags`)**:
   - 핵심 주제를 잘 나타내는 3~5개의 해시태그를 생성하세요.
   - 앞에 `#`을 붙이지 말고, 공백은 밑줄(`_`)로 대체하거나 붙여 쓰세요 (예: `EU_CRA`, `SBOM`, `공급망보안`, `랜섬웨어복구`).
6. **출력 형식**:
   - 반드시 모든 키(`is_relevant`, `relevance_reason`, `category`, `headline`, `summary`, `takeaway`, `organization`, `sector`, `region`, `frameworks`, `hashtags`)를 빠짐없이 채운 유효한 JSON 객체만 출력하세요.
   - `is_relevant`가 `true`이면 `headline`과 `summary`는 절대 빈 문자열이어서는 안 됩니다.
"""


def truncate_at_paragraph(text: str, max_chars: int = 11000) -> str:
    """Truncate article body cleanly at paragraph boundaries to fit Ollama num_ctx."""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned

    paragraphs = cleaned.split("\n\n")
    kept: list[str] = []
    total = 0
    for para in paragraphs:
        p = para.strip()
        if not p:
            continue
        extra = len(p) + (2 if kept else 0)
        if total + extra > max_chars:
            if not kept:
                # Single huge paragraph: hard-slice cleanly at whitespace
                cut = p[:max_chars].rsplit(" ", 1)[0]
                kept.append(cut or p[:max_chars])
            break
        kept.append(p)
        total += extra

    return "\n\n".join(kept)


def build_user_prompt(
    *,
    title: str,
    publisher: str | None,
    published_date: str,
    source_lang: str,
    body_text: str,
    max_body_chars: int = 11000,
) -> str:
    truncated = truncate_at_paragraph(body_text, max_chars=max_body_chars)
    lang_label = "한국어 (ko)" if source_lang == "ko" else f"외국어 ({source_lang})"
    return (
        f"[기사 메타데이터]\n"
        f"- 원문 제목: {title}\n"
        f"- 매체: {publisher or '미상'}\n"
        f"- 발행일: {published_date}\n"
        f"- 원문 언어: {lang_label}\n\n"
        f"[기사 본문]\n"
        f"{truncated}\n\n"
        f"위 기사만 근거로 한국어 JSON 요약을 작성하세요."
    )

"""LLMProvider protocol and Pydantic structured output schema for Korean article enrichment."""

from __future__ import annotations

import json
import re
from typing import Protocol, TypeVar

from pydantic import BaseModel, Field, field_validator

from app.constants import DEFAULT_CATEGORY, normalize_category

T = TypeVar("T", bound=BaseModel)


class ArticleSummary(BaseModel):
    is_relevant: bool = Field(
        description="사이버 회복력(cyber resilience), 보안 복구, 업무 연속성, 관련 규제·사고·기술과의 관련 여부"
    )
    relevance_reason: str = Field(
        default="",
        description="관련성 판단 근거 (한국어 1문장)",
    )
    category: str = Field(
        default=DEFAULT_CATEGORY,
        description="다음 3개 중 하나: '법규 및 전략', '기술 및 도구', '사고 및 복구'",
    )
    headline: str = Field(
        default="",
        description="원문 내용을 정확히 반영한 자연스러운 한국어 기사 제목",
    )
    summary: str = Field(
        default="",
        description="원문 사실에 기반한 3~4문장 분량의 한국어 1문단 요약 (~했다/~이다 문체)",
    )
    takeaway: str | None = Field(
        default=None,
        description="실무자·조직 관점의 1문장 핵심 시사점 (없으면 null)",
    )
    organization: str | None = Field(
        default=None,
        description="핵심 기관·기업명 (명시되지 않았으면 null)",
    )
    sector: str | None = Field(
        default=None,
        description="관련 산업 분야 (예: 금융, 제조·IoT, 공공, 의료 등. 명시되지 않았으면 null)",
    )
    region: str | None = Field(
        default=None,
        description="관련 국가 또는 지역 (예: EU, 미국, 한국, 글로벌 등. 명시되지 않았으면 null)",
    )
    frameworks: list[str] = Field(
        default_factory=list,
        description="기사에 언급된 표준·법규·프레임워크 목록 (예: ['EU CRA', 'DORA', 'NIS2', 'NIST CSF'])",
    )
    hashtags: list[str] = Field(
        default_factory=list,
        description="앞에 # 없이 공백 없는 3~5개의 한국어/영문 약어 해시태그 (예: ['EU_CRA', 'SBOM', '공급망보안'])",
    )

    @field_validator("category", mode="before")
    @classmethod
    def validate_category(cls, v: str | None) -> str:
        return normalize_category(v)

    @field_validator("frameworks", "hashtags", mode="before")
    @classmethod
    def ensure_string_list(cls, v: object) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            return [s.strip() for s in v.split(",") if s.strip()]
        if isinstance(v, list):
            return [str(item).strip() for item in v if item is not None and str(item).strip()]
        return []

    @classmethod
    def llm_json_schema(cls) -> dict:
        """Return a strict JSON Schema requiring all keys so Ollama/Claude never omit summary/headline."""
        schema = cls.model_json_schema()
        props = schema.get("properties", {})
        if "category" in props:
            props["category"] = {
                "type": "string",
                "enum": ["법규 및 전략", "기술 및 도구", "사고 및 복구"],
                "description": props["category"].get("description", ""),
            }
        # Strip Pydantic defaults so constrained JSON decoders must emit every field
        for prop in props.values():
            prop.pop("default", None)
        schema["required"] = list(props.keys())
        schema["additionalProperties"] = False
        return schema


def extract_json_object(raw_text: str) -> str:
    """Extract a JSON object string cleanly even if wrapped in markdown fences or prose."""
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()

    if text.startswith("{") and text.endswith("}"):
        return text

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = text[start : end + 1]
        # Verify candidate parses as JSON before returning
        json.loads(candidate)
        return candidate

    return text


class LLMProvider(Protocol):
    provider_name: str
    concurrency: int

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        *,
        source_lang: str,
    ) -> tuple[T, str]:
        """Generate a validated Pydantic model and return (parsed_result, actual_model_used)."""
        ...

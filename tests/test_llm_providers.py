"""Tests for LocalOllamaProvider (ko/foreign model routing) and ClaudeProvider."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from app.config import LLMConfig
from app.llm.base import ArticleSummary
from app.llm.claude import ClaudeProvider
from app.llm.local_ollama import LocalOllamaProvider
from app.llm.prompts import SYSTEM_PROMPT, truncate_at_paragraph


SAMPLE_SUMMARY_DICT = {
    "is_relevant": True,
    "relevance_reason": "EU 사이버 복원력법 가이드라인 발표 기사.",
    "category": "법규 및 전략",
    "headline": "EU, 사이버 복원력법 제조사 가이드라인 공개",
    "summary": "유럽연합 집행위원회가 사이버 복원력법(CRA) 제조사 가이드라인을 발표했다.",
    "takeaway": "EU 시장 진출 제조사는 SBOM 및 24시간 취약점 보고 체계를 점검해야 한다.",
    "organization": "European Commission",
    "sector": "제조·IoT",
    "region": "EU",
    "frameworks": ["EU CRA", "NIS2"],
    "hashtags": ["EU_CRA", "SBOM", "사이버복원력법"],
}


def test_article_summary_normalizes_korean_and_key_categories():
    s1 = ArticleSummary.model_validate(SAMPLE_SUMMARY_DICT)
    assert s1.category == "policy_strategy"

    s2 = ArticleSummary.model_validate({**SAMPLE_SUMMARY_DICT, "category": "사고 및 복구"})
    assert s2.category == "incident_recovery"

    s3 = ArticleSummary.model_validate({**SAMPLE_SUMMARY_DICT, "category": "tech_tools"})
    assert s3.category == "tech_tools"

    # Legacy/unlisted category falls back cleanly to policy_strategy
    s4 = ArticleSummary.model_validate({**SAMPLE_SUMMARY_DICT, "category": "기타"})
    assert s4.category == "policy_strategy"


def test_llm_json_schema_requires_all_fields_and_category_enum():
    schema = ArticleSummary.llm_json_schema()
    assert set(schema["required"]) == {
        "is_relevant",
        "relevance_reason",
        "category",
        "headline",
        "summary",
        "takeaway",
        "organization",
        "sector",
        "region",
        "frameworks",
        "hashtags",
    }
    assert schema["properties"]["category"]["enum"] == [
        "법규 및 전략",
        "기술 및 도구",
        "사고 및 복구",
    ]
    assert schema["additionalProperties"] is False


def test_truncate_at_paragraph():
    text = ("첫 번째 문단입니다. " * 20).strip() + "\n\n" + ("두 번째 문단입니다. " * 20).strip()
    truncated = truncate_at_paragraph(text, max_chars=250)
    assert len(truncated) <= 250
    assert "두 번째 문단" not in truncated


@pytest.mark.asyncio
async def test_local_ollama_routes_ko_vs_foreign_and_sends_options(monkeypatch):
    cfg = LLMConfig(
        provider="local",
        endpoint="127.0.0.1:11434",
        model="solar:10.7b",
        foreign_model="gemma4:31b",
        timeout_seconds=180,
        num_ctx=8192,
        think=False,
    )
    provider = LocalOllamaProvider(cfg)
    captured_payloads: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json=None):
            captured_payloads.append({"url": url, "json": json})
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={"message": {"content": json_dumps(SAMPLE_SUMMARY_DICT)}},
            )

    def json_dumps(obj):
        return json.dumps(obj, ensure_ascii=False)

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    res_ko, model_ko = await provider.generate_json(
        SYSTEM_PROMPT, "한국어 기사", ArticleSummary, source_lang="ko"
    )
    assert model_ko == "solar:10.7b"
    assert res_ko.category == "policy_strategy"
    assert captured_payloads[0]["url"] == "http://127.0.0.1:11434/api/chat"
    assert captured_payloads[0]["json"]["model"] == "solar:10.7b"
    assert captured_payloads[0]["json"]["think"] is False
    assert captured_payloads[0]["json"]["options"]["num_ctx"] == 8192

    res_en, model_en = await provider.generate_json(
        SYSTEM_PROMPT, "English article", ArticleSummary, source_lang="en"
    )
    assert model_en == "gemma4:31b"
    assert res_en.headline == SAMPLE_SUMMARY_DICT["headline"]
    assert captured_payloads[1]["json"]["model"] == "gemma4:31b"


@pytest.mark.asyncio
async def test_claude_provider_uses_claude_model_and_think_level():
    cfg = LLMConfig(
        provider="claude",
        claude_model="claude-sonnet-5-5",
        think_level="low",
    )
    provider = ClaudeProvider(cfg, api_key="test-key")
    captured_kwargs: list[dict] = []

    async def fake_create(**kwargs):
        captured_kwargs.append(kwargs)
        return SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="tool_use",
                    name="submit_article_summary",
                    input=SAMPLE_SUMMARY_DICT,
                )
            ]
        )

    provider._client = SimpleNamespace(messages=SimpleNamespace(create=fake_create))

    result, model_used = await provider.generate_json(
        SYSTEM_PROMPT, "English article", ArticleSummary, source_lang="en"
    )
    assert model_used == "claude-sonnet-5-5"
    assert result.category == "policy_strategy"
    assert captured_kwargs[0]["model"] == "claude-sonnet-5-5"
    assert captured_kwargs[0]["thinking"] == {"type": "enabled", "budget_tokens": 1024}
    assert captured_kwargs[0]["tool_choice"] == {"type": "auto"}

    # When think_level = off, forced tool_choice is used and thinking omitted
    cfg_off = LLMConfig(provider="claude", claude_model="claude-sonnet-5-5", think_level="off")
    provider_off = ClaudeProvider(cfg_off, api_key="test-key")
    provider_off._client = SimpleNamespace(messages=SimpleNamespace(create=fake_create))

    await provider_off.generate_json(SYSTEM_PROMPT, "한국어 기사", ArticleSummary, source_lang="ko")
    assert "thinking" not in captured_kwargs[1]
    assert captured_kwargs[1]["tool_choice"] == {"type": "tool", "name": "submit_article_summary"}

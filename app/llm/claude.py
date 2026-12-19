"""Anthropic Claude LLM provider using Messages API with configurable think_level."""

from __future__ import annotations

import logging
import os
from typing import Any, TypeVar

from anthropic import AsyncAnthropic
from pydantic import BaseModel

from app.config import LLMConfig
from app.llm.base import extract_json_object

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

THINK_BUDGETS: dict[str, int] = {
    "low": 1024,
    "medium": 2048,
    "high": 4096,
}

DISABLED_THINK_LEVELS = frozenset({"off", "none", "false", "0", ""})


class ClaudeProvider:
    """Calls Anthropic Messages API with claude_model for all articles regardless of source_lang."""

    provider_name = "claude"
    concurrency = 3

    def __init__(self, config: LLMConfig, *, api_key: str | None = None) -> None:
        self.config = config
        self._api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not self._api_key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Add it to .env before using provider = 'claude'."
            )
        self._client = AsyncAnthropic(api_key=self._api_key)

    def _thinking_config(self) -> dict[str, Any] | None:
        level = (self.config.think_level or "off").strip().lower()
        if level in DISABLED_THINK_LEVELS:
            return None
        budget = THINK_BUDGETS.get(level, 1024)
        return {"type": "enabled", "budget_tokens": budget}

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        *,
        source_lang: str,
    ) -> tuple[T, str]:
        model_name = self.config.claude_model
        tool_name = "submit_article_summary"
        json_schema = (
            schema.llm_json_schema()
            if hasattr(schema, "llm_json_schema")
            else schema.model_json_schema()
        )
        tool_def = {
            "name": tool_name,
            "description": "Submit the structured Korean cyber resilience article summary.",
            "input_schema": json_schema,
        }

        thinking = self._thinking_config()
        kwargs: dict[str, Any] = {
            "model": model_name,
            "system": (
                f"{system_prompt}\n\n"
                f"반드시 `{tool_name}` 도구를 호출하여 결과를 반환하세요."
            ),
            "messages": [{"role": "user", "content": user_prompt}],
            "tools": [tool_def],
        }

        if thinking is not None:
            budget = int(thinking["budget_tokens"])
            kwargs["thinking"] = thinking
            kwargs["max_tokens"] = budget + 2048
            # Anthropic API requires tool_choice='auto' when extended thinking is enabled
            kwargs["tool_choice"] = {"type": "auto"}
        else:
            kwargs["max_tokens"] = 2048
            kwargs["temperature"] = 0.2
            kwargs["tool_choice"] = {"type": "tool", "name": tool_name}

        response = await self._client.messages.create(**kwargs)

        # Prefer structured tool_use output
        for block in response.content:
            if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == tool_name:
                parsed = schema.model_validate(block.input)
                return parsed, model_name

        # Fallback: parse JSON from text block if model replied with text
        text_parts = [
            getattr(block, "text", "")
            for block in response.content
            if getattr(block, "type", None) == "text"
        ]
        combined = "\n".join(text_parts).strip()
        if combined:
            json_str = extract_json_object(combined)
            parsed = schema.model_validate_json(json_str)
            return parsed, model_name

        raise ValueError(f"Claude model {model_name} did not return a tool_use or JSON payload")

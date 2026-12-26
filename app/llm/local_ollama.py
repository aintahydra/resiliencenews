"""Local Ollama LLM provider with Korean vs. foreign-language model routing."""

from __future__ import annotations

import logging
from typing import TypeVar

import httpx
from pydantic import BaseModel

from app.config import LLMConfig
from app.llm.base import extract_json_object

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LocalOllamaProvider:
    """Calls Ollama's /api/chat endpoint with structured JSON output and language-based model routing."""

    provider_name = "local"
    concurrency = 1  # Serial execution to avoid VRAM contention

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def select_model(self, source_lang: str) -> str:
        if source_lang == "ko":
            return self.config.model
        return self.config.foreign_model

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        *,
        source_lang: str,
    ) -> tuple[T, str]:
        model_name = self.select_model(source_lang)
        url = f"{self.config.endpoint}/api/chat"
        json_schema = (
            schema.llm_json_schema()
            if hasattr(schema, "llm_json_schema")
            else schema.model_json_schema()
        )
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "think": self.config.think,
            "format": json_schema,
            "options": {
                "num_ctx": self.config.num_ctx,
                "temperature": 0.2,
            },
        }

        timeout = httpx.Timeout(
            connect=15.0,
            read=float(self.config.timeout_seconds),
            write=30.0,
            pool=15.0,
        )
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = ""
        if isinstance(data, dict):
            msg = data.get("message")
            if isinstance(msg, dict):
                content = str(msg.get("content") or "")

        if not content.strip():
            raise ValueError(f"Ollama returned empty content from model {model_name}")

        json_str = extract_json_object(content)
        parsed = schema.model_validate_json(json_str)
        return parsed, model_name

"""Factory for creating LLMProvider instances from freshly loaded [llm] config."""

from __future__ import annotations

from app.config import LLMConfig
from app.llm.base import LLMProvider
from app.llm.claude import ClaudeProvider
from app.llm.local_ollama import LocalOllamaProvider


def create_llm_provider(llm_config: LLMConfig) -> LLMProvider:
    if llm_config.provider == "local":
        return LocalOllamaProvider(llm_config)
    if llm_config.provider == "claude":
        return ClaudeProvider(llm_config)
    raise ValueError(f"Unsupported LLM provider: {llm_config.provider}")

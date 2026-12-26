"""Configuration loader for config.toml (mtime-cached hot reload) and .env secrets."""

from __future__ import annotations

import logging
import os
import threading
import tomllib
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator, model_validator

logger = logging.getLogger(__name__)

# Load .env once at startup (secrets like ANTHROPIC_API_KEY)
load_dotenv(override=False)

DEFAULT_CONFIG_PATH = Path(os.environ.get("RESILIENCENEWS_CONFIG", "config.toml"))


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8081
    site_title: str = "사이버회복력 정보"
    refresh_seconds: int = 600

    @field_validator("refresh_seconds", mode="before")
    @classmethod
    def normalize_refresh_seconds(cls, v: int) -> int:
        val = int(v)
        if val <= 0:
            return 0
        if val < 5:
            return 5
        return val


class LLMConfig(BaseModel):
    enabled: bool = True
    provider: Literal["local", "claude"] = "local"
    claude_model: str = "claude-sonnet-5-5"
    think_level: str = "low"

    # Local Ollama settings
    endpoint: str = "http://127.0.0.1:11434"
    model: str = "solar:10.7b"
    foreign_model: str = "gemma4:31b"
    timeout_seconds: int = 180
    num_ctx: int = 8192
    think: bool = False

    @field_validator("endpoint", mode="before")
    @classmethod
    def normalize_endpoint(cls, v: str) -> str:
        s = str(v).strip().rstrip("/")
        if not s:
            return "http://127.0.0.1:11434"
        if not s.startswith(("http://", "https://")):
            s = f"http://{s}"
        return s

    @field_validator("think_level", mode="before")
    @classmethod
    def normalize_think_level(cls, v: str) -> str:
        return str(v).strip().lower()


class CollectorConfig(BaseModel):
    interval_minutes: int = Field(default=30, ge=1)
    max_articles_per_run: int = Field(default=30, ge=1)
    max_age_days: int = Field(default=60, ge=1)
    database: str = "data/news.db"
    paywall_policy: Literal["skip", "headline_only"] = "skip"


class TagCloudConfig(BaseModel):
    exclude: list[str] = Field(default_factory=list)

    @property
    def exclude_lower(self) -> frozenset[str]:
        return frozenset(tag.strip().lower() for tag in self.exclude if tag and tag.strip())


class SourceConfig(BaseModel):
    name: str
    url: str
    enabled: bool = True
    type: Literal["google_news_rss", "rss", "playwright"] | None = None
    keywords: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def infer_collector_type(self) -> "SourceConfig":
        if self.type is None:
            lowered = self.url.lower()
            if "news.google.com/rss/" in lowered:
                self.type = "google_news_rss"
            else:
                self.type = "rss"
        return self

    @property
    def resolved_type(self) -> str:
        return self.type or "rss"


class AppConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    collector: CollectorConfig = Field(default_factory=CollectorConfig)
    tagcloud: TagCloudConfig = Field(default_factory=TagCloudConfig)
    sources: list[SourceConfig] = Field(default_factory=list)


class ConfigManager:
    """Thread-safe, mtime-cached loader for config.toml with safe fallback on syntax errors."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
        self._lock = threading.Lock()
        self._cached_mtime_ns: int | None = None
        self._cached_config: AppConfig | None = None

    @property
    def path(self) -> Path:
        return self._path

    def set_path(self, path: str | Path) -> None:
        with self._lock:
            self._path = Path(path)
            self._cached_mtime_ns = None
            self._cached_config = None

    def get(self) -> AppConfig:
        with self._lock:
            try:
                stat = self._path.stat()
                mtime_ns = stat.st_mtime_ns
            except FileNotFoundError:
                if self._cached_config is not None:
                    logger.error(
                        "Config file %s not found; keeping last valid configuration.",
                        self._path,
                    )
                    return self._cached_config
                logger.warning("Config file %s not found; using default configuration.", self._path)
                self._cached_config = AppConfig()
                return self._cached_config

            if self._cached_config is not None and self._cached_mtime_ns == mtime_ns:
                return self._cached_config

            try:
                with self._path.open("rb") as f:
                    raw = tomllib.load(f)
                parsed = AppConfig.model_validate(raw)
            except Exception as exc:
                if self._cached_config is not None:
                    logger.error(
                        "Failed to reload %s (%s); keeping last valid configuration.",
                        self._path,
                        exc,
                    )
                    return self._cached_config
                raise RuntimeError(f"Invalid configuration in {self._path}: {exc}") from exc

            self._cached_config = parsed
            self._cached_mtime_ns = mtime_ns
            return parsed


_default_manager = ConfigManager()


def get_config(path: str | Path | None = None) -> AppConfig:
    """Return the latest valid AppConfig, reloading from disk if config.toml changed."""
    if path is not None:
        return ConfigManager(path).get()
    return _default_manager.get()


def configure_default_path(path: str | Path) -> None:
    """Override the default config.toml path (useful for tests or CLI flags)."""
    _default_manager.set_path(path)

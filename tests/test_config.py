"""Tests for config.toml parsing, hot reload, fallback on syntax errors, and clamping."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from app.config import ConfigManager


def test_config_defaults_and_normalizations(tmp_path: Path):
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        """
[server]
host = "0.0.0.0"
port = 8081
site_title = "사이버회복력 정보"
refresh_seconds = 3

[llm]
enabled = true
provider = "local"
endpoint = "127.0.0.1:11434"
model = "solar:10.7b"
foreign_model = "gemma4:31b"
num_ctx = 8192
think = false

[tagcloud]
exclude = ["해킹", "Cyber"]

[[sources]]
name = "Google News"
url = "https://news.google.com/rss/search?q=%22cyber+resilience%22&hl=en-US&gl=US&ceid=US:en"
enabled = true

[[sources]]
name = "CISA"
url = "https://www.cisa.gov/news.xml"
enabled = false
""",
        encoding="utf-8",
    )

    mgr = ConfigManager(cfg_file)
    cfg = mgr.get()
    # Values 1..4 clamped to 5
    assert cfg.server.refresh_seconds == 5
    # Bare endpoint normalized with http://
    assert cfg.llm.endpoint == "http://127.0.0.1:11434"
    assert cfg.llm.think is False
    # Case-insensitive exclude set
    assert cfg.tagcloud.exclude_lower == frozenset({"해킹", "cyber"})
    # Auto-inferred collector types
    assert cfg.sources[0].resolved_type == "google_news_rss"
    assert cfg.sources[1].resolved_type == "rss"


def test_refresh_seconds_zero_disables(tmp_path: Path):
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text("[server]\nrefresh_seconds = 0\n", encoding="utf-8")
    cfg = ConfigManager(cfg_file).get()
    assert cfg.server.refresh_seconds == 0


def test_config_hot_reload_and_invalid_toml_fallback(tmp_path: Path):
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        '[server]\nsite_title = "초기 제목"\nrefresh_seconds = 600\n',
        encoding="utf-8",
    )
    mgr = ConfigManager(cfg_file)
    first = mgr.get()
    assert first.server.site_title == "초기 제목"
    assert first.server.refresh_seconds == 600

    # Modify file with bumped mtime
    cfg_file.write_text(
        '[server]\nsite_title = "변경된 제목"\nrefresh_seconds = 120\n',
        encoding="utf-8",
    )
    stat = cfg_file.stat()
    os.utime(cfg_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    reloaded = mgr.get()
    assert reloaded.server.site_title == "변경된 제목"
    assert reloaded.server.refresh_seconds == 120

    # Write broken TOML -> should log error and keep last valid config without crashing
    cfg_file.write_text("[server\nbroken = !!!", encoding="utf-8")
    stat2 = cfg_file.stat()
    os.utime(cfg_file, ns=(stat2.st_atime_ns, stat2.st_mtime_ns + 2_000_000_000))

    fallback = mgr.get()
    assert fallback.server.site_title == "변경된 제목"
    assert fallback.server.refresh_seconds == 120


def test_invalid_initial_config_raises(tmp_path: Path):
    cfg_file = tmp_path / "bad.toml"
    cfg_file.write_text("[llm\ninvalid", encoding="utf-8")
    with pytest.raises(RuntimeError):
        ConfigManager(cfg_file).get()

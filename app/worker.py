"""CLI worker for news ingestion and LLM summarization: run-once, daemon, resummarize."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from app.config import configure_default_path, get_config
from app.db.database import Database
from app.db.repository import Repository
from app.ingestion.pipeline import IngestionPipeline

logger = logging.getLogger(__name__)


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


async def run_once() -> None:
    cfg = get_config()
    db = Database(cfg.collector.database)
    db.init()
    repo = Repository(db)
    pipeline = IngestionPipeline(repo)
    await pipeline.run_cycle(cfg)


async def run_daemon(stop_event: asyncio.Event | None = None) -> None:
    """Continuously run collection cycles, re-reading config.toml at the start of every cycle."""
    initial_cfg = get_config()
    db = Database(initial_cfg.collector.database)
    db.init()
    repo = Repository(db)
    pipeline = IngestionPipeline(repo)

    local_stop = stop_event or asyncio.Event()
    if stop_event is None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, local_stop.set)
            except NotImplementedError:
                pass

    logger.info("Collector daemon started (database=%s).", initial_cfg.collector.database)
    while not local_stop.is_set():
        cfg = get_config()
        try:
            await pipeline.run_cycle(cfg)
        except Exception:
            logger.exception("Unhandled error during collection cycle; will retry next interval.")

        # Re-read interval_minutes in case config.toml changed during the cycle
        cfg = get_config()
        sleep_seconds = max(60, cfg.collector.interval_minutes * 60)
        logger.info("Sleeping %d minutes until next collection cycle.", cfg.collector.interval_minutes)
        try:
            await asyncio.wait_for(local_stop.wait(), timeout=sleep_seconds)
        except asyncio.TimeoutError:
            pass

    logger.info("Collector daemon stopped cleanly.")


async def run_resummarize(*, article_id: int | None = None, limit: int = 200) -> None:
    cfg = get_config()
    db = Database(cfg.collector.database)
    db.init()
    repo = Repository(db)
    pipeline = IngestionPipeline(repo)
    summary = await pipeline.resummarize(article_id=article_id, limit=limit, config=cfg)
    logger.info(
        "Resummarize finished: summarized=%d filtered=%d failed=%d",
        summary.summarized,
        summary.filtered_out,
        summary.failed,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.worker",
        description="Cyber Resilience News Aggregator worker CLI",
    )
    parser.add_argument("--config", default=None, help="Path to config.toml")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run-once", help="Run a single collection & summarization cycle")
    sub.add_parser("daemon", help="Run continuously on [collector].interval_minutes")

    resum = sub.add_parser("resummarize", help="Re-summarize stored articles using current [llm] config")
    resum.add_argument("--id", type=int, default=None, help="Specific article ID to re-summarize")
    resum.add_argument("--limit", type=int, default=200, help="Max articles to re-summarize (default 200)")

    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    if args.config:
        configure_default_path(args.config)

    if args.command == "run-once":
        asyncio.run(run_once())
    elif args.command == "daemon":
        asyncio.run(run_daemon())
    elif args.command == "resummarize":
        asyncio.run(run_resummarize(article_id=args.id, limit=args.limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())

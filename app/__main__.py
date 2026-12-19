"""Single-command server launcher reading [server].host and [server].port from config.toml."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from contextlib import asynccontextmanager

import uvicorn

from app.config import configure_default_path, get_config
from app.web.main import create_app
from app.worker import run_daemon


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app",
        description="Run the 사이버회복력 정보 web server using config.toml",
    )
    parser.add_argument("--config", default=None, help="Path to config.toml")
    parser.add_argument(
        "--with-worker",
        action="store_true",
        help="Also run the background collector daemon in-process alongside the web server",
    )
    parser.add_argument("--reload", action="store_true", help="Enable Uvicorn auto-reload (dev only)")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if args.config:
        configure_default_path(args.config)

    cfg = get_config()

    if args.reload:
        uvicorn.run(
            "app.web.main:app",
            host=cfg.server.host,
            port=cfg.server.port,
            reload=True,
        )
        return 0

    app = create_app()
    if args.with_worker:
        orig_lifespan = app.router.lifespan_context

        @asynccontextmanager
        async def combined_lifespan(application):
            stop_event = asyncio.Event()
            async with orig_lifespan(application):
                worker_task = asyncio.create_task(run_daemon(stop_event=stop_event))
                try:
                    yield
                finally:
                    stop_event.set()
                    worker_task.cancel()
                    try:
                        await worker_task
                    except asyncio.CancelledError:
                        pass

        app.router.lifespan_context = combined_lifespan

    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

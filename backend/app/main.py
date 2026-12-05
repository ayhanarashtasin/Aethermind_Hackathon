"""Entry point: `python -m backend.app.main [--config config/app.yaml] [--port 8000]`.

Starts the trading engine (PAPER) and the dashboard API in one process. The built React dashboard (frontend/dist) is
served at /, the JSON API at /api.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
import yaml
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import backend.app.strategies  # noqa: F401  (registers strategy plug-ins)
from backend.app.api.routes import router
from backend.app.core.engine import Engine

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
log = logging.getLogger("main")


def load_config(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def create_app(cfg: dict) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = Engine(cfg)
        app.state.engine = engine
        start = asyncio.create_task(engine.start())
        start.add_done_callback(lambda t: t.exception() and log.error("engine start failed: %r", t.exception()))
        try:
            yield
        finally:
            await engine.stop()

    app = FastAPI(title="Strategy Bot", lifespan=lifespan)
    app.state.engine = None
    app.include_router(router)
    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = DIST / path
            return FileResponse(f if path and f.is_file() else DIST / "index.html")
    return app


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config" / "app.yaml"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stdout)
    cfg = load_config(a.config)
    db = Path(cfg.get("database", "data/ledger.sqlite3"))
    cfg["database"] = str(db if db.is_absolute() else ROOT / db)
    uvicorn.run(create_app(cfg), host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()

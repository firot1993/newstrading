"""FastAPI app factory + lifespan."""
from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import Settings
from app.db import connect, init_schema
from app.runner import run_daily
from app.scheduler import install_job
from app.web.routes import make_router


# Load .env at import time so LONGPORT_* / GEMINI_API_KEY become available
# (matches the convention used by the longport SDK and quant projects).
try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv()
except ImportError:
    pass


log = logging.getLogger(__name__)


def _data_dir() -> Path:
    return Path(os.getenv("NEWSTRADING_DATA_DIR", "data"))


def _digests_dir() -> Path:
    return Path(os.getenv("NEWSTRADING_DIGESTS_DIR", "digests"))


def build_app() -> FastAPI:
    data_dir = _data_dir()
    digests_dir = _digests_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    digests_dir.mkdir(parents=True, exist_ok=True)

    db_path = data_dir / "trace.db"
    conn = connect(db_path)
    init_schema(conn)

    templates = Jinja2Templates(directory="templates")
    scheduler = AsyncIOScheduler()

    def _reinstall():
        async def job():
            try:
                await run_daily(
                    conn=conn,
                    digest_date=date.today().isoformat(),
                    digests_dir=digests_dir,
                    trigger="scheduled",
                )
            except Exception:
                log.exception("scheduled run failed")
        install_job(scheduler, Settings(conn), job)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _reinstall()
        scheduler.start()
        try:
            yield
        finally:
            scheduler.shutdown(wait=False)
            conn.close()

    app = FastAPI(lifespan=lifespan)

    if Path("static").exists():
        app.mount("/static", StaticFiles(directory="static"), name="static")

    app.state.conn = conn
    app.state.digests_dir = digests_dir
    app.state.scheduler = scheduler
    app.state.templates = templates

    app.include_router(make_router(
        conn=conn,
        digests_dir=digests_dir,
        templates=templates,
        on_settings_changed=_reinstall,
    ))
    return app


app = build_app()

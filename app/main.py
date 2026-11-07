"""Ponto de entrada do Favo 3D Vigia (FastAPI)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.config import DATA_DIR, ConfigStore
from app.routers import api, pages
from app.services.events import EventLog
from app.services.monitor import Fleet
from app.services.timelapse import Library
from app.services.telegram import API_BASE, TelegramBot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# o httpx registra a URL de cada requisição, e a URL da API do Telegram contém o token do bot
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class RedactTokens(logging.Filter):
    """Esconde tokens de bot do Telegram em qualquer linha de log (inclusive tracebacks)."""

    PATTERN = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if self.PATTERN.search(msg):
            record.msg, record.args = self.PATTERN.sub("<token>", msg), None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self.PATTERN.sub("<token>", record.exc_text)
        return True


for _handler in logging.getLogger().handlers:
    _handler.addFilter(RedactTokens())

STATIC_DIR = Path(__file__).parent / "static"


class Services:
    def __init__(self, data_dir: Path, telegram_api: str = API_BASE, http=None):
        self.store = ConfigStore(data_dir)
        self.events = EventLog(Path(data_dir) / "eventos.db")
        self.fleet = Fleet(self.store, self.events)
        self.library = Library(Path(data_dir) / "timelapse")
        self.bot = TelegramBot(self.store, self.fleet, http=http, api_base=telegram_api, library=self.library)
        self.fleet.listeners.append(self.bot.on_event)


def create_app(data_dir: Path = DATA_DIR, start_background: bool = True,
               telegram_api: str = API_BASE, http=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = Services(data_dir, telegram_api=telegram_api, http=http)
        app.state.svc = svc
        tasks = []
        if start_background:
            await svc.fleet.start()
            tasks = [asyncio.create_task(svc.bot.run(), name="telegram")]
        else:
            await svc.fleet.sync()  # testes: monitores e câmeras sem o laço de consulta
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            await svc.fleet.stop()
            await svc.bot.close()
            svc.events.close()

    app = FastAPI(title="Favo 3D Vigia", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        """Bloqueia POST/PUT/DELETE vindos de outro site aberto no navegador (CSRF na rede local)."""
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
                return JSONResponse({"detail": "origem não permitida"}, status_code=403)
        return await call_next(request)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(api.router)
    app.include_router(pages.router)
    return app


app = create_app()

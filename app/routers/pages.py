"""Páginas HTML (renderizadas no servidor; o JS só atualiza o estado ao vivo)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app import __version__
from app.i18n import STRINGS
from app.ui_strings import UI

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent.parent / "templates")


def _ctx(request: Request, **extra) -> dict:
    lang = request.app.state.svc.store.config.language
    idx = 1 if lang == "en" else 0
    ui = {k: v[idx] for k, v in UI.items()}
    states = {k: v[idx] for k, v in STRINGS.items() if k.startswith(("state.", "by.", "event.", "adj.", "cal.", "tl."))}
    return {
        "request": request,
        "lang": lang,
        "ui": ui,
        "version": __version__,
        "js_strings": json.dumps({**ui, **states}, ensure_ascii=False),
        **extra,
    }


@router.get("/", response_class=HTMLResponse)
async def panel(request: Request):
    if not request.app.state.svc.store.config.setup_done:
        return RedirectResponse("/configurar", status_code=303)
    return templates.TemplateResponse(request, "painel.html", _ctx(request, page="painel"))


@router.get("/timelapses", response_class=HTMLResponse)
async def timelapses(request: Request):
    return templates.TemplateResponse(request, "timelapses.html", _ctx(request, page="timelapses"))


@router.get("/configurar", response_class=HTMLResponse)
async def wizard(request: Request):
    return templates.TemplateResponse(request, "config.html", _ctx(request, page="configurar", wizard=True))


@router.get("/configuracoes", response_class=HTMLResponse)
async def settings(request: Request):
    return templates.TemplateResponse(request, "config.html", _ctx(request, page="configuracoes", wizard=False))

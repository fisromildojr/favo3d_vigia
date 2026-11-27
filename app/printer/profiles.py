"""Perfis de impressora (``profiles.json``): driver, valores padrão e recursos de cada modelo."""
from __future__ import annotations

import json
from functools import cache
from pathlib import Path

PROFILES_FILE = Path(__file__).with_name("profiles.json")
DRIVERS = ("flashforge", "marlin", "moonraker", "bambu")
DEFAULT_PROFILE = "flashforge-ad5x"
DEFAULT_CAPABILITIES = {"light": False, "layers": False, "camera": False}  # camera: câmera própria


@cache
def _load() -> dict[str, dict]:
    data = json.loads(PROFILES_FILE.read_text("utf-8"))
    out = {}
    for p in data["profiles"]:
        if p["driver"] not in DRIVERS:
            raise ValueError(f"perfil {p['id']}: driver desconhecido {p['driver']}")
        out[p["id"]] = p
    return out


def _text(value, lang: str) -> str:
    if isinstance(value, dict):
        return value.get(lang) or value.get("pt-BR") or next(iter(value.values()), "")
    return value or ""


def get(profile_id: str) -> dict | None:
    return _load().get(profile_id)


def driver_of(profile_id: str) -> str:
    p = get(profile_id)
    return p["driver"] if p else "flashforge"


def after_cancel(profile_id: str) -> list[str]:
    """Comandos que o driver Marlin manda depois de um cancelamento concluído."""
    return list((get(profile_id) or {}).get("after_cancel", []))


def adjust(profile_id: str) -> dict[str, dict]:
    """Ajustes durante a impressão que o modelo aceita: ``{tipo: {min, max, step}}``."""
    return {k: dict(v) for k, v in ((get(profile_id) or {}).get("adjust") or {}).items()}


def lan_api(profile_id: str) -> bool:
    """O modelo tem a API HTTP do modo Somente LAN (Flashforge)."""
    return "lan_api" in (get(profile_id) or {})


def lan_required(profile_id: str) -> bool:
    """O modelo só tem a API HTTP (sem o TCP 8899): o modo Somente LAN fica sempre ligado."""
    return bool(((get(profile_id) or {}).get("lan_api") or {}).get("required"))


def lan_adjust(profile_id: str) -> dict[str, dict]:
    """Ajustes extras quando o modo Somente LAN está ligado."""
    extra = ((get(profile_id) or {}).get("lan_api") or {}).get("adjust") or {}
    return {k: dict(v) for k, v in extra.items()}


def calibrate(profile_id: str) -> dict[str, dict]:
    """Calibrações pelo painel: ``{leveling: {...}, pid_nozzle: {default, min, max}, ...}``."""
    return {k: dict(v) for k, v in ((get(profile_id) or {}).get("calibrate") or {}).items()}


def bed_screws(profile_id: str) -> dict | None:
    """Parafusos da mesa (posições, passo, área da malha) para sugerir o ajuste, ou None."""
    cfg = (get(profile_id) or {}).get("bed_screws")
    return dict(cfg) if cfg else None


def capabilities(profile_id: str) -> dict[str, bool]:
    p = get(profile_id) or {}
    return {**DEFAULT_CAPABILITIES, **p.get("capabilities", {})}


def name(profile_id: str, lang: str = "pt-BR") -> str:
    p = get(profile_id)
    return _text(p["name"], lang) if p else profile_id


def public(lang: str) -> list[dict]:
    """Perfis no formato da API (textos já no idioma escolhido)."""
    return [
        {
            "id": p["id"],
            "name": _text(p["name"], lang),
            "driver": p["driver"],
            "defaults": p.get("defaults", {}),
            "capabilities": capabilities(p["id"]),
            "usb_ids": p.get("usb_ids", []),
            "lan_api": "lan_api" in p,
            "lan_required": lan_required(p["id"]),
            "hint": _text(p.get("hint", ""), lang),
        }
        for p in _load().values()
    ]

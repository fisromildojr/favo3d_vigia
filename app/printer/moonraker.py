"""Impressoras com Klipper, pela API HTTP do Moonraker (porta 7125).

O Moonraker é o servidor que o Mainsail e o Fluidd usam. O estado vem de uma consulta aos objetos do
Klipper (``/printer/objects/query``); pausa, retomada e cancelamento têm rotas próprias, e os ajustes
são G-codes mandados por ``/printer/gcode/script``. Moonrakers com login pedem a chave de API no
cabeçalho ``X-Api-Key``. Este módulo não depende de FastAPI nem de banco.

Referência: https://moonraker.readthedocs.io (Printer Administration, File Manager).
"""
from __future__ import annotations

import json
import math
from urllib.parse import quote

import httpx

from app.printer.base import (
    BUSY,
    COMPLETED,
    ERROR,
    PAUSED,
    PRINTING,
    READY,
    UNKNOWN,
    Driver,
    PrinterError,
    PrinterInfo,
    PrinterStatus,
)

DEFAULT_PORT = 7125

OBJECTS = ("webhooks", "print_stats", "virtual_sdcard", "display_status", "extruder", "heater_bed",
           "gcode_move", "fan")

STATES = {
    "standby": READY,
    "printing": PRINTING,
    "paused": PAUSED,
    "complete": COMPLETED,
    "cancelled": READY,   # o monitor vê "ativa → pronta" abaixo de 99 % e avisa o cancelamento
    "error": ERROR,
}
# Klipper fora do ar (webhooks.state / klippy_state)
KLIPPY_STATES = {"startup": BUSY, "shutdown": ERROR, "error": ERROR, "disconnected": ERROR}


def _num(value) -> float | None:
    try:
        return float(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _pct(value) -> int | None:
    v = _num(value)
    return round(v * 100) if v is not None else None


def layer_from_height(z: float | None, meta: dict) -> tuple[int | None, int | None]:
    """Camada e total pela altura do bico, como o Mainsail faz quando o fatiador não informa."""
    lh, first = _num(meta.get("layer_height")), _num(meta.get("first_layer_height"))
    if not lh or lh <= 0 or first is None:
        return None, None
    total = int(_num(meta.get("layer_count")) or 0) or None
    height = _num(meta.get("object_height"))
    if total is None and height:
        total = max(1, math.ceil((height - first) / lh + 1 - 1e-6))
    if z is None:
        return None, total
    layer = max(1, math.ceil((z - first) / lh + 1 - 1e-6))
    return (min(layer, total) if total else layer), total


def parse_status(status: dict, meta: dict | None = None) -> PrinterStatus:
    """Converte a resposta de ``/printer/objects/query`` (o dicionário ``status``)."""
    meta = meta or {}
    hooks = status.get("webhooks") or {}
    klippy = str(hooks.get("state") or "ready").lower()
    ps = status.get("print_stats") or {}
    raw_state = str(ps.get("state") or "").lower()
    st = PrinterStatus(raw={"status": [json.dumps(status, ensure_ascii=False, sort_keys=True)]})
    if klippy != "ready":
        st.state = KLIPPY_STATES.get(klippy, UNKNOWN)
        st.machine_status = f"KLIPPER_{klippy.upper()}"
        return st
    st.state = STATES.get(raw_state, UNKNOWN)
    st.machine_status = raw_state.upper()
    st.file = str(ps.get("filename") or "")

    ext, bed = status.get("extruder") or {}, status.get("heater_bed") or {}
    st.nozzle, st.nozzle_target = _num(ext.get("temperature")), _num(ext.get("target"))
    st.bed, st.bed_target = _num(bed.get("temperature")), _num(bed.get("target"))

    shown = _num((status.get("display_status") or {}).get("progress")) or 0.0
    by_file = _num((status.get("virtual_sdcard") or {}).get("progress")) or 0.0
    if st.active or st.state == COMPLETED:
        st.progress = round((shown if shown > 0 else by_file) * 100, 1)
    if not st.active:
        return st

    info = ps.get("info") or {}
    layer, total = _num(info.get("current_layer")), _num(info.get("total_layer"))
    if total:
        st.layer, st.layer_total = int(layer or 0), int(total)
    else:
        pos = (status.get("gcode_move") or {}).get("gcode_position") or []
        z = _num(pos[2]) if len(pos) > 2 else None
        st.layer, st.layer_total = layer_from_height(z, meta)

    move = status.get("gcode_move") or {}
    st.speed, st.flow = _pct(move.get("speed_factor")), _pct(move.get("extrude_factor"))
    st.fan = _pct((status.get("fan") or {}).get("speed"))
    origin = move.get("homing_origin") or []
    st.z_offset = round(_num(origin[2]) or 0.0, 3) if len(origin) > 2 else None

    st.elapsed = _num(ps.get("print_duration"))
    estimated = _num(meta.get("estimated_time"))
    if estimated and st.elapsed is not None:
        st.remaining = max(0.0, estimated - st.elapsed)
        st.remaining_frozen = st.state == PAUSED
    return st


class MoonrakerClient(Driver):
    def __init__(self, host: str, port: int = DEFAULT_PORT, api_key: str = "", timeout: float = 5.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.host = host
        self.port = port
        headers = {"X-Api-Key": api_key} if api_key else {}
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport, headers=headers)
        self._meta: dict[str, dict] = {}            # dados do arquivo (fatiador), por nome
        self._z_base: tuple[str, float] | None = None  # (arquivo, Z do começo da impressão)
        self._layer: tuple[str, int] | None = None     # maior camada calculada no arquivo atual

    def __repr__(self) -> str:  # nunca mostrar a chave
        return f"MoonrakerClient({self.host}:{self.port})"

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"http://{host}:{self.port}"

    async def _request(self, method: str, path: str, **kw) -> dict:
        if not self.host:
            raise PrinterError("impressora não configurada")
        try:
            r = await self._http.request(method, self.base_url + path, **kw)
        except httpx.TimeoutException as e:
            raise PrinterError(f"o Moonraker ({self.host}:{self.port}) não respondeu a tempo") from e
        except httpx.HTTPError as e:
            raise PrinterError(f"sem conexão com o Moonraker ({self.host}:{self.port})") from e
        if r.status_code in (401, 403):
            raise PrinterError("o Moonraker pediu login: confira a chave de API")
        try:
            data = r.json()
        except ValueError as e:
            raise PrinterError(f"{self.host}:{self.port} não parece um Moonraker (resposta {r.status_code})") from e
        if r.status_code >= 400 or "error" in data:
            err = data.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise _HttpError(r.status_code, msg or f"erro {r.status_code}")
        return data.get("result") if isinstance(data.get("result"), (dict, list, str)) else {}

    async def _metadata(self, filename: str) -> dict:
        if not filename:
            return {}
        if filename not in self._meta:
            try:
                meta = await self._request("GET", f"/server/files/metadata?filename={quote(filename)}")
            except PrinterError:
                meta = {}
            self._meta[filename] = meta if isinstance(meta, dict) else {}
        return self._meta[filename]

    async def info(self) -> PrinterInfo:
        d = await self._request("GET", "/printer/info")
        return PrinterInfo(machine_type="Klipper", name=str(d.get("hostname") or ""),
                           firmware=str(d.get("software_version") or ""))

    async def status(self) -> PrinterStatus:
        try:
            d = await self._request("GET", "/printer/objects/query?" + "&".join(OBJECTS))
        except _HttpError as e:
            # Klipper desligado/reiniciando: o Moonraker responde, mas sem os objetos.
            server = await self._request("GET", "/server/info")
            klippy = str(server.get("klippy_state") or "disconnected").lower()
            if klippy == "ready":
                raise PrinterError(f"o Moonraker recusou a consulta: {e.message}") from e
            return parse_status({"webhooks": {"state": klippy}})
        status = d.get("status") or {}
        ps = status.get("print_stats") or {}
        meta = await self._metadata(str(ps.get("filename") or "")) if ps.get("state") in ("printing", "paused") else {}
        st = parse_status(status, meta)
        self._track_job(st, status)
        return st

    def _track_job(self, st: PrinterStatus, status: dict) -> None:
        """Z somado nesta impressão e camada que só sobe (z-hop não volta)."""
        if not st.active:
            self._z_base = self._layer = None
            return
        if st.z_offset is not None:
            if self._z_base is None or self._z_base[0] != st.file:
                self._z_base = (st.file, st.z_offset)
            st.z_offset = round(st.z_offset - self._z_base[1], 3)
        computed = not ((status.get("print_stats") or {}).get("info") or {}).get("total_layer")
        if computed and st.layer is not None:
            if self._layer and self._layer[0] == st.file:
                st.layer = max(st.layer, self._layer[1])
            self._layer = (st.file, st.layer)

    async def pause(self) -> None:
        await self._request("POST", "/printer/print/pause")

    async def resume(self) -> None:
        await self._request("POST", "/printer/print/resume")

    async def cancel(self) -> None:
        await self._request("POST", "/printer/print/cancel")

    async def gcode(self, script: str) -> None:
        await self._request("POST", "/printer/gcode/script", json={"script": script})

    async def adjust(self, kind: str, value: float) -> None:
        if kind == "nozzle":
            await self.gcode(f"M104 S{round(value)}")
        elif kind == "bed":
            await self.gcode(f"M140 S{round(value)}")
        elif kind == "speed":
            await self.gcode(f"M220 S{round(value)}")
        elif kind == "flow":
            await self.gcode(f"M221 S{round(value)}")
        elif kind == "fan":
            await self.gcode(f"M106 S{round(max(0.0, min(100.0, value)) * 2.55)}")
        elif kind == "z":
            # ``value`` é o total desta impressão; o Klipper soma a diferença ao offset atual.
            st = await self.status()
            delta = round(float(value) - (st.z_offset or 0.0), 3)
            if delta:
                await self.gcode(f"SET_GCODE_OFFSET Z_ADJUST={delta:+.3f} MOVE=1")
        else:
            raise PrinterError(f"ajuste desconhecido: {kind}")

    async def close(self) -> None:
        await self._http.aclose()


class _HttpError(PrinterError):
    def __init__(self, status: int, message: str):
        super().__init__(f"o Moonraker respondeu erro {status}: {message}")
        self.status_code, self.message = status, message

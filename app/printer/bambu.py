"""Bambu Lab A1 e A1 mini pela rede local (MQTT sobre TLS, porta 8883).

A impressora tem um corretor MQTT próprio: usuário ``bblp``, senha = código de acesso da tela. Ela
empurra o estado em ``device/<série>/report`` (as A1 mandam só o que mudou, então o driver junta as
mensagens) e recebe pedidos em ``device/<série>/request``. Desde 2025 o firmware só aceita comandos de
programas de terceiros com o Modo Somente LAN + Modo Desenvolvedor ligados; sem eles o estado continua
chegando, mas pausar, cancelar e ajustar são recusados.

Protocolo documentado pela comunidade (OpenBambuAPI, ha-bambulab); não há documentação oficial.
Este módulo não depende de FastAPI nem de banco.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import secrets
import ssl
import time

import aiomqtt

from app.printer.base import (
    BUSY,
    COMPLETED,
    PAUSED,
    PRINTING,
    READY,
    UNKNOWN,
    Driver,
    PrinterError,
    PrinterInfo,
    PrinterStatus,
)

log = logging.getLogger("vigia.bambu")

DEFAULT_PORT = 8883
USERNAME = "bblp"
PUSHALL_EVERY = 300.0   # pede o estado completo de vez em quando (a impressora manda só o que muda)
RETRY_SECONDS = 5.0
REPLY_TIMEOUT = 4.0

STATES = {
    "IDLE": READY,
    "PREPARE": PRINTING,   # aquecendo, nivelando, limpando o bico
    "RUNNING": PRINTING,
    "PAUSE": PAUSED,
    "FINISH": COMPLETED,
    "FAILED": READY,       # cancelada ou falhou: o monitor avisa cancelamento abaixo de 99 %
    "SLICING": BUSY,
}
FROZEN = ("PREPARE", "PAUSE")
SPEED_LEVELS = {1: 50, 2: 100, 3: 124, 4: 166}   # silencioso, padrão, esportivo, turbo (%)
DEV_MODE = "a impressora recusou o comando: ligue o Modo Somente LAN e o Modo Desenvolvedor nela (Configurações › Rede)"


def tls_context() -> ssl.SSLContext:
    """O certificado é da própria Bambu e não confere com o IP: conexão cifrada sem conferir quem é."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _num(value) -> float | None:
    try:
        return float(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def speed_level(percent: float) -> int:
    """Nível de velocidade (1–4) mais perto do valor em %."""
    return min(SPEED_LEVELS, key=lambda lvl: abs(SPEED_LEVELS[lvl] - percent))


def parse_report(p: dict) -> PrinterStatus:
    """Converte o estado juntado (seção ``print`` do report) em ``PrinterStatus``."""
    raw_state = str(p.get("gcode_state") or "").upper()
    st = PrinterStatus(state=STATES.get(raw_state, UNKNOWN), machine_status=raw_state,
                       raw={"print": [json.dumps(p, ensure_ascii=False, sort_keys=True)]})
    name = str(p.get("subtask_name") or "")
    if not name and p.get("gcode_file"):
        name = str(p["gcode_file"]).rsplit("/", 1)[-1]
    st.file = name
    st.nozzle, st.nozzle_target = _num(p.get("nozzle_temper")), _num(p.get("nozzle_target_temper"))
    st.bed, st.bed_target = _num(p.get("bed_temper")), _num(p.get("bed_target_temper"))
    if not (st.active or st.state == COMPLETED):
        return st
    st.progress = _num(p.get("mc_percent"))
    total = int(_num(p.get("total_layer_num")) or 0)
    if total > 0:
        st.layer, st.layer_total = int(_num(p.get("layer_num")) or 0), total
    if not st.active:
        return st
    minutes = _num(p.get("mc_remaining_time"))
    if minutes is not None:
        st.remaining = max(0.0, minutes * 60)
        st.remaining_frozen = raw_state in FROZEN
    level = int(_num(p.get("spd_lvl")) or 0)
    st.speed = SPEED_LEVELS.get(level)
    fan = _num(p.get("cooling_fan_speed"))   # 0–15
    st.fan = round(fan / 15 * 100) if fan is not None else None
    return st


class BambuClient(Driver):
    def __init__(self, host: str, serial: str, access_code: str, port: int = DEFAULT_PORT,
                 timeout: float = 8.0, ssl_context: ssl.SSLContext | None = None):
        self.host = host
        self.serial = serial.strip().upper()
        self.port = port
        self.timeout = timeout
        self._code = access_code
        self._ssl = ssl_context or tls_context()
        self._state: dict = {}                 # seção "print" juntada
        self._version: list[dict] | None = None
        self._client: aiomqtt.Client | None = None
        self._task: asyncio.Task | None = None
        self._got_state = asyncio.Event()
        self._error = ""
        self._last_msg = 0.0
        self._last_pushall = 0.0
        self._seq = itertools.count(int(time.time()) % 100000)
        self._waiters: dict[str, asyncio.Future] = {}

    def __repr__(self) -> str:  # nunca mostrar o código
        return f"BambuClient({self.host}, {self.serial})"

    @property
    def report_topic(self) -> str:
        return f"device/{self.serial}/report"

    @property
    def request_topic(self) -> str:
        return f"device/{self.serial}/request"

    # ---- conexão permanente ------------------------------------------------------------------
    async def _run(self) -> None:
        while True:
            try:
                async with aiomqtt.Client(self.host, self.port, username=USERNAME, password=self._code,
                                          tls_context=self._ssl, tls_insecure=True, timeout=self.timeout,
                                          identifier=f"vigia-{secrets.token_hex(4)}", keepalive=30) as client:
                    self._client = client
                    self._error = ""
                    await client.subscribe(self.report_topic)
                    await self._pushall()
                    await self._publish({"info": {"sequence_id": self._next(), "command": "get_version"}})
                    async for msg in client.messages:
                        self._handle(msg.payload)
            except asyncio.CancelledError:
                raise
            except aiomqtt.MqttCodeError as e:
                rc = getattr(e, "rc", None)
                value = getattr(rc, "value", rc)
                if value in (4, 5, 134, 135):
                    self._error = "a impressora recusou o código de acesso"
                else:
                    self._error = f"a impressora recusou a conexão ({e})"
            except aiomqtt.MqttError as e:
                self._error = f"sem conexão com a impressora ({self.host}:{self.port}): {e}"
            except OSError as e:
                self._error = f"sem conexão com a impressora ({self.host}:{self.port}): {e}"
            finally:
                self._client = None
            log.info("%s: %s; tentando de novo em %.0f s", self, self._error, RETRY_SECONDS)
            for fut in self._waiters.values():
                if not fut.done():
                    fut.set_exception(PrinterError(self._error or "conexão perdida"))
            self._waiters.clear()
            await asyncio.sleep(RETRY_SECONDS)

    def _handle(self, payload) -> None:
        try:
            data = json.loads(payload)
        except (TypeError, ValueError):
            return
        self._last_msg = time.time()
        p = data.get("print")
        if isinstance(p, dict):
            if p.get("command") == "push_status":
                self._state.update({k: v for k, v in p.items() if k not in ("command", "sequence_id", "msg")})
                if "gcode_state" in self._state:
                    self._got_state.set()
            else:
                self._resolve(p)
        info = data.get("info")
        if isinstance(info, dict) and info.get("command") == "get_version":
            self._version = list(info.get("module") or [])
            self._resolve(info)
        for section in ("system", "pushing"):
            if isinstance(data.get(section), dict):
                self._resolve(data[section])

    def _resolve(self, reply: dict) -> None:
        fut = self._waiters.pop(str(reply.get("sequence_id", "")), None)
        if fut and not fut.done():
            fut.set_result(reply)

    def _next(self) -> str:
        return str(next(self._seq))

    async def _publish(self, body: dict) -> None:
        if self._client is None:
            raise PrinterError(self._error or f"sem conexão com a impressora ({self.host}:{self.port})")
        try:
            await self._client.publish(self.request_topic, json.dumps(body))
        except aiomqtt.MqttError as e:
            raise PrinterError(f"não deu para mandar o pedido à impressora: {e}") from e

    async def _pushall(self) -> None:
        self._last_pushall = time.time()
        await self._publish({"pushing": {"sequence_id": self._next(), "command": "pushall",
                                         "version": 1, "push_target": 1}})

    async def _ensure(self) -> None:
        if not self.host or not self.serial:
            raise PrinterError("impressora não configurada (IP e número de série)")
        if self._task is None or self._task.done():
            self._got_state.clear()
            self._task = asyncio.create_task(self._run(), name=f"bambu-{self.serial}")
        if not self._got_state.is_set():
            try:
                await asyncio.wait_for(self._got_state.wait(), self.timeout)
            except TimeoutError as e:
                if self._error:
                    raise PrinterError(self._error) from e
                if self._client is not None:
                    raise PrinterError("a impressora aceitou o código mas não mandou o estado: "
                                       "confira o número de série") from e
                raise PrinterError(f"a impressora ({self.host}:{self.port}) não respondeu") from e
        if self._client is None:
            raise PrinterError(self._error or f"sem conexão com a impressora ({self.host}:{self.port})")

    async def _command(self, section: str, body: dict) -> dict | None:
        """Manda um pedido e espera a resposta com o mesmo ``sequence_id`` (algumas não respondem)."""
        await self._ensure()
        seq = self._next()
        fut = asyncio.get_running_loop().create_future()
        self._waiters[seq] = fut
        await self._publish({section: {"sequence_id": seq, **body}})
        try:
            reply = await asyncio.wait_for(fut, REPLY_TIMEOUT)
        except TimeoutError:
            self._waiters.pop(seq, None)
            log.info("%s: sem resposta para %s (seguindo)", self, body.get("command"))
            return None
        if str(reply.get("result", "")).lower() in ("fail", "failed", "error") or reply.get("err_code"):
            reason = reply.get("reason") or reply.get("err_code") or ""
            log.warning("%s: %s recusado: %s", self, body.get("command"), reason)
            raise PrinterError(DEV_MODE + (f" ({reason})" if reason else ""))
        return reply

    # ---- interface do driver -----------------------------------------------------------------
    async def info(self) -> PrinterInfo:
        await self._ensure()
        if self._version is None:
            with contextlib.suppress(PrinterError):
                await self._command("info", {"command": "get_version"})
        modules = self._version or []
        ota = next((m for m in modules if m.get("name") == "ota"), {})
        product = next((m.get("product_name") for m in modules if m.get("product_name")), "")
        return PrinterInfo(machine_type="Bambu Lab", name=str(product or "Bambu Lab"),
                           firmware=str(ota.get("sw_ver") or ""), serial=self.serial)

    async def status(self) -> PrinterStatus:
        await self._ensure()
        if time.time() - self._last_pushall > PUSHALL_EVERY:
            with contextlib.suppress(PrinterError):
                await self._pushall()
        return parse_report(self._state)

    async def pause(self) -> None:
        await self._command("print", {"command": "pause", "param": ""})

    async def resume(self) -> None:
        await self._command("print", {"command": "resume", "param": ""})

    async def cancel(self) -> None:
        await self._command("print", {"command": "stop", "param": ""})

    async def gcode(self, line: str) -> None:
        await self._command("print", {"command": "gcode_line", "param": line + "\n"})

    async def adjust(self, kind: str, value: float) -> None:
        if kind == "nozzle":
            await self.gcode(f"M104 S{round(value)}")
        elif kind == "bed":
            await self.gcode(f"M140 S{round(value)}")
        elif kind == "fan":
            await self.gcode(f"M106 P1 S{round(max(0.0, min(100.0, value)) * 2.55)}")
        elif kind == "speed":
            await self._command("print", {"command": "print_speed", "param": str(speed_level(value))})
        else:
            raise PrinterError(f"a Bambu não aceita esse ajuste: {kind}")

    async def close(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

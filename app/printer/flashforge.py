"""Cliente do protocolo de rede antigo da Flashforge (TCP 8899).

Usado pela AD5X e pela Adventurer 5M/5M Pro. Cada comando é uma linha de texto começando com
``~`` e terminada em ``\\r\\n``; a resposta vem em várias linhas e termina com uma linha ``ok``.
Consultas (``M115``, ``M119``, ``M27``, ``M105``) funcionam sem pedir o controle. Ações (pausar,
retomar, cancelar, luz) pedem o controle (``~M601 S1``) e o devolvem no fim (``~M602``). A impressora
aceita um controlador por vez e, se uma conexão cai sem devolver o controle, recusa os pedidos
seguintes (``Control failed.``) por um bom tempo; por isso o Vigia não pede controle só para olhar.

Este módulo não depende de FastAPI nem de banco: só ``asyncio``.
"""
from __future__ import annotations

import asyncio
import contextlib
import re

from app.printer.base import (  # noqa: F401  (reexportados para quem importa daqui)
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

DEFAULT_PORT = 8899

CMD_CONTROL = "~M601 S1"
CMD_RELEASE = "~M602"
CMD_INFO = "~M115"
CMD_STATUS = "~M119"
CMD_PROGRESS = "~M27"
CMD_TEMPS = "~M105"
CMD_PAUSE = "~M25"
CMD_RESUME = "~M24"
CMD_CANCEL = "~M26"
CMD_LIGHT_ON = "~M146 r255 g255 b255 F0"
CMD_LIGHT_OFF = "~M146 r0 g0 b0 F0"


def _kv(lines: list[str]) -> dict[str, str]:
    """Linhas ``Chave: valor`` viram dicionário (só a primeira ocorrência de cada chave)."""
    out: dict[str, str] = {}
    for line in lines:
        if ":" in line:
            k, v = line.split(":", 1)
            out.setdefault(k.strip(), v.strip())
    return out


def parse_info(lines: list[str]) -> PrinterInfo:
    kv = _kv(lines)
    volume = next((ln for ln in lines if ln.startswith("X:")), "")
    return PrinterInfo(
        machine_type=kv.get("Machine Type", ""),
        name=kv.get("Machine Name", ""),
        firmware=kv.get("Firmware", ""),
        serial=kv.get("SN", ""),
        mac=kv.get("Mac Address", ""),
        build_volume=volume,
    )


def normalize_state(machine_status: str, move_mode: str) -> str:
    ms = machine_status.upper()
    mm = move_mode.upper()
    if "PAUSE" in ms or mm == "PAUSED":
        return PAUSED
    if "COMPLETED" in ms:
        return COMPLETED
    if ms.startswith("BUILDING"):
        return PRINTING
    if ms == "READY":
        return READY
    if ms == "BUSY":
        return BUSY
    if "ERROR" in ms:
        return ERROR
    return UNKNOWN


_RE_PROGRESS = re.compile(r"byte\s+(\d+)\s*/\s*(\d+)", re.I)
_RE_LAYER = re.compile(r"Layer:\s*(\d+)\s*/\s*(\d+)", re.I)
_RE_NOZZLE = re.compile(r"T0:\s*([-\d.]+)\s*/\s*([-\d.]+)")
_RE_BED = re.compile(r"B:\s*([-\d.]+)\s*/\s*([-\d.]+)")


def parse_status(m119: list[str], m27: list[str], m105: list[str]) -> PrinterStatus:
    kv = _kv(m119)
    st = PrinterStatus(
        machine_status=kv.get("MachineStatus", ""),
        move_mode=kv.get("MoveMode", ""),
        file=kv.get("CurrentFile", ""),
        raw={"M119": m119, "M27": m27, "M105": m105},
    )
    st.state = normalize_state(st.machine_status, st.move_mode)
    if "LED" in kv:
        st.led = kv["LED"].strip() == "1"

    text27 = "\n".join(m27)
    if m := _RE_PROGRESS.search(text27):
        done, total = int(m[1]), int(m[2])
        st.progress = round(100.0 * done / total, 1) if total else None
    if m := _RE_LAYER.search(text27):
        st.layer, st.layer_total = int(m[1]), int(m[2])

    text105 = "\n".join(m105)
    if m := _RE_NOZZLE.search(text105):
        st.nozzle, st.nozzle_target = float(m[1]), float(m[2])
    if m := _RE_BED.search(text105):
        st.bed, st.bed_target = float(m[1]), float(m[2])
    return st


class FlashforgeClient(Driver):
    """Abre uma conexão por operação; só as ações pedem e devolvem o controle.

    As operações deste cliente são serializadas por um ``asyncio.Lock``.
    """

    def __init__(self, host: str, port: int = DEFAULT_PORT, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._lock = asyncio.Lock()

    async def _read_reply(self, reader: asyncio.StreamReader) -> list[str]:
        lines: list[str] = []
        while True:
            raw = await asyncio.wait_for(reader.readline(), self.timeout)
            if not raw:
                raise PrinterError("a impressora fechou a conexão")
            line = raw.decode("utf-8", errors="replace").strip()
            if line == "ok":
                return lines
            if line and not line.startswith("CMD "):
                lines.append(line)

    async def _send(self, reader, writer, cmd: str) -> list[str]:
        writer.write((cmd + "\r\n").encode())
        await writer.drain()
        return await self._read_reply(reader)

    async def run(self, *commands: str, control: bool = True) -> dict[str, list[str]]:
        """Executa os comandos numa sessão e devolve ``{comando: linhas_da_resposta}``."""
        if not self.host:
            raise PrinterError("impressora não configurada")
        async with self._lock:
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), self.timeout
                )
            except (OSError, asyncio.TimeoutError) as e:
                raise PrinterError(f"sem conexão com {self.host}:{self.port} ({e or 'timeout'})") from e
            try:
                if control:
                    hello = await self._send(reader, writer, CMD_CONTROL)
                    if not any("success" in ln.lower() for ln in hello):
                        raise PrinterError(
                            "a impressora recusou o controle (" + " / ".join(hello) + "): outro programa "
                            "pode estar controlando ela; tente de novo em alguns minutos")
                out = {cmd: await self._send(reader, writer, cmd) for cmd in commands}
                if control:
                    with contextlib.suppress(Exception):
                        await self._send(reader, writer, CMD_RELEASE)
                return out
            except asyncio.TimeoutError as e:
                raise PrinterError("a impressora não respondeu a tempo") from e
            except OSError as e:
                raise PrinterError(f"erro de rede: {e}") from e
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

    async def info(self) -> PrinterInfo:
        r = await self.run(CMD_INFO, control=False)
        return parse_info(r[CMD_INFO])

    async def status(self) -> PrinterStatus:
        r = await self.run(CMD_STATUS, CMD_PROGRESS, CMD_TEMPS, control=False)
        return parse_status(r[CMD_STATUS], r[CMD_PROGRESS], r[CMD_TEMPS])

    async def pause(self) -> None:
        await self.run(CMD_PAUSE)

    async def resume(self) -> None:
        await self.run(CMD_RESUME)

    async def cancel(self) -> None:
        await self.run(CMD_CANCEL)

    async def adjust(self, kind: str, value: float) -> None:
        cmd = {"nozzle": f"~M104 S{round(value)}", "bed": f"~M140 S{round(value)}"}.get(kind)
        if cmd is None:
            raise PrinterError(f"esta impressora não aceita o ajuste {kind} pela rede")
        reply = (await self.run(cmd))[cmd]
        bad = [ln for ln in reply if "unknown" in ln.lower() or "fail" in ln.lower() or "error" in ln.lower()]
        if bad:
            raise PrinterError("a impressora recusou o ajuste: " + " / ".join(bad))

    async def light(self, on: bool) -> None:
        await self.run(CMD_LIGHT_ON if on else CMD_LIGHT_OFF)

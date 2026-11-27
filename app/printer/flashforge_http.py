"""Cliente da API HTTP da Flashforge (porta 8898), ativa com o modo "Somente LAN" da impressora.

Toda chamada é um ``POST`` com JSON que leva ``serialNumber`` e ``checkCode`` (o código de acesso que
aparece na tela da impressora). A resposta vem sempre com HTTP 200; o resultado está no campo ``code``:
0 = ok, 1 = código errado, -2 = "Somente LAN" desligado, -1 = parâmetros errados.

Referência: documentação da comunidade (github.com/Parallel-7/flashforge-api-docs, AD5X 1.2.1).
Na AD5X, o número de série e as temperaturas continuam pelo protocolo antigo (TCP 8899), que segue
respondendo com o "Somente LAN" ligado. A Creator 5 (firmware 2.0.0) não tem a 8899: sem ``tcp_port``,
o número de série vem da descoberta UDP (porta 48899) e só a API é usada. Este módulo não depende de
FastAPI nem de banco.
"""
from __future__ import annotations

import asyncio
import json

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
    Refused,
)
from app.printer.flashforge import DEFAULT_PORT, FlashforgeClient

DEFAULT_HTTP_PORT = 8898
DISCOVERY_PORT = 48899
# Resposta da descoberta (Creator 5, 280 bytes): nome em 0..131, porta TCP em 0x84, VID 0x2B71 e PID em
# 0x86/0x88, porta da API em 0x90 e número de série em 0x92..0xB1, texto terminado em zero.
_DISCOVERY_NAME = slice(0, 132)
_DISCOVERY_SERIAL = slice(0x92, 0xB2)

STATES = {
    "ready": READY,
    "printing": PRINTING,
    "heating": PRINTING,     # aquecendo antes de imprimir
    "pausing": PRINTING,     # a caminho da pausa
    "pause": PAUSED,
    "paused": PAUSED,
    "completed": COMPLETED,
    "error": ERROR,
    "busy": BUSY,
    "canceling": BUSY,
    "cancel": BUSY,
    "calibrate_doing": BUSY,
    "downloading": BUSY,
}
# Estados em que o firmware congela o tempo restante (sem hora do fim).
FROZEN = ("heating", "pausing", "pause", "paused", "error")

ERRORS = {
    1: "a impressora recusou o código de acesso",
    -2: "o modo Somente LAN está desligado na impressora",
    -1: "a impressora recusou o pedido (parâmetros)",
}


def _num(d: dict, key: str) -> float | None:
    return _float(d.get(key))


def _float(v) -> float | None:
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def parse_discovery(data: bytes) -> tuple[str, str]:
    """Nome e número de série da resposta UDP da descoberta."""
    def text(part: bytes) -> str:
        return part.split(b"\0", 1)[0].decode("ascii", "replace").strip()
    if len(data) < _DISCOVERY_SERIAL.stop:
        raise PrinterError("a descoberta da impressora respondeu algo inesperado")
    return text(data[_DISCOVERY_NAME]), text(data[_DISCOVERY_SERIAL])


class _Discovery(asyncio.DatagramProtocol):
    def __init__(self, answer: asyncio.Future):
        self.answer = answer

    def datagram_received(self, data: bytes, addr) -> None:
        if not self.answer.done():
            self.answer.set_result(data)

    def error_received(self, exc: Exception) -> None:
        if not self.answer.done():
            self.answer.set_exception(exc)


async def discover(host: str, port: int = DISCOVERY_PORT, timeout: float = 3.0) -> tuple[str, str]:
    """Pergunta nome e número de série pela descoberta UDP (qualquer pacote serve; mandamos 2 vezes)."""
    loop = asyncio.get_running_loop()
    answer: asyncio.Future = loop.create_future()
    try:
        transport, _ = await loop.create_datagram_endpoint(lambda: _Discovery(answer), remote_addr=(host, port))
    except OSError as e:
        raise PrinterError(f"sem conexão com {host} ({e})") from e
    try:
        for _ in range(2):
            transport.sendto(b"vigia")
            try:
                return parse_discovery(await asyncio.wait_for(asyncio.shield(answer), timeout / 2))
            except TimeoutError:
                continue
            except OSError as e:
                raise PrinterError(f"sem conexão com {host} ({e})") from e
        raise PrinterError(f"a impressora em {host} não respondeu à descoberta (UDP {port})")
    finally:
        transport.close()


def _active_nozzle(detail: dict) -> tuple[float | None, float | None] | None:
    """Várias cabeças (Creator 5): temperatura da que está em uso, ou a mais quente pedida."""
    temps, targets = detail.get("nozzleTemps"), detail.get("nozzleTargetTemps")
    if not isinstance(temps, list) or not temps:
        return None
    targets = targets if isinstance(targets, list) and len(targets) == len(temps) else [None] * len(temps)
    slot = (detail.get("matlStationInfo") or {}).get("currentSlot")
    if isinstance(slot, int) and 1 <= slot <= len(temps):
        i = slot - 1
    else:
        i = max(range(len(temps)), key=lambda k: _float(targets[k]) or 0)
    return _float(temps[i]), _float(targets[i])


def parse_detail(detail: dict) -> PrinterStatus:
    raw_state = str(detail.get("status") or "").strip().lower()
    st = PrinterStatus(
        state=STATES.get(raw_state, UNKNOWN),
        machine_status=raw_state.upper(),
        file=str(detail.get("printFileName") or ""),
        raw={"detail": [json.dumps(detail, ensure_ascii=False, sort_keys=True)]},
    )
    progress = _num(detail, "printProgress")
    if progress is not None:
        st.progress = round(progress * 100 if progress <= 1 else progress, 1)
    total = int(_num(detail, "targetPrintLayer") or 0)
    if total > 0:
        st.layer, st.layer_total = int(_num(detail, "printLayer") or 0), total
    # Bico: a AD5X tem um só; o firmware pode chamá-lo de direito ou esquerdo. A Creator 5 manda as
    # 4 cabeças em nozzleTemps (left/right são só a primeira).
    nozzle = _active_nozzle(detail)
    if nozzle is None:
        side = "right" if (_num(detail, "rightTemp") or _num(detail, "rightTargetTemp")) else "left"
        nozzle = _num(detail, f"{side}Temp"), _num(detail, f"{side}TargetTemp")
    st.nozzle, st.nozzle_target = nozzle
    st.bed, st.bed_target = _num(detail, "platTemp"), _num(detail, "platTargetTemp")
    if detail.get("lightStatus") in ("open", "close"):
        st.led = detail["lightStatus"] == "open"
    if st.active:
        speed, fan, z = (_num(detail, k) for k in ("printSpeedAdjust", "coolingFanSpeed", "zAxisCompensation"))
        st.speed = round(speed) if speed is not None else None
        st.fan = round(fan) if fan is not None else None
        st.z_offset = round(z, 3) if z is not None else None
        left = _num(detail, "estimatedTime")
        st.remaining = max(0.0, left) if left is not None else None
        st.remaining_frozen = raw_state in FROZEN
        st.elapsed = _num(detail, "printDuration")
    return st


class FlashforgeHttpClient(Driver):
    def __init__(self, host: str, check_code: str, serial: str = "", http_port: int = DEFAULT_HTTP_PORT,
                 tcp_port: int | None = DEFAULT_PORT, timeout: float = 5.0,
                 transport: httpx.AsyncBaseTransport | None = None, discovery_port: int | None = None):
        self.host = host
        self.http_port = http_port
        self.serial = serial
        self._code = check_code
        self.discovery_port = discovery_port or DISCOVERY_PORT
        # Sem tcp_port (Creator 5): só a API e a descoberta UDP.
        self.tcp = FlashforgeClient(host, tcp_port, timeout) if tcp_port else None
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport)

    def __repr__(self) -> str:  # nunca mostrar o código
        return f"FlashforgeHttpClient({self.host}:{self.http_port})"

    async def _serial(self) -> str:
        if not self.serial:
            if self.tcp:
                self.serial = (await self.tcp.info()).serial
            else:
                self.serial = (await discover(self.host, self.discovery_port))[1]
            if not self.serial:
                raise PrinterError("a impressora não informou o número de série")
        return self.serial

    async def _post(self, path: str, **body) -> dict:
        if not self.host:
            raise PrinterError("impressora não configurada")
        payload = {"serialNumber": await self._serial(), "checkCode": self._code, **body}
        url = f"http://{self.host}:{self.http_port}/{path}"
        try:
            r = await self._http.post(url, json=payload)
            data = r.json()
        except httpx.TimeoutException as e:
            raise PrinterError(f"a API da impressora (porta {self.http_port}) não respondeu a tempo") from e
        except httpx.HTTPError as e:
            raise PrinterError(f"sem conexão com a API da impressora ({self.host}:{self.http_port})") from e
        except ValueError as e:
            raise PrinterError("a API da impressora respondeu algo que não é JSON") from e
        code = data.get("code")
        if code != 0:
            msg = ERRORS.get(code) or f"a impressora respondeu erro {code}: {data.get('message', '')}".strip()
            raise PrinterError(msg)
        return data

    async def _control(self, cmd: str, **args) -> None:
        await self._post("control", payload={"cmd": cmd, "args": args})

    async def check(self) -> str:
        """Confere o código de acesso; devolve o número de série."""
        await self._post("checkCode")
        return self.serial

    async def info(self) -> PrinterInfo:
        try:
            if not self.tcp:
                raise PrinterError("sem TCP 8899")
            info = await self.tcp.info()
        except PrinterError:
            d = (await self._post("detail")).get("detail") or {}
            info = PrinterInfo(name=d.get("name", ""), firmware=d.get("firmwareVersion", ""),
                               serial=self.serial, mac=d.get("macAddr", ""))
        self.serial = self.serial or info.serial
        return info

    async def status(self) -> PrinterStatus:
        data = await self._post("detail")
        return parse_detail(data.get("detail") or {})

    async def pause(self) -> None:
        await self._control("jobCtl_cmd", jobID="", action="pause")

    async def resume(self) -> None:
        await self._control("jobCtl_cmd", jobID="", action="continue")

    async def cancel(self) -> None:
        await self._control("jobCtl_cmd", jobID="", action="cancel")

    async def light(self, on: bool) -> None:
        await self._control("lightControl_cmd", status="open" if on else "close")

    async def adjust(self, kind: str, value: float) -> None:
        # Só o campo que muda: um campo a mais (mesmo 0) mudaria aquele valor na impressora.
        if kind == "speed":
            await self._control("printerCtl_cmd", speed=int(round(value)))
        elif kind == "fan":
            await self._control("printerCtl_cmd", coolingFan=int(round(value)))
        elif kind == "z":
            await self._control("printerCtl_cmd", zAxisCompensation=round(float(value), 3))
        elif self.tcp:
            await self.tcp.adjust(kind, value)   # temperaturas: pelo 8899, como antes
        else:
            raise Refused("esta impressora não aceita esse ajuste pela API")

    async def close(self) -> None:
        await self._http.aclose()

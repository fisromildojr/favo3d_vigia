"""Cliente da API HTTP da Flashforge (porta 8898), ativa com o modo "Somente LAN" da impressora.

Toda chamada é um ``POST`` com JSON que leva ``serialNumber`` e ``checkCode`` (o código de acesso que
aparece na tela da impressora). A resposta vem sempre com HTTP 200; o resultado está no campo ``code``:
0 = ok, 1 = código errado, -2 = "Somente LAN" desligado, -1 = parâmetros errados.

Referência: documentação da comunidade (github.com/Parallel-7/flashforge-api-docs, AD5X 1.2.1).
O número de série e as temperaturas continuam pelo protocolo antigo (TCP 8899), que segue respondendo
com o "Somente LAN" ligado. Este módulo não depende de FastAPI nem de banco.
"""
from __future__ import annotations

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
)
from app.printer.flashforge import DEFAULT_PORT, FlashforgeClient

DEFAULT_HTTP_PORT = 8898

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
    v = d.get(key)
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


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
    # Bico: a AD5X tem um só; o firmware pode chamá-lo de direito ou esquerdo.
    side = "right" if (_num(detail, "rightTemp") or _num(detail, "rightTargetTemp")) else "left"
    st.nozzle, st.nozzle_target = _num(detail, f"{side}Temp"), _num(detail, f"{side}TargetTemp")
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
                 tcp_port: int = DEFAULT_PORT, timeout: float = 5.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.host = host
        self.http_port = http_port
        self.serial = serial
        self._code = check_code
        self.tcp = FlashforgeClient(host, tcp_port, timeout)
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport)

    def __repr__(self) -> str:  # nunca mostrar o código
        return f"FlashforgeHttpClient({self.host}:{self.http_port})"

    async def _serial(self) -> str:
        if not self.serial:
            self.serial = (await self.tcp.info()).serial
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
        else:
            await self.tcp.adjust(kind, value)   # temperaturas: pelo 8899, como antes

    async def close(self) -> None:
        await self._http.aclose()

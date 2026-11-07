"""Driver para impressoras Marlin ligadas pelo USB (Ender 3 V3 SE e companhia).

O Vigia **acompanha a impressão que roda do cartão SD**; ele não manda G-code linha a linha. Se o
computador desligar ou o cabo soltar, a impressão continua.

Protocolo: uma linha de G-code por vez, e a impressora responde com linhas de texto terminadas por
``ok``. Enquanto ela está presa num comando longo (aquecer a mesa, nivelar), os comandos ficam na fila
e o ``ok`` só vem no fim. Por isso o driver nunca manda um comando novo antes de receber o ``ok`` do
anterior (``_outstanding``) e, nesse meio tempo, acompanha a impressora pelos relatórios automáticos
(``M155``/``M27 S``) e pelas mensagens ``echo:busy``. A Ender 3 V3 SE só tem o ``M155``: presa
num comando que não se sabe de quem é, ela aparece como "ocupada" até voltar a responder.

Estado da impressão no Marlin 2.0 (o da Creality):

- ``M27`` → ``SD printing byte 123/4567`` imprimindo; ``Not SD printing`` parado **ou pausado**;
- ``M27 C`` → ``Current file: NOME~1.GCO Nome longo.gcode`` quando há arquivo aberto, ou
  ``(no file)``. Arquivo aberto + ``Not SD printing`` = pausada (inclusive pausa feita na tela);
- ``Done printing file`` chega sozinho no fim da impressão.

Comandos: ``M25`` pausa, ``M24`` retoma, ``M524`` cancela.

A porta é aberta sem mexer no DTR e com acesso exclusivo. Algumas placas com Arduino reiniciam quando
o DTR muda; se isso acontecer, a impressora manda ``start`` e o driver registra no log.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import re
import time

from app import devices
from app.printer.base import (
    BUSY,
    CALIBRATION_KINDS,
    COMPLETED,
    PAUSED,
    PRINTING,
    READY,
    Driver,
    PrinterError,
    PrinterInfo,
    PrinterStatus,
)

try:  # termios só existe no Linux/macOS; sem ele o driver funciona, só não desliga o HUPCL
    import termios
except ImportError:  # pragma: no cover
    termios = None

import serial

log = logging.getLogger("vigia.marlin")

DEFAULT_BAUDRATE = 115200
COMMAND_TIMEOUT = 3.0     # espera pelo "ok" de um comando de consulta
ACTION_TIMEOUT = 5.0      # espera pelo "ok" de pausar/retomar/cancelar
SILENCE_LIMIT = 90.0      # ocupada e muda por mais que isso = perdemos a impressora
STUCK_OK_LIMIT = 300.0    # "ok" que nunca chegou (perdido num reset): esquece depois disso
_ADJUST_GCODE = {"nozzle": "M104", "bed": "M140", "speed": "M220", "flow": "M221"}
CALIB_STUCK_LIMIT = 2400.0  # calibração: o "ok" do M303/G29 pode levar muitos minutos
PID_CYCLES = 8               # igual à tela da Ender 3 V3 SE (M303 C8)
AFTER_CANCEL_LIMIT = 180.0  # desiste dos comandos pós-cancelamento se a impressora não liberar até lá

_RE_SPEED = re.compile(r"FR:\s*(\d+)%")
_RE_FLOW = re.compile(r"Flow:\s*(\d+)%")
_RE_FAN = re.compile(r"FAN0?@:\s*(\d+)")
_RE_TEMP_NOZZLE = re.compile(r"(?:^|\s)T0?:\s*(-?[\d.]+)\s*/\s*(-?[\d.]+)")
_RE_TEMP_BED = re.compile(r"(?:^|\s)B:\s*(-?[\d.]+)\s*/\s*(-?[\d.]+)")
_RE_SD = re.compile(r"SD printing byte\s+(\d+)\s*/\s*(\d+)", re.I)
_RE_UNKNOWN = re.compile(r'Unknown command:\s*"?([A-Z]\d+)', re.I)
# Marcação de camada que o fatiador põe no G-code (``M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]``):
# a impressora devolve o texto pela USB mesmo imprimindo do cartão. Número e total são opcionais.
_RE_LAYER_MARK = re.compile(r"^(?:echo:)?\s*VIGIA_LAYER(?:\s+(\d+)(?:\s*/\s*(\d+))?)?\s*$")
_RE_M115_KEY = re.compile(r"([A-Z_]+):")


def parse_m115(lines: list[str]) -> tuple[PrinterInfo, dict[str, bool]]:
    """``FIRMWARE_NAME:Marlin 2.0.8 ... MACHINE_TYPE:Ender-3 V3 SE ...`` + linhas ``Cap:NOME:1``."""
    info = PrinterInfo()
    caps: dict[str, bool] = {}
    for line in lines:
        if line.startswith("Cap:"):
            _, name, value = (line.split(":", 2) + ["", ""])[:3]
            caps[name.strip()] = value.strip() == "1"
            continue
        if "FIRMWARE_NAME:" not in line:
            continue
        keys = list(_RE_M115_KEY.finditer(line))
        values = {}
        for i, m in enumerate(keys):
            end = keys[i + 1].start() if i + 1 < len(keys) else len(line)
            values[m[1]] = line[m.end():end].strip()
        info.firmware = values.get("FIRMWARE_NAME", "")
        info.machine_type = values.get("MACHINE_TYPE", "")
        info.name = info.machine_type
        info.serial = values.get("UUID", "")
    return info, caps


_RE_TEMP_ONLY = re.compile(r"^\s*(ok\s+)?T0?:\s*-?[\d.]+")
_RE_PID = re.compile(r"Kp:\s*([\d.]+)\s+Ki:\s*([\d.]+)\s+Kd:\s*([\d.]+)")
_RE_MESH_ROW = re.compile(r"^\s*(\d+)((?:\s+(?:[+-]\d+\.\d+|=+))+)\s*$")


def parse_pid(lines: list[str]) -> dict | None:
    """Último `` Kp: 21.73 Ki: 1.61 Kd: 73.46`` do ``M303``."""
    for line in reversed(lines):
        if m := _RE_PID.search(line):
            return {"kp": float(m[1]), "ki": float(m[2]), "kd": float(m[3])}
    return None


def parse_mesh(lines: list[str]) -> dict | None:
    """Malha do ``M420 V`` (bloco ``Bilinear Leveling Grid:``; linha 0 = frente da mesa)."""
    start = max((i for i, ln in enumerate(lines) if ln.startswith("Bilinear Leveling Grid")), default=None)
    if start is None:
        return None
    rows: list[list[float | None]] = []
    for line in lines[start + 2:]:   # pula o título e a linha com os números das colunas
        m = _RE_MESH_ROW.match(line)
        if not m or int(m[1]) != len(rows):
            break
        rows.append([None if v.startswith("=") else float(v) for v in m[2].split()])
    values = [v for r in rows for v in r if v is not None]
    if not rows or not values:
        return None
    return {"mesh": rows, "min": min(values), "max": max(values), "range": round(max(values) - min(values), 3)}


def parse_current_file(rest: str) -> str:
    """``NOME~1.GCO Nome longo.gcode`` → ``Nome longo.gcode``; ``(no file)`` → ``""``."""
    rest = rest.strip()
    if not rest or rest.lower().startswith("(no file"):
        return ""
    short, _, long_name = rest.partition(" ")
    return long_name.strip() or short


class MarlinClient(Driver):
    def __init__(self, port: str, baudrate: int = DEFAULT_BAUDRATE, *,
                 command_timeout: float = COMMAND_TIMEOUT, autoreport_seconds: int = 5,
                 after_cancel: list[str] | None = None):
        self.port = port
        self.after_cancel = list(after_cancel or [])
        self._calib: dict | None = None   # calibração atual ou a última
        self._after_cancel_due = 0.0    # quando o cancelamento foi pedido (0 = nada pendente)
        self.baudrate = baudrate
        self.command_timeout = command_timeout
        self.autoreport_seconds = max(1, int(autoreport_seconds))
        self._lock = asyncio.Lock()
        self._ser: serial.Serial | None = None
        self._reset_state()

    def _reset_state(self) -> None:
        self._outstanding = 0           # comandos enviados ainda sem "ok"
        self._oldest_sent = 0.0         # quando o comando mais antigo sem "ok" foi enviado
        self._last_rx = 0.0             # última linha recebida
        self._ever_rx = False
        self._info = PrinterInfo()
        self._caps: dict[str, bool] = {}
        self._temps: tuple[float | None, float | None, float | None, float | None] = (None,) * 4
        self._sd: tuple[int, int] | None = None   # (byte, total) enquanto imprime
        self._printing = False
        self._file = ""
        self._file_open: bool | None = None       # None = firmware não respondeu ao M27 C
        self._done = False
        self._paused_by_us = False
        self._host_action: str | None = None
        self.unknown: set[str] = set()
        self.reset_seen = False
        self._recent: list[str] = []
        self._speed: int | None = None      # M220
        self._flow: int | None = None       # M221
        self._fan: int | None = None        # % (FAN0@ do M105 vem em 0–255)
        self._z_offset = 0.0                # baby-step que o Vigia mandou nesta impressão
        self._restore: set[str] = set()     # M220/M221 que o Vigia mudou: voltam a 100% no fim
        # marcações de camada do G-code (VIGIA_LAYER): contador que só cresce + última camada/total
        self._mark_seq = 0
        self._mark_layer: int | None = None
        self._mark_total: int | None = None

    # ---- porta -----------------------------------------------------------------------------
    def _open(self) -> None:
        path = devices.host_path(self.port)
        ser = serial.Serial()
        ser.port = path
        ser.baudrate = self.baudrate
        ser.timeout = 0.2
        ser.write_timeout = 2
        ser.dsrdtr = False
        ser.rtscts = False
        ser.exclusive = True   # Cura/OctoPrint não conseguem abrir junto (e vice-versa)
        try:
            ser.open()
        except (serial.SerialException, OSError) as e:
            raise PrinterError(self._open_error(e)) from e
        if termios is not None:
            # Sem HUPCL o DTR não cai quando a porta fecha; assim reabrir não gera a borda que
            # reinicia placas com Arduino.
            with contextlib.suppress(Exception):
                attrs = termios.tcgetattr(ser.fd)
                attrs[2] &= ~termios.HUPCL
                termios.tcsetattr(ser.fd, termios.TCSANOW, attrs)
        self._ser = ser
        self._reset_state()
        log.info("porta %s aberta a %s baud", self.port, self.baudrate)
        self._drain(0.5)
        self._handshake()

    def _open_error(self, e: Exception) -> str:
        code = getattr(e, "errno", None)
        text = str(e)
        if code == errno.ENOENT or "No such file" in text:
            return f"porta {self.port} não encontrada: a impressora está ligada e com o cabo USB conectado?"
        if code == errno.EACCES or "Permission denied" in text:
            return f"sem permissão para abrir {self.port} (no Docker, confira o DIALOUT_GID)"
        if code == errno.EBUSY or "exclusively lock" in text or "busy" in text.lower():
            return (f"a porta {self.port} está ocupada por outro programa (Cura, OctoPrint, Pronterface…). "
                    "Feche-o e tente de novo")
        if code == errno.EIO or "Input/output error" in text:
            # o cabo enumera (o chip USB tira energia do computador), mas a placa não responde:
            # visto com a Ender 3 V3 SE desligada ou com cabo/porta USB ruim
            return (f"a porta {self.port} existe, mas a comunicação USB falhou: confira se a impressora "
                    "está ligada; se estiver, troque o cabo ou a porta USB do computador")
        return f"não consegui abrir {self.port}: {text}"

    def _handshake(self) -> None:
        """Identifica o firmware e liga os relatórios automáticos que ele anunciar."""
        lines = self._command("M115", self.command_timeout)
        if lines is None:
            return  # ocupada; o monitor tenta de novo depois
        self._info, self._caps = parse_m115(lines)
        if self._caps.get("AUTOREPORT_TEMP"):
            self._command(f"M155 S{self.autoreport_seconds}", self.command_timeout)
        if self._caps.get("AUTOREPORT_SD_STATUS"):
            self._command(f"M27 S{self.autoreport_seconds}", self.command_timeout)

    def _close(self) -> None:
        ser, self._ser = self._ser, None
        if ser is not None:
            with contextlib.suppress(Exception):
                ser.close()

    def _ensure_open(self) -> serial.Serial:
        if self._ser is None or not self._ser.is_open:
            self._open()
        assert self._ser is not None
        return self._ser

    # ---- leitura ---------------------------------------------------------------------------
    def _readline(self) -> str | None:
        assert self._ser is not None
        try:
            raw = self._ser.readline()
        except (serial.SerialException, OSError) as e:
            self._close()
            raise PrinterError(f"a impressora desconectou do USB ({e})") from e
        if not raw:
            return None
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            return None
        self._last_rx = time.monotonic()
        self._ever_rx = True
        self._observe(line)
        return line

    def _ack(self) -> None:
        if self._outstanding > 0:
            self._outstanding -= 1
            self._oldest_sent = time.monotonic() if self._outstanding else 0.0

    def _drain(self, max_seconds: float = 0.0) -> None:
        """Lê tudo o que já chegou (e, com ``max_seconds``, o que chegar nesse tempo)."""
        deadline = time.monotonic() + max_seconds
        assert self._ser is not None
        while True:
            try:
                waiting = self._ser.in_waiting if self._ser.is_open else 0
            except (serial.SerialException, OSError) as e:
                self._close()
                raise PrinterError(f"a impressora desconectou do USB ({e})") from e
            if not waiting and time.monotonic() >= deadline:
                return
            line = self._readline()
            if line is not None and line.startswith("ok"):
                self._ack()

    def _observe(self, line: str) -> None:
        """Toda linha recebida passa por aqui, inclusive as que chegam sem ninguém pedir."""
        self._recent = (self._recent + [line])[-30:]
        c = self._calib
        if c and c["running"] and not line.startswith(("ok", "echo:busy")) and not _RE_TEMP_ONLY.match(line):
            c["lines"] = (c["lines"] + [line])[-400:]
            if line.startswith("bias:"):    # uma linha por ciclo do M303
                c["progress"]["cycle"] = min(c["progress"].get("cycle", 0) + 1, PID_CYCLES)
        if m := _RE_SPEED.search(line):
            self._speed = int(m[1])
        elif m := _RE_FLOW.search(line):
            self._flow = int(m[1])
        if "T:" in line or "B:" in line:
            if f := _RE_FAN.search(line):
                self._fan = round(int(f[1]) * 100 / 255)
            n = _RE_TEMP_NOZZLE.search(line)
            b = _RE_TEMP_BED.search(line)
            if n or b:
                nt = (float(n[1]), float(n[2])) if n else self._temps[:2]
                bt = (float(b[1]), float(b[2])) if b else self._temps[2:]
                self._temps = (*nt, *bt)
        if m := _RE_SD.search(line):
            self._sd = (int(m[1]), int(m[2]))
            if self._file_open is not True:
                self._z_offset = 0.0    # impressão nova (retomar uma pausa não zera)
            if not self._printing:
                self._done = False
            self._printing = True
            self._file_open = True
            self._paused_by_us = False
            self._host_action = None
        elif "Not SD printing" in line:
            self._printing = False   # _sd fica: pausada, o painel continua mostrando onde parou
        elif line.startswith("Current file:"):
            name = parse_current_file(line[len("Current file:"):])
            self._file_open = bool(name)
            if name:
                self._file = name
            else:
                self._clear_layer()
        elif m := _RE_LAYER_MARK.match(line):
            self._mark_seq += 1
            self._mark_layer = int(m[1]) if m[1] else (self._mark_layer or 0) + 1
            if m[2]:
                self._mark_total = int(m[2])
        elif "Done printing file" in line:
            self._clear_layer()
            self._done = True
            self._printing = False
            self._file_open = False
            self._paused_by_us = False
            self._host_action = None
        elif line.startswith("//action:"):
            action = line[len("//action:"):].strip().split(" ", 1)[0].lower()
            if action in ("pause", "paused"):
                self._host_action = "paused"
            elif action in ("resume", "resumed"):
                self._host_action = None
            elif action == "cancel":
                self._host_action = None
                self._file_open = False
                self._clear_layer()
        elif m := _RE_UNKNOWN.search(line):
            self.unknown.add(m[1].upper())
        elif line == "start":
            # A placa reiniciou (algumas reiniciam ao abrir a porta): a fila dela foi zerada.
            self.reset_seen = True
            self._outstanding = 0
            self._oldest_sent = 0.0
            log.warning("a impressora em %s reiniciou (recebi 'start')", self.port)

    def _clear_layer(self) -> None:
        """Fim da impressão. (No começo não: a marcação da 1ª camada pode chegar antes do M27.)"""
        self._mark_layer = None
        self._mark_total = None

    # ---- comandos --------------------------------------------------------------------------
    def _busy(self) -> bool:
        limit = CALIB_STUCK_LIMIT if self._calib and self._calib["running"] else STUCK_OK_LIMIT
        if self._outstanding and time.monotonic() - self._oldest_sent > limit:
            log.warning("esquecendo %d 'ok' que não chegaram", self._outstanding)
            self._outstanding = 0
            self._oldest_sent = 0.0
        return self._outstanding > 0

    def _write(self, cmd: str) -> None:
        assert self._ser is not None
        try:
            self._ser.write((cmd + "\n").encode("ascii"))
            self._ser.flush()
        except (serial.SerialException, OSError) as e:
            self._close()
            raise PrinterError(f"a impressora desconectou do USB ({e})") from e
        if not self._outstanding:
            self._oldest_sent = time.monotonic()
        self._outstanding += 1

    def _command(self, cmd: str, timeout: float) -> list[str] | None:
        """Envia e espera o ``ok``. Devolve as linhas da resposta, ou ``None`` se ela estiver ocupada."""
        self._drain()
        if self._busy():
            return None
        self._write(cmd)
        lines: list[str] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self._readline()
            if line is None:
                continue
            if line.startswith("ok"):
                self._ack()
                if line != "ok":
                    lines.append(line[2:].strip())
                if not self._outstanding:
                    return lines
                continue
            lines.append(line)
        return None

    def _send_action(self, cmd: str) -> list[str] | None:
        """Ações (pausar, retomar...) entram na fila mesmo com a impressora ocupada."""
        self._drain()
        if self._busy():
            self._write(cmd)  # vai ser executado depois do comando longo
            return None
        return self._command(cmd, ACTION_TIMEOUT)

    # ---- consulta --------------------------------------------------------------------------
    def _poll(self) -> PrinterStatus:
        self._ensure_open()
        self._drain()
        self._calib_step()
        if not self._info.firmware and not self._busy():
            self._handshake()
        if not self._busy():
            if self._command("M105", self.command_timeout) is not None:
                self._command("M27", self.command_timeout)
                if not self._printing or not self._file:
                    reply = self._command("M27 C", self.command_timeout)
                    if reply is not None and not any(ln.startswith("Current file:") for ln in reply):
                        self._file_open = None  # firmware antigo: não sabe dizer o arquivo aberto
                if self._printing or self._file_open:
                    for cmd in ("M220", "M221"):   # velocidade e fluxo atuais, para os ajustes
                        if cmd not in self.unknown and self._command(cmd, self.command_timeout) is None:
                            break
                self._run_after_cancel()
                self._restore_after_job()
        self._check_alive()
        return self._status()

    def _restore_after_job(self) -> None:
        """Velocidade e fluxo mudados pelo Vigia voltam a 100% quando a impressão acaba.

        O Marlin guarda o M220/M221 para a próxima impressão se o G-code inicial não os zerar.
        """
        if not self._restore or self._printing or self._file_open is not False or self._busy():
            return
        for cmd in sorted(self._restore):
            log.info("fim da impressão em %s: %s S100", self.port, cmd)
            if self._command(f"{cmd} S100", self.command_timeout) is None:
                return
            self._restore.discard(cmd)
            if cmd == "M220":
                self._speed = 100
            else:
                self._flow = 100

    def _run_after_cancel(self) -> None:
        """Comandos do perfil para depois do cancelamento, só quando ele terminou de verdade."""
        if not self._after_cancel_due:
            return
        if time.monotonic() - self._after_cancel_due > AFTER_CANCEL_LIMIT:
            log.warning("cancelamento em %s não terminou a tempo; não mandei %s", self.port, self.after_cancel)
            self._after_cancel_due = 0.0
            return
        if self._printing or self._file_open is not False or self._busy():
            return  # o arquivo ainda está aberto ou a impressora está fazendo a rotina de fim
        self._after_cancel_due = 0.0
        for cmd in self.after_cancel:
            log.info("depois do cancelamento em %s: %s", self.port, cmd)
            self._command(cmd, ACTION_TIMEOUT)

    def _check_alive(self) -> None:
        now = time.monotonic()
        if not self._ever_rx:
            if self._outstanding and now - self._oldest_sent > self.command_timeout:
                self._close()
                raise PrinterError(
                    f"a impressora em {self.port} não respondeu; confira se ela está ligada e a "
                    f"velocidade ({self.baudrate} baud)")
            return
        if self._busy() and now - self._last_rx > SILENCE_LIMIT:
            self._close()
            raise PrinterError("a impressora parou de responder pelo USB")

    def _status(self) -> PrinterStatus:
        nozzle, nozzle_t, bed, bed_t = self._temps
        st = PrinterStatus(nozzle=nozzle, nozzle_target=nozzle_t, bed=bed, bed_target=bed_t)
        if self._host_action == "paused" and (self._printing or self._file_open):
            st.state = PAUSED      # a impressora avisou (//action:paused)
        elif self._printing:
            st.state = PRINTING
        elif self._file_open:
            st.state = PAUSED      # arquivo aberto sem imprimir: é assim que o Marlin 2.0 pausa
        elif self._file_open is None and self._paused_by_us:
            st.state = PAUSED      # firmware sem M27 C: confia no que o Vigia mandou
        elif self._outstanding and time.monotonic() - self._oldest_sent > self.command_timeout:
            # Presa num comando longo que não foi o Vigia que mandou: aquecendo no começo de uma
            # impressão do cartão, ou home/nivelamento pela tela. Firmwares sem relatório
            # automático do SD (a Ender 3 V3 SE) só dizem se é impressão quando voltam a responder.
            st.state = BUSY
        elif self._done:
            st.state = COMPLETED
        else:
            st.state = READY
        if st.active:
            st.file = self._file
            st.layer, st.layer_total = self._mark_layer, self._mark_total
            if self._sd and self._sd[1]:
                st.progress = round(100.0 * self._sd[0] / self._sd[1], 1)
        elif self._done:
            st.file = self._file
            st.progress = 100.0
        st.machine_status = "PRINTING" if self._printing else ("PAUSED" if st.state == PAUSED else
                                                              "DONE" if self._done else "IDLE")
        if self._calib and self._calib["running"]:
            st.state = BUSY    # calibrando: nada de pausar/ajustar
        st.speed, st.flow, st.fan = self._speed, self._flow, self._fan
        st.z_offset = round(self._z_offset, 3)
        st.move_mode = "BUSY" if self._outstanding else ""
        st.raw = {"recent": list(self._recent[-10:])}
        return st

    # ---- interface do driver ---------------------------------------------------------------
    async def _run(self, fn, *args):
        async with self._lock:
            return await asyncio.to_thread(fn, *args)

    async def info(self) -> PrinterInfo:
        def _info():
            self._ensure_open()
            if not self._info.firmware and not self._busy():
                self._handshake()
            return self._info
        return await self._run(_info)

    async def status(self) -> PrinterStatus:
        return await self._run(self._poll)

    async def tick(self) -> None:
        """Só lê o que já chegou pela USB, sem mandar nada: pega a marcação de camada na hora."""
        if self._lock.locked() or self._ser is None or not self._ser.is_open:
            return

        def _tick():
            if self._ser is not None and self._ser.is_open:
                self._drain()
        with contextlib.suppress(PrinterError, serial.SerialException, OSError):
            await self._run(_tick)

    def layer_mark(self) -> tuple[int, int | None, int | None]:
        return self._mark_seq, self._mark_layer, self._mark_total

    async def pause(self) -> None:
        def _pause():
            self._ensure_open()
            self._send_action("M25")
            self._paused_by_us = True
        await self._run(_pause)

    async def resume(self) -> None:
        def _resume():
            self._ensure_open()
            self._send_action("M24")
            self._paused_by_us = False
            self._host_action = None
        await self._run(_resume)

    async def cancel(self) -> None:
        def _cancel():
            self._ensure_open()
            # Pausada, o Marlin não está "imprimindo do SD": o M524 só fecha o arquivo, sem desligar o
            # aquecimento nem rodar a rotina de cancelamento (visto na Ender 3 V3 SE). Então o Vigia
            # desliga os aquecedores e a ventoinha ele mesmo.
            was_paused = not self._printing and (self._file_open is True or self._paused_by_us)
            if "M524" not in self.unknown:
                self._send_action("M524")
                self._drain(0.3)
            if "M524" in self.unknown:
                self._send_action("M25")
                self._paused_by_us = True
                raise PrinterError(
                    "o firmware desta impressora não aceita cancelar pelo USB (M524). "
                    "Pausei a impressão; cancele na tela da impressora")
            self._paused_by_us = False
            if was_paused:
                for cmd in ("M104 S0", "M140 S0", "M107"):
                    self._send_action(cmd)
                n, _, b, _ = self._temps
                self._temps = (n, 0.0, b, 0.0)
                log.info("cancelada com a impressão pausada em %s: aquecimento desligado", self.port)
            if self.after_cancel:
                self._after_cancel_due = time.monotonic()
        await self._run(_cancel)

    # ---- calibração -------------------------------------------------------------------------
    def _calib_step(self) -> None:
        """Manda o próximo comando da calibração quando o anterior respondeu ``ok``."""
        c = self._calib
        if not c or not c["running"] or self._busy():
            return
        done, c["sent"] = c["sent"], None
        if done and done.startswith("M421") and any(ln.startswith("Error") for ln in c["lines"]):
            # um ponto foi recusado: não salva e recarrega a malha gravada (desfaz o que mudou na memória)
            c["queue"] = ["M501"]
            c["edit_error"] = next(ln for ln in c["lines"] if ln.startswith("Error"))
        elif done == "M501" and c.get("edit_error"):
            self._calib_finish(error=f"a impressora recusou a edição ({c['edit_error']}); nada foi salvo")
            return
        if done and done.startswith("M303") and not c.get("stopping"):
            pid = parse_pid(c["lines"])
            failed = next((ln for ln in c["lines"] if "autotune failed" in ln.lower()), "")
            if failed or pid is None:
                self._calib_finish(error=failed or "a impressora não informou o resultado")
                return
            c["result"] = pid
        if c["queue"]:
            cmd = c["queue"].pop(0)
            c["sent"] = cmd
            log.info("calibração (%s) em %s: %s", c["kind"], self.port, cmd)
            self._write(cmd)
            return
        if c.get("stopping"):
            self._calib_finish(error="interrompida")
        elif c["kind"] in ("leveling", "mesh", "mesh_edit"):
            mesh = parse_mesh(c["lines"])
            if mesh is None:
                self._calib_finish(error="não consegui ler a malha da mesa")
                return
            wrong = [(i, j) for i, j, z in c.get("points", [])
                     if j >= len(mesh["mesh"]) or i >= len(mesh["mesh"][j])
                     or mesh["mesh"][j][i] is None or abs(mesh["mesh"][j][i] - z) > 0.0015]
            if wrong:
                self._calib_finish(result=mesh, error=f"a malha lida não confere nos pontos {wrong}")
            else:
                self._calib_finish(result=mesh)
        else:
            self._calib_finish(result=c["result"])

    def _calib_finish(self, result=None, error: str = "") -> None:
        c = self._calib
        assert c is not None
        c.update(running=False, finished=time.time(), ok=not error, error=error, queue=[], sent=None)
        if result is not None:
            c["result"] = result
        log.info("calibração (%s) em %s: %s", c["kind"], self.port, error or "concluída")

    async def calibrate(self, kind: str, temp: float | None = None,
                        points: list[tuple[int, int, float]] | None = None) -> None:
        if kind not in (*CALIBRATION_KINDS, "mesh", "mesh_edit"):
            raise PrinterError(f"calibração desconhecida: {kind}")

        def _start():
            self._ensure_open()
            if self._calib and self._calib["running"]:
                raise PrinterError("já há uma calibração em andamento")
            if self._printing or self._file_open or self._busy():
                raise PrinterError("a impressora está ocupada")
            if kind == "leveling":
                queue = ["G28", "G29", "M500", "M420 V"]
            elif kind == "mesh":
                queue = ["M420 V"]   # só lê a malha salva
            elif kind == "mesh_edit":
                if not points:
                    raise PrinterError("nenhum ponto para mudar")
                # M421 muda um ponto só. Nunca G29 W: o G29 da Creality zera a malha inteira antes.
                queue = [f"M421 I{i} J{j} Z{z:.3f}" for i, j, z in points] + ["M500", "M420 V"]
            else:
                heater = 0 if kind == "pid_nozzle" else -1
                queue = [f"M303 E{heater} S{round(temp or 0)} C{PID_CYCLES} U1", "M500"]
            self._calib = {"kind": kind, "temp": temp, "queue": queue, "sent": None, "lines": [],
                           "running": True, "started": time.time(), "finished": None, "ok": None,
                           "error": "", "result": None, "progress": {"cycles": PID_CYCLES} if kind.startswith("pid") else {},
                           "points": [(int(i), int(j), round(float(z), 3)) for i, j, z in (points or [])]}
            self._calib_step()
        await self._run(_start)

    @property
    def caps(self) -> dict[str, bool]:
        """Recursos que o firmware anunciou no ``M115`` (vazio até a primeira conversa)."""
        return dict(self._caps)

    def calibration(self) -> dict | None:
        c = self._calib
        if c is None:
            return None
        return {k: c[k] for k in ("kind", "temp", "running", "started", "finished", "ok", "error", "result", "progress")}

    async def stop_calibration(self) -> None:
        def _stop():
            c = self._calib
            if not c or not c["running"]:
                raise PrinterError("não há calibração em andamento")
            if not c["kind"].startswith("pid"):
                raise PrinterError("o nivelamento não pode ser interrompido no meio; espere terminar")
            # M108 é lido na hora (EMERGENCY_PARSER) e faz o M303 desistir; depois desliga o aquecimento
            self._write("M108")
            c["stopping"] = True
            c["queue"] = ["M104 S0", "M140 S0"]
        await self._run(_stop)

    async def adjust(self, kind: str, value: float) -> None:
        def _adjust():
            self._ensure_open()
            if kind == "z":
                delta = round(value - self._z_offset, 3)
                if abs(delta) < 0.0005:
                    return
                # P0: o baby-step vale só agora, sem mexer no offset da sonda salvo na impressora
                cmd = f"M290 Z{delta:.3f} P0"
            elif kind == "fan":
                pwm = round(max(0.0, min(100.0, value)) * 255 / 100)
                cmd = f"M106 S{pwm}" if pwm else "M107"
            elif kind in _ADJUST_GCODE:
                cmd = f"{_ADJUST_GCODE[kind]} S{round(value)}"
            else:
                raise PrinterError(f"ajuste desconhecido: {kind}")
            word = cmd.split()[0]
            if word in self.unknown:
                raise PrinterError(f"o firmware desta impressora não aceita {word}")
            self._send_action(cmd)
            self._drain(0.3)
            if word in self.unknown:
                raise PrinterError(f"o firmware desta impressora não aceita {word}")
            # mostra o novo valor já, mesmo que a impressora esteja ocupada e o aplique depois
            n, nt, b, bt = self._temps
            if kind == "nozzle":
                self._temps = (n, float(round(value)), b, bt)
            elif kind == "bed":
                self._temps = (n, nt, b, float(round(value)))
            elif kind == "speed":
                self._speed = round(value)
                self._restore.add("M220")
            elif kind == "flow":
                self._flow = round(value)
                self._restore.add("M221")
            elif kind == "fan":
                self._fan = round(value)
            elif kind == "z":
                self._z_offset = round(value, 3)
            log.info("ajuste em %s: %s", self.port, cmd)
        await self._run(_adjust)

    async def close(self) -> None:
        def _close():
            if self._ser is not None and self._ser.is_open and not self._busy():
                with contextlib.suppress(Exception):
                    if self._caps.get("AUTOREPORT_TEMP"):
                        self._write("M155 S0")
                    if self._caps.get("AUTOREPORT_SD_STATUS"):
                        self._write("M27 S0")
            self._close()
        async with self._lock:
            await asyncio.to_thread(_close)

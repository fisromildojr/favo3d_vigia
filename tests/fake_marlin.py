"""Impressora Marlin falsa num pseudo-terminal (pty), para testar o driver USB sem a Ender.

Imita o Marlin 2.0 da Creality: ``M27`` diz ``Not SD printing`` também quando a impressão está
pausada, e só o ``M27 C`` mostra que o arquivo continua aberto.

Uso nos testes::

    fake = FakeMarlin(); fake.start()
    client = MarlinClient(fake.port)
    fake.start_print("Vaso.gcode")

Na linha de comando (para testar o painel)::

    uv run python -m tests.fake_marlin --print "Vaso.gcode" --seconds 300
"""
from __future__ import annotations

import os
import select
import threading
import time
import tty

# Resposta real da Ender 3 V3 SE (firmware Creality de nov/2024), capturada em 2026-11-04.
M115 = ("FIRMWARE_NAME:Marlin V1.0.9_F401 (Nov 15 2024 16:32:26) SOURCE_CODE_URL:github.com/MarlinFirmware/Marlin "
        "PROTOCOL_VERSION:1.0 MACHINE_TYPE:Ender-3 V3 SE EXTRUDER_COUNT:1 UUID:cede2a2f-41a2-4748-9b12-c55c62f367ff")
CAPS = [f"Cap:{c}" for c in (
    "SERIAL_XON_XOFF:0 BINARY_FILE_TRANSFER:0 EEPROM:1 VOLUMETRIC:1 AUTOREPORT_POS:0 AUTOREPORT_TEMP:1 "
    "PROGRESS:0 PRINT_JOB:1 AUTOLEVEL:1 RUNOUT:0 Z_PROBE:1 LEVELING_DATA:1 BUILD_PERCENT:0 SOFTWARE_POWER:0 "
    "TOGGLE_LIGHTS:0 CASE_LIGHT_BRIGHTNESS:0 EMERGENCY_PARSER:1 HOST_ACTION_COMMANDS:0 PROMPT_SUPPORT:0 SDCARD:1 "
    "REPEAT:0 SD_WRITE:1 AUTOREPORT_SD_STATUS:0 LONG_FILENAME:1 THERMAL_PROTECTION:1 MOTION_MODES:0 ARCS:1 "
    "BABYSTEPPING:1 CHAMBER_TEMPERATURE:0 COOLER_TEMPERATURE:0 MEATPACK:0").split()]
# Marlin genérico que também relata o cartão SD sozinho (M27 S).
CAPS_SD_AUTOREPORT = [c.replace("AUTOREPORT_SD_STATUS:0", "AUTOREPORT_SD_STATUS:1") for c in CAPS]


class FakeMarlin:
    def __init__(self, *, support_m524: bool = True, support_m27c: bool = True, autoreport: bool = True,
                 caps: list[str] | None = None, abort_seconds: float = 0.0, calib_seconds: float = 2.0,
                 pid_fail: bool = False):
        self.caps = CAPS if caps is None else caps
        # Creality: depois do M524 a impressora faz G28XY + G1 X0 Y215 sem responder, e só então
        # fecha o arquivo; M79 S4 mandado antes disso cancelaria de novo.
        self.abort_seconds = abort_seconds
        self._close_file_at = 0.0
        self.m79_too_early = False
        self.speed = 100          # M220
        self.flow = 100           # M221
        self.fan_pwm = 0          # M106/M107 (0-255)
        self.babystep = 0.0       # soma dos M290 Z
        self.probe_offset = -1.48  # o M290 sem P0 mexeria nisto
        # calibração: malha salva (resposta real da Ender do autor, 2026-11-04) e operações longas
        self.mesh = [[-0.469, -0.160, 0.138, 0.401], [-0.426, -0.183, 0.081, 0.347],
                     [-0.322, -0.135, 0.069, 0.280], [-0.160, -0.068, 0.050, 0.219]]
        self.saved_mesh = [row[:] for row in self.mesh]   # o que está na EEPROM
        self.calib_seconds = calib_seconds
        self.pid_fail = pid_fail
        self.saved = 0             # quantos M500
        self.homed = False
        self._deferred: dict | None = None   # comando longo: o "ok" só sai em ``at``
        self.support_m524 = support_m524
        self.support_m27c = support_m27c
        self.autoreport = autoreport
        self.commands: list[str] = []
        self.nozzle = [24.0, 0.0]
        self.bed = [23.0, 0.0]
        self.file = ""            # arquivo aberto ("" = nenhum)
        self.printing = False     # flag.sdprinting do Marlin
        self.pos = 0
        self.size = 1_000_000
        self.blocked_until = 0.0  # simula M190/G29: não responde "ok" até lá
        self._pending: list[str] = []
        self._auto_temp = 0
        self._auto_sd = 0
        self._last_auto = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.master = -1
        self.port = ""
        self.lock = threading.Lock()

    # ---- ciclo de vida -------------------------------------------------------------------
    def start(self) -> str:
        self.master, slave = os.openpty()
        tty.setraw(slave)
        self.port = os.ttyname(slave)
        self._slave = slave  # mantém o lado escravo aberto para o pty não fechar
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="fake-marlin")
        self._thread.start()
        return self.port

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        for fd in (self.master, getattr(self, "_slave", -1)):
            try:
                os.close(fd)
            except OSError:
                pass

    # ---- cenário -------------------------------------------------------------------------
    def start_print(self, name: str = "Vaso.gcode", size: int = 1_000_000) -> None:
        with self.lock:
            self.file, self.printing, self.pos, self.size = name, True, 0, size
            self.nozzle = [210.0, 210.0]
            self.bed = [60.0, 60.0]

    def advance(self, pct: float) -> None:
        with self.lock:
            self.pos = int(self.size * pct / 100)

    def finish(self) -> None:
        with self.lock:
            self.printing, self.pos = False, self.size
            self.file = ""
            self.nozzle[1] = self.bed[1] = 0.0
        self.emit("Done printing file")

    def pause_on_screen(self) -> None:
        with self.lock:
            self.printing = False

    def block(self, seconds: float) -> None:
        """A impressora fica presa num comando longo (aquecendo) e não responde ``ok``."""
        self.blocked_until = time.monotonic() + seconds

    def emit(self, line: str) -> None:
        os.write(self.master, (line + "\n").encode())

    # ---- protocolo -----------------------------------------------------------------------
    def _loop(self) -> None:
        buf = b""
        while not self._stop.is_set():
            try:
                ready, _, _ = select.select([self.master], [], [], 0.05)
            except (OSError, ValueError):
                return
            now = time.monotonic()
            if self._close_file_at and now >= self._close_file_at:
                with self.lock:
                    self.file, self._close_file_at = "", 0.0
            if ready:
                try:
                    data = os.read(self.master, 1024)
                except OSError:
                    return
                buf += data
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    line = raw.decode().strip()
                    if line:
                        self.commands.append(line)
                        if line == "M108" and self._deferred:   # EMERGENCY_PARSER: lido na hora
                            self._deferred["at"] = now
                            self._deferred["lines"] = []
                        self._pending.append(line)
            if self._deferred:
                d = self._deferred
                if now >= d["at"]:
                    self._deferred = None
                    for ln in d["lines"]:
                        self.emit(ln)
                    if d.get("then"):
                        d["then"]()
                    self.emit("ok")
                else:
                    if d.get("cycles"):
                        n = int((now - d["start"]) / ((d["at"] - d["start"]) / (d["cycles"] + 1)))
                        while d["shown"] < min(n, d["cycles"]):
                            d["shown"] += 1
                            self.emit(f" bias: 92 d: 92 min: {d['temp'] - 1.2:.2f} max: {d['temp'] + 1.1:.2f}")
                    self._autoreport(now, busy=True)
                continue
            if now < self.blocked_until:
                self._autoreport(now, busy=True)
                continue
            while self._pending:
                self._handle(self._pending.pop(0))
            self._autoreport(now)

    def _autoreport(self, now: float, busy: bool = False) -> None:
        if now - self._last_auto < 1.0:
            return
        self._last_auto = now
        if busy:
            self.emit("echo:busy: processing")
        if self._auto_temp:
            self.emit(f" T:{self.nozzle[0]:.2f} /{self.nozzle[1]:.2f} B:{self.bed[0]:.2f} /{self.bed[1]:.2f} @:0 B@:0 FAN0@:{self.fan_pwm}")
        if self._auto_sd:
            self.emit(self._sd_line())

    def _sd_line(self) -> str:
        with self.lock:
            return f"SD printing byte {self.pos}/{self.size}" if self.printing else "Not SD printing"

    def _handle(self, cmd: str) -> None:
        word, _, arg = cmd.partition(" ")
        word = word.upper()
        out: list[str] = []
        ok = "ok"
        if word == "M115":
            out = [M115, *self.caps]
        elif word == "M105":
            ok = f"ok T:{self.nozzle[0]:.2f} /{self.nozzle[1]:.2f} B:{self.bed[0]:.2f} /{self.bed[1]:.2f} @:0 B@:0 FAN0@:{self.fan_pwm}"
        elif word == "M155" and self.autoreport:
            self._auto_temp = int(arg[1:] or 0) if arg.startswith("S") else 0
        elif word == "M27":
            if arg.startswith("S") and self.autoreport:
                self._auto_sd = int(arg[1:] or 0)
            elif arg.startswith("C") and self.support_m27c:
                with self.lock:
                    out = [f"Current file: {self._short()} {self.file}" if self.file else "Current file: (no file)"]
            else:
                out = [self._sd_line()]
        elif word == "M25":
            with self.lock:
                self.printing = False
        elif word == "M24":
            with self.lock:
                if self.file:
                    self.printing = True
        elif word == "M524" and self.support_m524:
            with self.lock:
                if not self.printing:
                    # pausada: IS_SD_PRINTING() é falso e o Marlin só faz card.closefile(),
                    # sem desligar aquecedores (visto na Ender 3 V3 SE)
                    self.file = ""
                else:
                    self.printing = False
                    self.nozzle[1] = self.bed[1] = 0.0
                    if self.abort_seconds:
                        # presa na rotina de fim na primeira metade; na segunda já responde, mas o
                        # arquivo ainda não fechou (o pior caso para mandar o M79 S4 cedo demais)
                        now = time.monotonic()
                        self.blocked_until = now + self.abort_seconds / 2
                        self._close_file_at = now + self.abort_seconds
                    else:
                        self.file = ""
        elif word in ("M104", "M140") and arg.startswith("S"):
            with self.lock:
                (self.nozzle if word == "M104" else self.bed)[1] = float(arg[1:])
        elif word == "M220":
            if arg.startswith("S"):
                self.speed = int(arg[1:])
            else:
                out = [f"FR:{self.speed}%"]
        elif word == "M221":
            if arg.startswith("S"):
                self.flow = int(arg[1:])
            else:
                out = [f"echo:E0 Flow: {self.flow}%"]
        elif word == "M106":
            self.fan_pwm = int(arg[1:]) if arg.startswith("S") else 255
        elif word == "M107":
            self.fan_pwm = 0
        elif word == "M290":
            params = dict((p[0], p[1:]) for p in arg.split() if p)
            if "Z" in params:
                dz = max(-2.0, min(2.0, float(params["Z"])))
                self.babystep += dz
                if params.get("P", "1") != "0":
                    self.probe_offset += dz
            else:
                out = [f"echo:Probe Offset Z{self.probe_offset:.2f}"]
        elif word == "G28":
            self.homed = True
            self._deferred = {"at": time.monotonic() + self.calib_seconds / 4, "lines": []}
            return
        elif word == "G29":
            if not self.homed:
                out = ["echo:Home XYZ first"]
            else:
                def new_mesh():
                    self.mesh = [[round(v * 0.5, 3) for v in row] for row in self.mesh]
                self._deferred = {"at": time.monotonic() + self.calib_seconds, "lines": [], "then": new_mesh}
                return
        elif word == "M421":
            params = dict((p[0], p[1:]) for p in arg.split() if p)
            i, j = int(params.get("I", -1)), int(params.get("J", -1))
            if "Z" in params and 0 <= j < len(self.mesh) and 0 <= i < len(self.mesh[0]):
                self.mesh[j][i] = round(float(params["Z"]), 3)
            else:
                out = ["Error:Mesh X or Y index out of range"]
        elif word == "M501":
            self.mesh = [row[:] for row in self.saved_mesh]
            out = ["echo:V86 stored settings retrieved (668 bytes; crc 12345)"]
        elif word == "M500":
            self.saved_mesh = [row[:] for row in self.mesh]
            self.saved += 1
            out = ["echo:Settings Stored (668 bytes; crc 12345)"]
        elif word == "M420" and "V" in arg:
            out = ["Bilinear Leveling Grid:", "      0      1      2      3"]
            out += [f"{y:2d} " + " ".join(f"{v:+.3f}" for v in row) for y, row in enumerate(self.mesh)]
            out += ["Subdivided with CATMULL ROM Leveling Grid:", "        0        1",
                    " 0 -0.46900 -0.40691", "echo:Bed Leveling ON", "echo:Fade Height 10.00"]
        elif word == "M303":
            params = dict((p[0], p[1:]) for p in arg.split() if p)
            temp = float(params.get("S", 200))
            now = time.monotonic()
            if self.pid_fail:
                lines = ["PID Autotune start", "PID Autotune failed! Temperature too high"]
            else:
                lines = [" Ku: 34.55 Tu: 29.40", " Classic PID ", " Kp: 20.73 Ki: 1.41 Kd: 76.15",
                         "PID Autotune finished! Put the last Kp, Ki and Kd constants from below into Configuration.h",
                         "#define DEFAULT_Kp 20.73", "#define DEFAULT_Ki 1.41", "#define DEFAULT_Kd 76.15"]
            self.emit("PID Autotune start")
            self._deferred = {"at": now + self.calib_seconds, "start": now, "lines": lines[1:] if self.pid_fail else lines,
                              "cycles": 0 if self.pid_fail else int(params.get("C", 8)), "shown": 0, "temp": temp}
            return
        elif word == "M108":
            pass
        elif word == "M79":
            with self.lock:
                if self.file or self.printing:
                    self.m79_too_early = True
        else:
            out = [f'echo:Unknown command: "{cmd}"']
        for line in out:
            self.emit(line)
        self.emit(ok)

    def _short(self) -> str:
        base = "".join(c for c in self.file.upper() if c.isalnum())[:6] or "FILE"
        return f"{base}~1.GCO"


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Impressora Marlin falsa (pty) para testar o Vigia")
    ap.add_argument("--print", dest="print_file", default="")
    ap.add_argument("--seconds", type=float, default=300)
    args = ap.parse_args()
    fake = FakeMarlin()
    print(fake.start(), flush=True)
    if args.print_file:
        fake.start_print(args.print_file)
    t0 = time.time()
    try:
        while True:
            time.sleep(1)
            if fake.printing and args.print_file:
                pct = min(100.0, 100 * (time.time() - t0) / args.seconds)
                fake.advance(pct)
                if pct >= 100:
                    fake.finish()
    except KeyboardInterrupt:
        fake.stop()

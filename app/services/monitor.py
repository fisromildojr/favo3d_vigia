"""Acompanha cada impressora e transforma mudanças de estado em eventos.

``PrinterMonitor`` cuida de uma impressora (driver, câmeras, transições). ``Fleet`` mantém um monitor
por impressora configurada e os cria ou remove quando a configuração muda.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Awaitable, Callable

from app.config import ConfigStore, PrinterConfig
from app.i18n import t
from app.printer import base, profiles
from app.printer.flashforge import FlashforgeClient
from app.printer.flashforge_http import FlashforgeHttpClient
from app.printer.bambu import BambuClient
from app.printer.marlin import MarlinClient
from app.printer.moonraker import MoonrakerClient
from app.printer.screws import tilt as screw_tilt
from app.services import timelapse
from app.services.camera import Camera
from app.services.eta import Eta
from app.services.events import EventLog

log = logging.getLogger("vigia.monitor")

OFFLINE_AFTER = 3  # falhas seguidas até considerar a impressora fora do ar
FAST_TICK = 0.5    # timelapse por marcação do G-code: lê a USB a cada meio segundo
_render_lock: asyncio.Lock | None = None   # um vídeo montado por vez (máquinas fracas)
ACTIONS = ("pause", "resume", "cancel", "light_on", "light_off")

Listener = Callable[[dict, "PrinterMonitor"], Awaitable[None]]


def format_adjust(kind: str, value: float) -> str:
    if kind in ("nozzle", "bed"):
        return f"{value:.0f} °C"
    if kind == "z":
        return f"{value:+.2f} mm"
    return f"{value:.0f}%"


MESH_EDIT_LIMIT = 0.3   # mm que um ponto pode mudar na edição, em relação ao medido


def calibration_summary(cal: dict) -> str:
    r = cal.get("result") or {}
    if cal.get("kind") == "mesh_edit" and "range" in r:
        return f"Δ {r['range']:.2f} mm"

    if "range" in r:
        return f"Δ {r['range']:.2f} mm ({r['min']:+.2f} / {r['max']:+.2f})"
    if "kp" in r:
        return f"Kp {r['kp']:.2f} · Ki {r['ki']:.2f} · Kd {r['kd']:.2f}"
    return ""


def make_driver(cfg: PrinterConfig) -> base.Driver:
    if cfg.driver == "marlin":
        return MarlinClient(cfg.serial_port, cfg.baudrate, autoreport_seconds=int(cfg.poll_seconds),
                            after_cancel=profiles.after_cancel(cfg.profile))
    if cfg.driver == "moonraker":
        return MoonrakerClient(cfg.host, cfg.port, cfg.api_key)
    if cfg.driver == "bambu":
        return BambuClient(cfg.host, cfg.serial_number, cfg.access_code, cfg.mqtt_port)
    if cfg.lan_mode and cfg.check_code:
        tcp_port = None if profiles.lan_required(cfg.profile) else cfg.port
        return FlashforgeHttpClient(cfg.host, cfg.check_code, cfg.serial_number, cfg.http_port, tcp_port)
    return FlashforgeClient(cfg.host, cfg.port)


class PrinterMonitor:
    def __init__(self, store: ConfigStore, printer_id: str, events: EventLog,
                 listeners: list[Listener] | None = None, camera: Camera | None = None):
        self.store = store
        self.id = printer_id
        self.events = events
        self.listeners: list[Listener] = listeners if listeners is not None else []
        self.cameras: dict[str, Camera] = {}       # id -> câmera, na ordem da configuração
        self._no_camera = camera or Camera()       # sem câmera configurada (os testes põem uma falsa)
        self.status: base.PrinterStatus | None = None
        self.info: base.PrinterInfo | None = None
        self.online = False
        self.last_error = ""
        self.last_poll = 0.0
        self.job_started_at: float | None = None
        self._fails = 0
        self._offline_emitted = False
        self._driver: base.Driver | None = None
        self._calib_reported: float | None = None
        self.last_mesh: dict | None = None    # última malha lida da impressora (nivelar, ver ou editar)
        self._driver_key: tuple | None = None
        self._pending_by: tuple[str, str, float] | None = None
        self._wake = asyncio.Event()
        self.recorder = timelapse.Recorder(store.data_dir / "timelapse", printer_id)
        self._mark_seq = 0          # última marcação de camada já tratada (contador do driver)
        self._job_result = ""       # "finished"/"cancelled" da impressão que acabou de terminar
        self._max_progress = 0.0
        self.eta = Eta()            # tempo restante da impressão em andamento
        self._tasks: set[asyncio.Task] = set()

    # ---- configuração ----------------------------------------------------------------------
    @property
    def cfg(self) -> PrinterConfig | None:
        return self.store.config.printer(self.id)

    # ---- câmeras --------------------------------------------------------------------------
    @property
    def camera(self) -> Camera:
        """Câmera principal: a primeira da configuração."""
        return next(iter(self.cameras.values()), self._no_camera)

    def camera_by_id(self, camera_id: str | None) -> Camera | None:
        """Câmera pelo id; sem id, a principal."""
        return self.cameras.get(camera_id) if camera_id else self.camera

    def working_cameras(self) -> list[Camera]:
        cams = list(self.cameras.values()) or [self._no_camera]
        return [c for c in cams if c.ok]

    def photo(self, quality: int = 80) -> bytes | None:
        """Foto para os avisos: da principal; se ela estiver sem imagem, da primeira que tiver."""
        for cam in [self.camera, *self.working_cameras()]:
            if cam.ok and (data := cam.jpeg(quality)):
                return data
        return None

    def camera_name(self, cam: Camera, index: int | None = None) -> str:
        if cam.cfg and cam.cfg.name.strip():
            return cam.cfg.name.strip()
        if index is None:
            index = list(self.cameras.values()).index(cam) if cam in self.cameras.values() else 0
        return t(self.store.config.language, "cam.name", n=index + 1)

    def _timelapse_camera(self) -> tuple[str, Camera]:
        """Câmera do timelapse: a da gravação em andamento (não troca no meio) ou a escolhida."""
        s = self.recorder.session
        cfg = self.cfg
        cid = s.get("camera", "") if s else (cfg.timelapse.camera if cfg else "")
        if cid in self.cameras:
            return cid, self.cameras[cid]
        return next(iter(self.cameras), ""), self.camera

    async def apply_cameras(self, factory) -> None:
        """Liga, ajusta e desliga as câmeras conforme a configuração."""
        cfg = self.cfg
        wanted = list(cfg.cameras) if cfg else []
        ids = {c.id for c in wanted}
        for cid in [cid for cid in self.cameras if cid not in ids]:
            cam = self.cameras.pop(cid)
            await asyncio.to_thread(cam.stop)
        cams: dict[str, Camera] = {}
        link = (cfg.host, cfg.access_code, cfg.camera_port) if cfg and cfg.driver == "bambu" else None
        for c in wanted:
            cam = self.cameras.get(c.id) or factory()
            cam.link = link   # câmera da própria Bambu (fonte "bambu"): IP e código vêm daqui
            await asyncio.to_thread(cam.apply, c)
            cams[c.id] = cam
        self.cameras = cams

    async def stop_cameras(self) -> None:
        for cam in [*self.cameras.values(), self._no_camera]:
            await asyncio.to_thread(cam.stop)

    def cameras_snapshot(self) -> list[dict]:
        return [{**cam.status(), "name": self.camera_name(cam, i), "main": i == 0}
                for i, cam in enumerate(self.cameras.values())]

    @property
    def name(self) -> str:
        cfg = self.cfg
        if cfg and cfg.name.strip():
            return cfg.name.strip()
        if self.info and (self.info.name or self.info.machine_type):
            return self.info.name or self.info.machine_type
        return profiles.name(cfg.profile, self.store.config.language) if cfg else "?"

    @property
    def capabilities(self) -> dict[str, bool]:
        cfg = self.cfg
        return profiles.capabilities(cfg.profile) if cfg else dict(profiles.DEFAULT_CAPABILITIES)

    async def driver(self) -> base.Driver:
        cfg = self.cfg
        if cfg is None:
            raise base.PrinterError("impressora removida")
        key = cfg.connection_key()
        if self._driver is None or key != self._driver_key:
            await self.close_driver()
            self._driver = make_driver(cfg)
            self._driver_key = key
            self._mark_seq = 0
            self.info = None
            self.status = None
            self.online = False
            self._fails = 0
            self._offline_emitted = False
        return self._driver

    async def close_driver(self) -> None:
        drv, self._driver = self._driver, None
        if drv is not None:
            with contextlib.suppress(Exception):
                await drv.close()

    def wake(self) -> None:
        self._wake.set()

    # ---- laço ------------------------------------------------------------------------------
    async def run(self) -> None:
        try:
            while (cfg := self.cfg) is not None:
                if cfg.configured:
                    try:
                        await self.poll_once()
                    except Exception:  # nunca deixa o laço morrer
                        log.exception("erro inesperado ao consultar %s", self.name)
                await self._wait(cfg.poll_seconds)
                self._wake.clear()
        finally:
            await self.close_driver()

    async def _wait(self, seconds: float) -> None:
        """Espera até a próxima consulta; gravando timelapse por marcação, lê a USB no meio."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while (remaining := deadline - loop.time()) > 0:
            fast = self._fast_tick()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=min(remaining, FAST_TICK) if fast else remaining)
                return
            except asyncio.TimeoutError:
                pass
            if fast:
                try:
                    await self._driver.tick()
                    await self._timelapse_marks()
                except Exception:
                    log.debug("leitura rápida falhou", exc_info=True)

    def _fast_tick(self) -> bool:
        return bool(self.recorder.recording and self._driver is not None and self._driver.layer_mark() is not None
                    and self.status and self.status.state == base.PRINTING)

    async def poll_once(self) -> None:
        try:
            drv = await self.driver()
            if self.info is None or not (self.info.name or self.info.firmware):
                self.info = await drv.info()
            new = await drv.status()
        except base.PrinterError as e:
            self.last_error = str(e)
            self._fails += 1
            if self._fails >= OFFLINE_AFTER and not self._offline_emitted and self.status is not None:
                self.online = False
                self._offline_emitted = True
                await self.emit("offline", error=str(e), was_active=self.status.active)
            elif self._fails >= OFFLINE_AFTER:
                self.online = False
            return

        self.last_poll = time.time()
        self.last_error = ""
        self._fails = 0
        self.online = True
        if self._offline_emitted:
            self._offline_emitted = False
            await self.emit("online")

        prev, self.status = self.status, new
        self.eta.update(time.time(), new.state, new.progress)
        if prev is None or (prev.machine_status, prev.move_mode, prev.file) != (
            new.machine_status, new.move_mode, new.file
        ):
            # Estado bruto: ajuda a mapear o firmware de cada modelo.
            log.info("%s: MachineStatus=%s MoveMode=%s arquivo=%r progresso=%s", self.name,
                     new.machine_status, new.move_mode, new.file, new.progress)
        await self._transitions(prev, new)
        await self._check_calibration()
        try:
            await self._timelapse_step(prev, new)
        except Exception:
            log.exception("timelapse de %s falhou", self.name)

    async def _transitions(self, prev: base.PrinterStatus | None, new: base.PrinterStatus) -> None:
        if prev is None:
            # Vigia ligou com uma impressão em andamento: acompanha sem avisar o início.
            if new.active:
                self.job_started_at = None
            return
        if new.active:
            self._max_progress = max(self._max_progress, new.progress or 0)
        if prev.state == new.state and prev.file == new.file:
            return
        data = {"file": new.file}
        if new.state == base.PRINTING and not prev.active:
            self._job_result = ""
        if new.state == base.PRINTING and not prev.active:
            self.job_started_at = time.time()
            await self.emit("started", layers=new.layer_total, **data)
        elif new.state == base.PRINTING and prev.state == base.PRINTING:
            # trocou de arquivo sem passar por "pronta" (ou o nome só apareceu agora)
            if prev.file:
                self.job_started_at = time.time()
                await self.emit("started", layers=new.layer_total, **data)
        elif new.state == base.PAUSED and prev.state == base.PRINTING:
            await self.emit("paused", by=self._by("pause"), progress=prev.progress, layer=prev.layer, **data)
        elif new.state == base.PRINTING and prev.state == base.PAUSED:
            await self.emit("resumed", by=self._by("resume"), **data)
        elif prev.active and new.state == base.COMPLETED:
            self._job_result = "finished"
            await self.emit("finished", duration=self._duration(), file=prev.file or new.file)
        elif prev.active and new.state in (base.READY, base.BUSY):
            # BUSY: arquivo fechado e a impressora fazendo a rotina de fim (estacionar, esfriar)
            # A consulta pode pular o 100%: vale o maior progresso visto, a menos que o
            # cancelamento tenha sido pedido pelo Vigia.
            cancel_requested = bool(self._pending_by and self._pending_by[0] == "cancel")
            if not cancel_requested and max(prev.progress or 0, new.progress or 0) >= 99:
                self._job_result = "finished"
                await self.emit("finished", duration=self._duration(), file=prev.file)
            else:
                self._job_result = "cancelled"
                await self.emit("cancelled", by=self._by("cancel"), progress=prev.progress, file=prev.file)
        elif new.state == base.ERROR:
            await self.emit("error", machine_status=new.machine_status, **data)
        if not new.active:
            self.job_started_at = None
            self._max_progress = 0.0

    # ---- timelapse --------------------------------------------------------------------------
    def _new_mark(self) -> tuple[int, int | None, int | None] | None:
        """Marcação de camada que chegou desde a última olhada (``None`` se nenhuma)."""
        mark = self._driver.layer_mark() if self._driver else None
        if mark is None or mark[0] == self._mark_seq:
            return None
        self._mark_seq = mark[0]
        return mark

    async def _timelapse_marks(self) -> None:
        mark = self._new_mark()
        if mark is None:
            return
        await asyncio.to_thread(self.recorder.note_marks, mark[1], mark[2])
        rec = self.recorder
        if rec.recording and self.status and self.status.state == base.PRINTING:
            if rec.session["mode"] != "marks":
                await asyncio.to_thread(rec.switch_mode, "marks")
            await self._capture(layer=mark[1], total=mark[2])

    async def _capture(self, layer: int | None = None, total: int | None = None) -> None:
        jpeg = await asyncio.to_thread(self._timelapse_camera()[1].jpeg, timelapse.JPEG_QUALITY)
        await asyncio.to_thread(self.recorder.capture, jpeg, layer, total)

    async def _timelapse_step(self, prev: base.PrinterStatus | None, new: base.PrinterStatus) -> None:
        rec = self.recorder
        cfg = self.cfg
        tl = cfg.timelapse if cfg else None
        if prev is None:
            # Vigia ligou: gravações que ficaram de uma impressão que já acabou viram vídeo agora
            for folder in await asyncio.to_thread(rec.unfinished):
                meta = timelapse._read_json(folder) or {}
                if not (new.active and meta.get("file") == new.file):
                    rec.session = meta
                    self._finish_recording("unknown")
        if rec.recording:
            s = rec.session
            changed_job = bool(new.active and new.file and s.get("file") and new.file != s["file"])
            if not new.active or changed_job or not (tl and tl.enabled):
                # pausada continua a mesma gravação (new.active); qualquer outra coisa encerra
                self._finish_recording(self._job_result or ("finished" if new.state == base.COMPLETED else "unknown"))
        if not (tl and tl.enabled and new.state == base.PRINTING and self._timelapse_camera()[1].ok):
            await self._timelapse_marks()   # mesmo sem gravar, registra que o G-code tem a marcação
            return
        mark_driver = self._driver is not None and self._driver.layer_mark() is not None
        if not rec.recording:
            mode = "layers" if self.capabilities.get("layers") else "interval"
            if not await asyncio.to_thread(rec.begin, new.file, self.name, mode, self._timelapse_camera()[0]):
                return
        await self._timelapse_marks()
        s = rec.session
        if s is None:
            return
        now = time.time()
        if s["mode"] == "layers" and new.layer is not None:
            if new.layer >= 1 and new.layer != s["last_layer"]:
                await self._capture(layer=new.layer, total=new.layer_total)
        elif s["mode"] == "interval" or (s["mode"] == "layers" and new.layer is None and not mark_driver):
            if now - s["last_capture"] >= tl.interval_seconds:
                await self._capture()

    def _finish_recording(self, result: str) -> None:
        folder = self.recorder.end(result)
        if folder is None:
            return
        task = asyncio.create_task(self._render(folder), name=f"timelapse-{self.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _render(self, folder) -> None:
        global _render_lock
        if _render_lock is None:
            _render_lock = asyncio.Lock()
        meta = timelapse._read_json(folder / "meta.json") or {}
        cfg = self.cfg
        fps = cfg.timelapse.fps if cfg else 30
        self.recorder.rendering += 1
        try:
            async with _render_lock:
                info = await asyncio.to_thread(timelapse.render, folder, fps)
        except Exception as e:
            log.exception("não consegui montar o timelapse de %s", self.name)
            await self.emit("timelapse_failed", file=meta.get("file", ""), error=str(e))
            return
        finally:
            self.recorder.rendering -= 1
        await self.emit("timelapse_ready", file=info["file"], video=info["id"], frames=info["frames"],
                        seconds=info["seconds"], mode=info["mode"], result=info["result"])

    def timelapse_snapshot(self) -> dict:
        cfg = self.cfg
        rec = self.recorder
        s = rec.session
        st = rec.state()
        return {
            **(cfg.timelapse.model_dump() if cfg else {}),
            "recording": rec.recording,
            "frames": s["frames"] if s else 0,
            "mode": s["mode"] if s else None,
            "rendering": rec.rendering > 0,
            "error": rec.error,
            # Marlin: a camada só vem pela marcação no G-code do fatiador
            "needs_marks": bool(cfg and cfg.driver == "marlin" and not self.capabilities.get("layers")),
            "marks_at": st.get("marks_at"),
            "mark_line": timelapse.MARK_LINE,
        }

    def _by(self, action: str) -> str:
        p = self._pending_by
        if p and p[0] == action and time.time() - p[2] < 60:
            self._pending_by = None
            return p[1]
        return "printer"

    def _duration(self) -> float | None:
        return round(time.time() - self.job_started_at) if self.job_started_at else None

    async def emit(self, kind: str, **data) -> dict:
        data = {"printer_id": self.id, "printer": self.name, **data}
        event = self.events.add(kind, **data)
        log.info("evento %s %s", kind, data)
        for listener in list(self.listeners):
            try:
                await listener(event, self)
            except Exception:
                log.exception("falha ao avisar o evento %s", kind)
        return event

    # ---- comandos --------------------------------------------------------------------------
    async def command(self, action: str, by: str = "panel") -> None:
        """``action``: pause, resume, cancel, light_on, light_off."""
        if action not in ACTIONS:
            raise ValueError(action)
        if action.startswith("light") and not self.capabilities.get("light"):
            raise base.PrinterError("esta impressora não tem luz controlável")
        drv = await self.driver()
        if action in ("pause", "resume", "cancel"):
            self._pending_by = (action, by, time.time())
        if action == "pause":
            await drv.pause()
        elif action == "resume":
            await drv.resume()
        elif action == "cancel":
            await drv.cancel()
        else:
            await drv.light(action == "light_on")
        await asyncio.sleep(0.5)
        self.wake()

    @property
    def adjustments(self) -> dict[str, dict]:
        cfg = self.cfg
        if not cfg:
            return {}
        opts = profiles.adjust(cfg.profile)
        if cfg.lan_mode and cfg.driver == "flashforge":
            opts.update(profiles.lan_adjust(cfg.profile))
        return opts

    async def adjust(self, kind: str, value: float, by: str = "panel") -> float:
        """Ajuste durante a impressão. Devolve o valor aplicado (o ``z`` é o total desta impressão)."""
        limits = self.adjustments.get(kind)
        if limits is None:
            raise base.Refused(f"{self.name} não aceita esse ajuste")
        if not (self.status and self.status.active):
            raise base.Refused(f"{self.name} não está imprimindo")
        value = round(float(value), 3) if kind == "z" else float(round(float(value)))
        if limits.get("levels"):   # Bambu: só os níveis da impressora (o mais perto)
            value = float(min(limits["levels"], key=lambda lvl: abs(lvl - value)))
        lo, hi = limits["min"], limits["max"]
        if not lo - 1e-9 <= value <= hi + 1e-9:
            raise base.Refused(f"valor fora do limite ({lo} a {hi})")
        drv = await self.driver()
        await drv.adjust(kind, value)
        await self.emit("adjusted", setting=kind, value=value, shown=format_adjust(kind, value), by=by)
        self.wake()
        return value

    # ---- calibração ----------------------------------------------------------------------
    @property
    def calibrations(self) -> dict[str, dict]:
        cfg = self.cfg
        opts = profiles.calibrate(cfg.profile) if cfg else {}
        need = opts.get("leveling", {}).get("needs_cap")
        caps = getattr(self._driver, "caps", {}) if self._driver else {}
        if need and not caps.get(need):
            opts.pop("leveling", None)    # firmware sem nivelamento automático
        return opts

    def calibration(self) -> dict | None:
        return self._driver.calibration() if self._driver else None

    def screws(self) -> dict | None:
        """Sugestão de ajuste dos parafusos a partir da última malha lida."""
        cfg = self.cfg
        sc = profiles.bed_screws(cfg.profile) if cfg else None
        if not (sc and self.last_mesh):
            return None
        return screw_tilt(self.last_mesh["mesh"], sc)

    async def calibrate(self, kind: str, temp: float | None = None, by: str = "panel",
                        points: list[tuple[int, int, float]] | None = None) -> None:
        opts = self.calibrations
        allowed = kind in opts or (kind in ("mesh", "mesh_edit") and "leveling" in opts)
        if not allowed:
            raise base.Refused(f"{self.name} não faz essa calibração pelo Vigia")
        st = self.status
        if not (self.online and st and st.state in (base.READY, base.COMPLETED)):
            raise base.Refused(f"{self.name} precisa estar ligada e parada (sem imprimir)")
        cur = self.calibration()
        if cur and cur["running"]:
            raise base.Refused("já há uma calibração em andamento")
        if kind.startswith("pid"):
            lim = opts[kind]
            temp = float(round(float(temp if temp is not None else lim["default"])))
            if not lim["min"] <= temp <= lim["max"]:
                raise base.Refused(f"temperatura fora do limite ({lim['min']} a {lim['max']} °C)")
        else:
            temp = None
        if kind == "mesh_edit":
            points = self._check_mesh_edit(points or [])
        drv = await self.driver()
        await drv.calibrate(kind, temp, points)
        self._calib_reported = None
        if kind not in ("mesh", "mesh_edit"):
            await self.emit("calibration_started", calibration=kind, temp=temp, by=by)
        self.wake()

    def _check_mesh_edit(self, points: list) -> list[tuple[int, int, float]]:
        """Cada ponto muda no máximo ``MESH_EDIT_LIMIT`` em relação à malha lida da impressora."""
        ref = self.last_mesh and self.last_mesh.get("mesh")
        if not ref:
            raise base.Refused("leia a malha salva antes de editar")
        if not points or len(points) > sum(len(r) for r in ref):
            raise base.Refused("nenhum ponto para mudar")
        clean = []
        for i, j, z in points:
            i, j, z = int(i), int(j), round(float(z), 3)
            if not (0 <= j < len(ref) and 0 <= i < len(ref[j])) or ref[j][i] is None:
                raise base.Refused(f"ponto fora da malha ({i}, {j})")
            if abs(z - ref[j][i]) > MESH_EDIT_LIMIT + 1e-9:
                raise base.Refused(f"ponto ({i}, {j}) mudaria mais de {MESH_EDIT_LIMIT} mm; meça de novo")
            clean.append((i, j, z))
        return clean

    async def stop_calibration(self, by: str = "panel") -> None:
        drv = await self.driver()
        await drv.stop_calibration()
        self.wake()

    async def _check_calibration(self) -> None:
        cal = self.calibration()
        if not cal or cal["running"] or self._calib_reported == cal["started"]:
            return
        self._calib_reported = cal["started"]
        if cal["result"] and "mesh" in cal["result"]:
            self.last_mesh = cal["result"]
        if cal["kind"] == "mesh":
            return
        if cal["ok"]:
            await self.emit("calibrated", calibration=cal["kind"], temp=cal["temp"],
                            summary=calibration_summary(cal), result=cal["result"])
        else:
            await self.emit("calibration_failed", calibration=cal["kind"], temp=cal["temp"], error=cal["error"])

    async def test(self) -> tuple[base.PrinterInfo, base.PrinterStatus]:
        """Testa a conexão usando o driver deste monitor (a porta USB não pode ser aberta duas vezes)."""
        drv = await self.driver()
        info = await drv.info()
        status = await drv.status()
        self.info = info if (info.name or info.firmware) else self.info
        return info, status

    def eta_snapshot(self) -> dict:
        """Tempo restante: o da impressora quando ela informa; senão, a estimativa do Vigia."""
        now = time.time()
        st = self.status
        if st and st.active and st.remaining is not None and (st.remaining > 0 or (st.progress or 0) >= 99):
            running = st.state == base.PRINTING and not st.remaining_frozen
            return {"remaining": round(st.remaining), "finish_at": round(now + st.remaining) if running else None,
                    "calculating": False, "source": "printer"}
        return {**self.eta.snapshot(now), "source": "vigia"}

    def snapshot(self) -> dict:
        cfg = self.cfg
        return {
            "id": self.id,
            "name": self.name,
            "profile": cfg.profile if cfg else "",
            "profile_name": profiles.name(cfg.profile, self.store.config.language) if cfg else "",
            "driver": cfg.driver if cfg else "",
            "connection": cfg.connection_label() if cfg else "",
            "configured": bool(cfg and cfg.configured),
            "capabilities": self.capabilities,
            "adjust": self.adjustments,
            "calibrate": self.calibrations,
            "calibration": self.calibration(),
            "mesh": self.last_mesh,
            "screws": self.screws(),
            "online": self.online,
            "error": self.last_error,
            "last_poll": self.last_poll,
            "info": self.info.to_dict() if self.info else None,
            "status": self.status.to_dict() if self.status else None,
            "job_started_at": self.job_started_at,
            "eta": self.eta_snapshot(),
            "camera": {**self.camera.status(), "name": self.camera_name(self.camera, 0)},  # a principal
            "cameras": self.cameras_snapshot(),
            "timelapse": self.timelapse_snapshot(),
        }


class Fleet:
    """Um ``PrinterMonitor`` por impressora configurada."""

    def __init__(self, store: ConfigStore, events: EventLog, camera_factory=Camera):
        self.store = store
        self.events = events
        self.camera_factory = camera_factory
        self.listeners: list[Listener] = []
        self.monitors: dict[str, PrinterMonitor] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self.running = False

    def ordered(self) -> list[PrinterMonitor]:
        return [self.monitors[p.id] for p in self.store.config.printers if p.id in self.monitors]

    def get(self, printer_id: str) -> PrinterMonitor | None:
        return self.monitors.get(printer_id)

    async def sync(self) -> None:
        """Acompanha a configuração: cria monitores novos, remove os apagados e aplica as câmeras."""
        wanted = {p.id: p for p in self.store.config.printers}
        for pid in [pid for pid in self.monitors if pid not in wanted]:
            mon = self.monitors.pop(pid)
            task = self._tasks.pop(pid, None)
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            await mon.close_driver()
            await mon.stop_cameras()
        for pid in wanted:
            mon = self.monitors.get(pid)
            if mon is None:
                mon = self.monitors[pid] = PrinterMonitor(self.store, pid, self.events, self.listeners,
                                                          self.camera_factory())
            await mon.apply_cameras(self.camera_factory)
            if self.running and pid not in self._tasks:
                self._tasks[pid] = asyncio.create_task(mon.run(), name=f"monitor-{pid}")
            mon.wake()

    async def start(self) -> None:
        self.running = True
        await self.sync()

    async def stop(self) -> None:
        self.running = False
        tasks, self._tasks = self._tasks, {}
        for task in tasks.values():
            task.cancel()
        for task in tasks.values():
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for mon in self.monitors.values():
            await mon.close_driver()
            await mon.stop_cameras()

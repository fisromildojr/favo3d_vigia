"""Captura da câmera numa thread própria; guarda sempre o quadro mais recente.

Fontes aceitas em ``CameraConfig.source``:
- webcam USB: ``/dev/video0`` (ou só ``0``);
- câmera IP: ``rtsp://...``, ``http://.../stream.mjpg``;
- arquivo de vídeo (útil para testes): toca em laço na velocidade configurada.

No Docker o ``/dev`` do computador fica montado em ``/hostdev`` (veja ``app/devices.py``) para que
uma webcam plugada depois de o container subir também apareça. A configuração guarda sempre o
caminho ``/dev/videoN``.
"""
from __future__ import annotations

import glob
import logging
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from app import devices
from app.config import CameraConfig

log = logging.getLogger("vigia.camera")

SYS_V4L = Path("/sys/class/video4linux")
STALE_SECONDS = 10.0
STREAM_MAX_WIDTH = 1280
STREAM_QUALITY = 75

_ROTATE = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}


def list_devices() -> list[dict]:
    """Webcams de captura visíveis (ignora os nós de metadados que o UVC também cria)."""
    found = []
    for path in sorted(glob.glob(f"{devices.DEV_DIR}/video*"), key=lambda p: int(p.rsplit("video", 1)[1] or 0)):
        node = os.path.basename(path)
        sysdir = SYS_V4L / node
        index = (sysdir / "index").read_text().strip() if (sysdir / "index").exists() else "0"
        if index != "0":
            continue
        name = (sysdir / "name").read_text().strip() if (sysdir / "name").exists() else node
        found.append({"source": f"/dev/{node}", "name": name})
    return found


def _resolve(source: str) -> tuple[object, int | None, bool]:
    """Devolve (argumento do VideoCapture, backend, é_arquivo)."""
    source = source.strip()
    if source.isdigit():
        source = f"/dev/video{source}"
    if source.startswith("/dev/video"):
        return devices.host_path(source), cv2.CAP_V4L2, False
    is_file = "://" not in source and os.path.isfile(source)
    return source, None, is_file


class Camera:
    def __init__(self):
        self.cfg: CameraConfig | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._frame_id = 0
        self._frame_ts = 0.0
        self._jpeg: dict[tuple, tuple[int, bytes]] = {}  # (qualidade, largura) -> (quadro, bytes)
        self.error = ""
        self.resolution: tuple[int, int] | None = None

    # ---- ciclo de vida -------------------------------------------------------------------
    def apply(self, cfg: CameraConfig) -> None:
        if self.cfg is not None and cfg.model_dump() == self.cfg.model_dump() and self._alive():
            return
        self.stop()
        self.cfg = cfg.model_copy()
        if cfg.enabled and cfg.source.strip():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="camera", daemon=True)
            self._thread.start()
        else:
            self.error = ""

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._thread = None
        with self._lock:
            self._frame = None
            self._jpeg = {}
        self.resolution = None

    def _alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ---- captura ---------------------------------------------------------------------------
    def _open(self, cfg: CameraConfig):
        arg, backend, is_file = _resolve(cfg.source)
        cap = cv2.VideoCapture(arg, backend) if backend is not None else cv2.VideoCapture(arg)
        if backend == cv2.CAP_V4L2:
            # MJPG permite 720p/1080p a 30 fps pelo USB 2.0; sem isso muitas webcams caem para 5 fps
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.height)
            cap.set(cv2.CAP_PROP_FPS, cfg.fps)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap, is_file

    def _transform(self, frame: np.ndarray, cfg: CameraConfig) -> np.ndarray:
        if cfg.rotate in _ROTATE:
            frame = cv2.rotate(frame, _ROTATE[cfg.rotate])
        if cfg.flip_h and cfg.flip_v:
            frame = cv2.flip(frame, -1)
        elif cfg.flip_h:
            frame = cv2.flip(frame, 1)
        elif cfg.flip_v:
            frame = cv2.flip(frame, 0)
        return frame

    def _loop(self) -> None:
        cfg = self.cfg
        assert cfg is not None
        while not self._stop.is_set():
            cap, is_file = self._open(cfg)
            if not cap.isOpened():
                self.error = f"não foi possível abrir {cfg.source}"
                cap.release()
                self._stop.wait(3)
                continue
            self.error = ""
            log.info("câmera aberta: %s", cfg.source)
            failures = 0
            interval = 1.0 / max(cfg.fps, 1)
            while not self._stop.is_set():
                t0 = time.monotonic()
                ok, frame = cap.read()
                if not ok or frame is None:
                    if is_file and failures == 0:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)  # vídeo de teste: recomeça
                        failures += 1
                        continue
                    self.error = "a câmera parou de enviar imagens"
                    break
                failures = 0
                frame = self._transform(frame, cfg)
                with self._lock:
                    self._frame = frame
                    self._frame_id += 1
                    self._frame_ts = time.time()
                self.resolution = (frame.shape[1], frame.shape[0])
                if is_file:
                    self._stop.wait(max(0.0, interval - (time.monotonic() - t0)))
            cap.release()
            self._stop.wait(2)

    # ---- leitura ---------------------------------------------------------------------------
    @property
    def ok(self) -> bool:
        return self._frame is not None and time.time() - self._frame_ts < STALE_SECONDS

    def frame(self) -> tuple[int, np.ndarray | None]:
        with self._lock:
            return self._frame_id, (None if self._frame is None else self._frame.copy())

    def jpeg(self, quality: int = 80, max_width: int | None = None) -> bytes | None:
        """Quadro atual em JPEG. ``max_width`` reduz a imagem (a transmissão ao vivo usa isso)."""
        if not self.ok:
            return None
        key = (quality, max_width)
        with self._lock:
            cached = self._jpeg.get(key)
            if cached and cached[0] == self._frame_id:
                return cached[1]
            frame_id, frame = self._frame_id, self._frame
        if max_width and frame.shape[1] > max_width:
            h = round(frame.shape[0] * max_width / frame.shape[1])
            frame = cv2.resize(frame, (max_width, h), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            return None
        data = buf.tobytes()
        with self._lock:
            self._jpeg[key] = (frame_id, data)
        return data

    def stream_jpeg(self) -> bytes | None:
        """Quadro para o painel ao vivo: no máximo STREAM_MAX_WIDTH px, para o navegador acompanhar
        câmeras 1080p (duas transmissões Full HD a 15 fps travavam o Chrome num quadro a cada 5 s)."""
        return self.jpeg(STREAM_QUALITY, STREAM_MAX_WIDTH)

    def status(self) -> dict:
        cfg = self.cfg
        return {
            "id": cfg.id if cfg else "",
            "name": cfg.name if cfg else "",
            "enabled": bool(cfg and cfg.enabled and cfg.source.strip()),  # sem fonte = desligada
            "source": cfg.source if cfg else "",
            "ok": self.ok,
            "error": self.error,
            "resolution": list(self.resolution) if self.resolution else None,
        }

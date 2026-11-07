"""Captura da câmera numa thread própria; guarda sempre o quadro mais recente.

Fontes aceitas em ``CameraConfig.source``:
- webcam USB: ``/dev/video0`` (ou só ``0``);
- câmera IP: ``rtsp://...``, ``http://.../stream.mjpg``;
- ``bambu``: a câmera da própria Bambu Lab A1 (porta 6000); o IP e o código vêm da impressora
  (``Camera.link``), para o código de acesso nunca ficar na fonte salva;
- arquivo de vídeo (útil para testes): toca em laço na velocidade configurada.

No Docker o ``/dev`` do computador fica montado em ``/hostdev`` (veja ``app/devices.py``) para que
uma webcam plugada depois de o container subir também apareça. A configuração guarda sempre o
caminho ``/dev/videoN``.
"""
from __future__ import annotations

import glob
import logging
import os
import socket
import ssl
import struct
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

BAMBU_SOURCE = "bambu"
BAMBU_CAMERA_PORT = 6000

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


class BambuCapture:
    """Câmera das Bambu A1/P1 na porta 6000, com a mesma interface usada do ``cv2.VideoCapture``.

    TLS sem conferir o certificado (é da Bambu e não bate com o IP); o cliente manda 80 bytes
    (cabeçalho ``<IIII`` 0x40, 0x3000, 0, 0 + usuário ``bblp`` e código de acesso em 32 bytes cada) e a
    impressora responde em laço com 16 bytes (os 4 primeiros = tamanho) seguidos de um JPEG.
    """

    def __init__(self, host: str, code: str, port: int = BAMBU_CAMERA_PORT, timeout: float = 10.0):
        self._sock: ssl.SSLSocket | None = None
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            raw = socket.create_connection((host, port), timeout=timeout)
            self._sock = ctx.wrap_socket(raw, server_hostname=host)
            auth = (struct.pack("<IIII", 0x40, 0x3000, 0, 0) + b"bblp".ljust(32, b"\0")
                    + code.encode().ljust(32, b"\0"))
            self._sock.sendall(auth)
        except (OSError, ssl.SSLError) as e:
            log.info("câmera da Bambu %s:%s: %s", host, port, e)
            self.release()

    def isOpened(self) -> bool:  # noqa: N802 (mesma interface do OpenCV)
        return self._sock is not None

    def _recv(self, n: int) -> bytes | None:
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf)) if self._sock else b""
            if not chunk:
                return None
            buf += chunk
        return bytes(buf)

    def read(self) -> tuple[bool, np.ndarray | None]:
        try:
            head = self._recv(16)
            if not head:
                return False, None
            size = struct.unpack("<I", head[:4])[0]
            if not 0 < size < 10_000_000:
                return False, None
            data = self._recv(size)
        except (OSError, ssl.SSLError):
            return False, None
        if not data:
            return False, None
        frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        return (frame is not None), frame

    def set(self, *_args) -> bool:
        return False

    def release(self) -> None:
        sock, self._sock = self._sock, None
        if sock:
            try:
                sock.close()
            except OSError:
                pass


class Camera:
    def __init__(self):
        self.cfg: CameraConfig | None = None
        self.link: tuple[str, str, int] | None = None   # (IP, código, porta) da Bambu: fonte "bambu"
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._frame_id = 0
        self._frame_ts = 0.0
        self._jpeg: dict[tuple, tuple[int, bytes]] = {}  # (qualidade, largura) -> (quadro, bytes)
        self.error = ""
        self.resolution: tuple[int, int] | None = None
        self._applied_link: tuple[str, str, int] | None = None

    # ---- ciclo de vida -------------------------------------------------------------------
    def apply(self, cfg: CameraConfig) -> None:
        if (self.cfg is not None and cfg.model_dump() == self.cfg.model_dump() and self._alive()
                and self.link == self._applied_link):
            return
        self.stop()
        self.cfg = cfg.model_copy()
        self._applied_link = self.link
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
        if cfg.source.strip() == BAMBU_SOURCE:
            host, code, port = self._applied_link or ("", "", BAMBU_CAMERA_PORT)
            return BambuCapture(host, code, port), False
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
                self.error = ("não foi possível abrir a câmera da impressora (porta 6000)"
                              if cfg.source.strip() == BAMBU_SOURCE else f"não foi possível abrir {cfg.source}")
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

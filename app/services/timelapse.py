"""Timelapse: uma foto por camada durante a impressão e um vídeo MP4 no fim.

De onde vem a camada:

- **impressoras que informam a camada** (Flashforge pela rede): foto quando o número da camada muda;
- **Marlin pelo USB** (Ender 3 V3 SE): a impressora não informa a camada, então o fatiador põe no
  G-code de troca de camada a linha ``M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]`` e a
  impressora devolve esse texto pela USB (``app/printer/marlin.py``);
- **sem camada** (o G-code não tem a marcação): uma foto a cada ``interval_seconds``. Se a marcação
  aparecer no meio, as fotos por tempo (aquecimento, começo) são descartadas e vale a camada.

Tudo fica em ``DATA_DIR/timelapse/<impressora>/``: a gravação em andamento numa pasta com as fotos e
um ``meta.json`` (assim ela continua se o Vigia reiniciar no meio da impressão) e, no fim, o vídeo,
uma miniatura e o ``.json`` com os dados. Os vídeos mais antigos são apagados sozinhos.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

import cv2

log = logging.getLogger("vigia.timelapse")

MIN_FRAMES = 10                   # menos que isso não vira vídeo
MAX_FRAMES = 6000                 # trava de segurança (a 30 s por foto, 50 h de impressão)
KEEP_PER_PRINTER = 30             # vídeos guardados por impressora
MIN_FREE_BYTES = 1_000_000_000    # não começa nem continua com menos de 1 GB livre
HOLD_SECONDS = 1.5                # o vídeo para na peça pronta por um instante
JPEG_QUALITY = 88
POSTER_WIDTH = 640
MARK_LINE = "M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]"

_ID = re.compile(r"^[0-9a-z]{1,32}_\d{8}-\d{6}$")


def ffmpeg_exe() -> str | None:
    """ffmpeg com H.264 do pacote ``imageio-ffmpeg``; sem ele, o vídeo sai em WebM pelo OpenCV."""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # pacote ausente ou binário que não roda nesta arquitetura
        return shutil.which("ffmpeg")


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


class Recorder:
    """Gravação de uma impressora. Não decide *quando* fotografar; quem decide é o monitor."""

    def __init__(self, root: Path, printer_id: str):
        self.dir = Path(root) / printer_id
        self.printer_id = printer_id
        self.session: dict | None = None
        self.error = ""
        self.rendering = 0
        self._state: dict | None = None

    # ---- estado salvo da impressora ---------------------------------------------------------
    @property
    def _state_path(self) -> Path:
        return self.dir / "state.json"

    def state(self) -> dict:
        if self._state is None:
            self._state = _read_json(self._state_path) or {}
        return self._state

    def note_marks(self, layer: int | None, total: int | None) -> None:
        """Lembra que o G-code desta impressora tem a marcação de camada (mostrado nas Configurações)."""
        st = self.state()
        if time.time() - st.get("marks_at", 0) < 60:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        self._state = {**st, "marks_at": time.time(), "marks_layer": layer, "marks_total": total}
        _write_json(self._state_path, self._state)

    # ---- gravação ---------------------------------------------------------------------------
    @property
    def recording(self) -> bool:
        return self.session is not None

    def _session_dir(self) -> Path:
        assert self.session is not None
        return self.dir / ("rec_" + self.session["id"].split("_", 1)[1])

    def _save_meta(self) -> None:
        _write_json(self._session_dir() / "meta.json", self.session)

    def free_bytes(self) -> int:
        self.dir.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(self.dir).free

    def begin(self, file: str, printer: str, mode: str, camera: str = "") -> bool:
        """Começa (ou continua, se o Vigia reiniciou no meio) a gravação da impressão de ``file``."""
        if self.session is not None:
            return True
        if (resumed := self.resume(file)) is not None:
            self.session = resumed
            log.info("timelapse de %s continua (%d fotos)", printer, resumed["frames"])
            return True
        if self.free_bytes() < MIN_FREE_BYTES:
            self.error = "disco quase cheio: o timelapse não começou"
            log.warning("%s: %s", printer, self.error)
            return False
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.session = {"id": f"{self.printer_id}_{stamp}", "printer_id": self.printer_id, "printer": printer,
                        "file": file, "started": time.time(), "frames": 0, "mode": mode, "camera": camera,
                        "last_capture": 0.0, "last_layer": None, "layers_total": None}
        self._session_dir().joinpath("frames").mkdir(parents=True, exist_ok=True)
        self._save_meta()
        self.error = ""
        log.info("timelapse de %s começou (%s): %s", printer, mode, file)
        return True

    def unfinished(self) -> list[Path]:
        return sorted(self.dir.glob("rec_*/meta.json")) if self.dir.exists() else []

    def resume(self, file: str) -> dict | None:
        for meta_path in reversed(self.unfinished()):
            meta = _read_json(meta_path)
            if meta and meta.get("file") == file:
                meta["frames"] = len(list((meta_path.parent / "frames").glob("*.jpg")))
                return meta
        return None

    def capture(self, jpeg: bytes | None, layer: int | None = None, total: int | None = None) -> bool:
        s = self.session
        if s is None or not jpeg or s["frames"] >= MAX_FRAMES:
            return False
        if s["frames"] % 50 == 0 and self.free_bytes() < MIN_FREE_BYTES // 2:
            self.error = "disco quase cheio: parei de tirar fotos"
            return False
        s["frames"] += 1
        (self._session_dir() / "frames" / f"{s['frames']:06d}.jpg").write_bytes(jpeg)
        s["last_capture"] = time.time()
        if layer is not None:
            s["last_layer"] = layer
        if total:
            s["layers_total"] = total
        self._save_meta()
        return True

    def switch_mode(self, mode: str) -> None:
        """A marcação de camada apareceu: descarta as fotos por tempo e passa a fotografar por camada."""
        s = self.session
        if s is None or s["mode"] == mode:
            return
        frames = self._session_dir() / "frames"
        for f in frames.glob("*.jpg"):
            f.unlink(missing_ok=True)
        s.update(mode=mode, frames=0, last_layer=None)
        self._save_meta()
        log.info("timelapse de %s: agora por camada (%s)", s["printer"], mode)

    def end(self, result: str) -> Path | None:
        """Fecha a gravação; devolve a pasta para montar o vídeo (ou ``None`` se não deu fotos)."""
        s, self.session = self.session, None
        if s is None:
            return None
        folder = self.dir / ("rec_" + s["id"].split("_", 1)[1])
        s.update(result=result, finished=time.time())
        if s["frames"] < MIN_FRAMES:
            shutil.rmtree(folder, ignore_errors=True)
            log.info("timelapse de %s descartado: só %d fotos", s["printer"], s["frames"])
            return None
        _write_json(folder / "meta.json", s)
        return folder


def render(folder: Path, fps: int = 30) -> dict:
    """Monta o vídeo de uma gravação fechada, grava miniatura e dados, e apaga as fotos.

    Roda numa thread (pode levar alguns minutos numa máquina fraca).
    """
    meta = _read_json(folder / "meta.json") or {}
    frames = sorted((folder / "frames").glob("*.jpg"))
    if len(frames) < MIN_FRAMES:
        shutil.rmtree(folder, ignore_errors=True)
        raise RuntimeError("fotos insuficientes")
    first = cv2.imread(str(frames[0]))
    if first is None:
        raise RuntimeError("não consegui ler as fotos")
    h, w = first.shape[:2]
    w, h = w - w % 2, h - h % 2
    base = folder.parent / meta["id"].split("_", 1)[1]
    exe = ffmpeg_exe()
    if exe:
        video = base.with_suffix(".mp4")
        vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
              f"tpad=stop_mode=clone:stop_duration={HOLD_SECONDS},format=yuv420p")
        cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-framerate", str(fps),
               "-i", str(folder / "frames" / "%06d.jpg"), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "23", "-movflags", "+faststart", str(video)]
        nice = (lambda: os.nice(10)) if hasattr(os, "nice") else None
        proc = subprocess.run(cmd, capture_output=True, text=True, preexec_fn=nice, timeout=3600)
        if proc.returncode != 0 or not video.exists():
            video.unlink(missing_ok=True)
            raise RuntimeError("ffmpeg falhou: " + (proc.stderr.strip().splitlines() or ["?"])[-1][:200])
    else:
        video = base.with_suffix(".webm")
        out = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"VP90"), fps, (w, h))
        if not out.isOpened():
            raise RuntimeError("não há codificador de vídeo disponível")
        last = None
        for f in frames:
            img = cv2.imread(str(f))
            if img is None:
                continue
            last = cv2.resize(img, (w, h)) if img.shape[1] != w or img.shape[0] != h else img
            out.write(last)
        for _ in range(int(HOLD_SECONDS * fps)):
            if last is not None:
                out.write(last)
        out.release()
    last_img = cv2.imread(str(frames[-1]))
    if last_img is not None:
        ph = round(last_img.shape[0] * POSTER_WIDTH / last_img.shape[1])
        cv2.imwrite(str(base.with_suffix(".jpg")), cv2.resize(last_img, (POSTER_WIDTH, ph), interpolation=cv2.INTER_AREA),
                    [cv2.IMWRITE_JPEG_QUALITY, 80])
    info = {k: meta.get(k) for k in ("id", "printer_id", "printer", "file", "started", "finished", "frames",
                                     "mode", "result", "layers_total")}
    info.update(video=video.name, fps=fps, seconds=round(len(frames) / fps + HOLD_SECONDS, 1),
                size=video.stat().st_size, width=w, height=h)
    _write_json(base.with_suffix(".json"), info)
    shutil.rmtree(folder, ignore_errors=True)
    prune(folder.parent)
    return info


def prune(printer_dir: Path, keep: int = KEEP_PER_PRINTER) -> None:
    for meta in sorted(printer_dir.glob("*-*.json"), reverse=True)[keep:]:
        delete_files(meta)


def delete_files(meta: Path) -> None:
    for ext in (".mp4", ".webm", ".jpg", ".json"):
        meta.with_suffix(ext).unlink(missing_ok=True)


class Library:
    """Vídeos prontos de todas as impressoras (para a página e a API)."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def all(self, printer_id: str | None = None) -> list[dict]:
        out = []
        if not self.root.exists():
            return out
        for d in self.root.iterdir():
            if not d.is_dir() or (printer_id and d.name != printer_id):
                continue
            for meta in d.glob("*-*.json"):
                info = _read_json(meta)
                if info and (meta.with_name(info.get("video", "")).exists()):
                    out.append(info)
        return sorted(out, key=lambda i: i.get("started") or 0, reverse=True)

    def _meta(self, video_id: str) -> Path | None:
        if not _ID.match(video_id):
            return None
        printer_id, stamp = video_id.split("_", 1)
        path = self.root / printer_id / f"{stamp}.json"
        return path if path.exists() else None

    def get(self, video_id: str) -> tuple[dict, Path, Path] | None:
        """``(dados, vídeo, miniatura)``"""
        meta = self._meta(video_id)
        info = _read_json(meta) if meta else None
        if not info:
            return None
        return info, meta.with_name(info["video"]), meta.with_suffix(".jpg")

    def delete(self, video_id: str) -> bool:
        meta = self._meta(video_id)
        if meta is None:
            return False
        delete_files(meta)
        return True

    def pending(self) -> list[Path]:
        """Gravações que ficaram para trás (o Vigia caiu no meio de uma impressão)."""
        if not self.root.exists():
            return []
        return sorted(p.parent for p in self.root.glob("*/rec_*/meta.json"))


with contextlib.suppress(Exception):  # o OpenCV não precisa de várias threads para JPEG
    cv2.setNumThreads(2)

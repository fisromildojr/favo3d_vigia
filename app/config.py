"""Configuração do Vigia, gravada em ``DATA_DIR/config.json``.

Na primeira inicialização o arquivo não existe: o sistema cria um com os valores padrão (e o que
vier de variáveis de ambiente, para quem quiser pré-preencher pelo docker-compose) e o painel
abre o assistente de configuração.

Versões do arquivo: 1 (v0.1, uma impressora em ``printer`` e uma câmera em ``camera``), 2 (v0.2,
lista ``printers``, cada uma com uma ``camera``) e 3 (lista ``cameras`` em cada impressora; a primeira
é a principal). As versões antigas são convertidas sozinhas ao carregar.
"""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import threading
from pathlib import Path

from pydantic import BaseModel, Field

from app.printer import profiles

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
LANGUAGES = ("pt-BR", "en")
CONFIG_VERSION = 3
MAX_CAMERAS = 4  # por impressora (a grade do painel tem no máximo 2 × 2)


def new_printer_id() -> str:
    return secrets.token_hex(4)


def new_camera_id() -> str:
    return secrets.token_hex(3)


class CameraConfig(BaseModel):
    id: str = Field(default_factory=new_camera_id)
    name: str = ""  # vazio = "Câmera 1", "Câmera 2"... (pela posição)
    enabled: bool = False
    # "/dev/video0", "0", "rtsp://...", "http://.../stream.mjpg" ou caminho de um vídeo (testes)
    source: str = ""
    width: int = 1280
    height: int = 720
    fps: int = Field(15, ge=1, le=30)
    rotate: int = 0  # 0, 90, 180, 270
    flip_h: bool = False
    flip_v: bool = False


class TimelapseConfig(BaseModel):
    enabled: bool = False
    interval_seconds: int = Field(30, ge=5, le=600)  # sem camada: uma foto a cada tanto
    fps: int = Field(30, ge=10, le=60)               # quadros por segundo do vídeo
    telegram: bool = True                            # manda o vídeo pronto no Telegram
    camera: str = ""                                 # id da câmera; vazio = a principal


class PrinterConfig(BaseModel):
    id: str = Field(default_factory=new_printer_id)
    name: str = ""                        # vazio = usa o nome que a impressora informa
    profile: str = profiles.DEFAULT_PROFILE
    # drivers de rede: "flashforge" (TCP 8899) e "moonraker" (Klipper, HTTP 7125)
    host: str = ""
    port: int = 8899
    api_key: str = ""           # moonraker com login: segredo, nunca sai pela API
    # driver "bambu" (A1/A1 mini, MQTT 8883): número de série (serial_number) e código de acesso
    access_code: str = ""       # segredo: nunca sai pela API
    mqtt_port: int = 8883
    camera_port: int = 6000     # câmera da impressora (fonte "bambu")
    # modo "Somente LAN" (API HTTP da Flashforge): código de acesso da tela da impressora
    lan_mode: bool = False
    check_code: str = ""        # segredo: nunca sai pela API
    serial_number: str = ""     # lido no ~M115 ao salvar
    http_port: int = 8898
    # driver "marlin" (USB)
    serial_port: str = ""
    baudrate: int = 115200
    poll_seconds: float = Field(5.0, ge=2.0, le=60.0)
    cameras: list[CameraConfig] = Field(default_factory=list)  # a primeira é a principal
    timelapse: TimelapseConfig = Field(default_factory=TimelapseConfig)

    @property
    def camera(self) -> CameraConfig | None:
        """Câmera principal (a primeira da lista)."""
        return self.cameras[0] if self.cameras else None

    def camera_by_id(self, camera_id: str) -> CameraConfig | None:
        return next((c for c in self.cameras if c.id == camera_id), None)

    @property
    def driver(self) -> str:
        return profiles.driver_of(self.profile)

    @property
    def configured(self) -> bool:
        if self.driver == "bambu":
            return bool(self.host and self.serial_number and self.access_code)
        return bool(self.serial_port if self.driver == "marlin" else self.host)

    def connection_key(self) -> tuple:
        """Muda quando é preciso reconectar."""
        if self.driver == "marlin":
            return ("marlin", self.serial_port, self.baudrate)
        if self.driver == "moonraker":
            return ("moonraker", self.host, self.port, self.api_key)
        if self.driver == "bambu":
            return ("bambu", self.host, self.mqtt_port, self.serial_number, self.access_code)
        if self.lan_mode:
            return ("flashforge-lan", self.host, self.port, self.http_port, self.check_code, self.serial_number)
        return ("flashforge", self.host, self.port)

    def connection_label(self) -> str:
        if self.driver == "marlin":
            return self.serial_port
        if self.driver == "bambu":
            return self.host
        if self.driver == "flashforge" and profiles.lan_required(self.profile):
            return f"{self.host}:{self.http_port}" if self.host else ""
        return f"{self.host}:{self.port}" if self.host else ""


class TelegramConfig(BaseModel):
    enabled: bool = False
    token: str = ""
    bot_username: str = ""
    chat_ids: list[int] = Field(default_factory=list)
    pairing_code: str = ""
    notify_start: bool = True
    notify_pause: bool = True
    notify_finish: bool = True
    notify_offline: bool = True
    send_photo: bool = True


class Config(BaseModel):
    version: int = CONFIG_VERSION
    setup_done: bool = False
    language: str = "pt-BR"
    printers: list[PrinterConfig] = Field(default_factory=list)
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)

    def printer(self, printer_id: str) -> PrinterConfig | None:
        return next((p for p in self.printers if p.id == printer_id), None)


def migrate(data: dict) -> dict:
    """Converte um ``config.json`` antigo para o formato atual (sem perder nada)."""
    if data.get("version", 1) < 2:
        old_printer = data.pop("printer", None) or {}
        old_camera = data.pop("camera", None) or {}
        printers = []
        if old_printer.get("host") or old_camera.get("source"):
            printers.append({
                "id": new_printer_id(),
                "profile": profiles.DEFAULT_PROFILE,
                "host": old_printer.get("host", ""),
                "port": old_printer.get("port", 8899),
                "poll_seconds": old_printer.get("poll_seconds", 5.0),
                "camera": old_camera,
            })
        data["printers"] = printers
        data["version"] = 2
    if data["version"] < 3:
        for p in data.get("printers", []):
            cam = p.pop("camera", None) or {}
            p["cameras"] = [{**cam, "id": new_camera_id()}] if (cam.get("source") or cam.get("enabled")) else []
        data["version"] = 3
    return data


def new_pairing_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _from_env() -> Config:
    cfg = Config()
    env = os.environ
    if env.get("VIGIA_LANGUAGE") in LANGUAGES:
        cfg.language = env["VIGIA_LANGUAGE"]
    printer = PrinterConfig()
    if env.get("PRINTER_PROFILE") and profiles.get(env["PRINTER_PROFILE"]):
        printer.profile = env["PRINTER_PROFILE"]
    if env.get("PRINTER_HOST"):
        printer.host = env["PRINTER_HOST"].strip()
    if env.get("PRINTER_SERIAL"):
        printer.serial_port = env["PRINTER_SERIAL"].strip()
    if env.get("CAMERA_SOURCE"):
        printer.cameras.append(CameraConfig(source=env["CAMERA_SOURCE"].strip(), enabled=True))
    if printer.configured:
        cfg.printers.append(printer)
    if env.get("TELEGRAM_TOKEN"):
        cfg.telegram.token = env["TELEGRAM_TOKEN"].strip()
        cfg.telegram.enabled = True
    cfg.telegram.pairing_code = new_pairing_code()
    return cfg


class ConfigStore:
    """Lê e grava a configuração de forma atômica (arquivo temporário + ``os.replace``)."""

    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "config.json"
        self._lock = threading.Lock()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            text = self.path.read_text("utf-8")
            version = json.loads(text).get("version", 1)
            self.config = Config.model_validate(migrate(json.loads(text)))
            if version < CONFIG_VERSION:
                backup = self.path.with_name(f"config.v{version}.json")
                if not backup.exists():  # cópia do original, por garantia (tem o token: 600)
                    backup.write_text(text, "utf-8")
                    with contextlib.suppress(OSError):
                        os.chmod(backup, 0o600)
                self._write(self.config)
        else:
            self.config = _from_env()
            self._write(self.config)

    def _write(self, cfg: Config) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg.model_dump(), indent=2, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)
        with contextlib.suppress(OSError):
            os.chmod(self.path, 0o600)  # guarda o token do Telegram

    def save(self, cfg: Config) -> Config:
        cfg = Config.model_validate(cfg.model_dump())  # revalida
        with self._lock:
            self._write(cfg)
            self.config = cfg
        return cfg

    def update(self, **sections) -> Config:
        """Atualiza seções parciais: ``update(telegram={"enabled": True}, language="en")``."""
        data = self.config.model_dump()
        for key, value in sections.items():
            if isinstance(value, dict) and isinstance(data.get(key), dict):
                data[key].update(value)
            else:
                data[key] = value
        return self.save(Config.model_validate(data))

    # ---- impressoras -------------------------------------------------------------------------
    def add_printer(self, printer: PrinterConfig) -> PrinterConfig:
        cfg = self.config.model_copy(deep=True)
        cfg.printers.append(printer)
        self.save(cfg)
        return self.config.printers[-1]

    def update_printer(self, printer_id: str, **fields) -> PrinterConfig:
        """Atualiza campos de uma impressora; seções (``timelapse``) são mescladas com as atuais."""
        data = self.config.model_dump()
        for p in data["printers"]:
            if p["id"] == printer_id:
                for key, value in fields.items():
                    if isinstance(value, dict) and isinstance(p.get(key), dict):
                        p[key].update(value)
                    else:
                        p[key] = value
                break
        else:
            raise KeyError(printer_id)
        self.save(Config.model_validate(data))
        return self.config.printer(printer_id)

    def remove_printer(self, printer_id: str) -> None:
        cfg = self.config.model_copy(deep=True)
        cfg.printers = [p for p in cfg.printers if p.id != printer_id]
        self.save(cfg)

    # ---- câmeras -----------------------------------------------------------------------------
    def save_camera(self, printer_id: str, fields: dict, camera_id: str | None = None) -> CameraConfig:
        """Cria (``camera_id=None``) ou atualiza uma câmera da impressora."""
        data = self.config.model_dump()
        p = next((x for x in data["printers"] if x["id"] == printer_id), None)
        if p is None:
            raise KeyError(printer_id)
        fields = {k: v for k, v in fields.items() if k != "id"}
        if camera_id is None:
            if len(p["cameras"]) >= MAX_CAMERAS:
                raise ValueError(f"no máximo {MAX_CAMERAS} câmeras por impressora")
            cam = CameraConfig(**fields).model_dump()
            p["cameras"].append(cam)
        else:
            cam = next((c for c in p["cameras"] if c["id"] == camera_id), None)
            if cam is None:
                raise KeyError(camera_id)
            cam.update(fields)
        self.save(Config.model_validate(data))
        return self.config.printer(printer_id).camera_by_id(cam["id"])

    def remove_camera(self, printer_id: str, camera_id: str) -> None:
        data = self.config.model_dump()
        p = next((x for x in data["printers"] if x["id"] == printer_id), None)
        if p is None or not any(c["id"] == camera_id for c in p["cameras"]):
            raise KeyError(camera_id)
        p["cameras"] = [c for c in p["cameras"] if c["id"] != camera_id]
        if p["timelapse"].get("camera") == camera_id:
            p["timelapse"]["camera"] = ""
        self.save(Config.model_validate(data))

    def make_main_camera(self, printer_id: str, camera_id: str) -> None:
        """Passa a câmera para o começo da lista (a principal: Telegram e painel com uma só)."""
        data = self.config.model_dump()
        p = next((x for x in data["printers"] if x["id"] == printer_id), None)
        cam = next((c for c in (p or {}).get("cameras", []) if c["id"] == camera_id), None)
        if cam is None:
            raise KeyError(camera_id)
        p["cameras"] = [cam] + [c for c in p["cameras"] if c["id"] != camera_id]
        self.save(Config.model_validate(data))

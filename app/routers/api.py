"""API JSON usada pelo painel (e por quem quiser integrar o Vigia a outra coisa)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app import __version__
from app.config import LANGUAGES, PrinterConfig, new_pairing_code
from app.devices import list_serial_ports
from app.printer import base, profiles
from app.printer.flashforge_http import FlashforgeHttpClient
from app.services.camera import list_devices
from app.services.monitor import make_driver
from app.services.telegram import TelegramError

router = APIRouter(prefix="/api")

ACTIONS = {
    "pausar": "pause",
    "retomar": "resume",
    "cancelar": "cancel",
    "luz-ligar": "light_on",
    "luz-desligar": "light_off",
}


def svc(request: Request):
    return request.app.state.svc


def masked_config(s) -> dict:
    cfg = s.store.config.model_dump()
    token = cfg["telegram"].pop("token")
    cfg["telegram"]["token_set"] = bool(token)
    cfg["telegram"]["token_hint"] = ("…" + token[-4:]) if token else ""
    for p in cfg["printers"]:
        p["driver"] = profiles.driver_of(p["profile"])
        p["check_code_set"] = bool(p.pop("check_code", ""))
        p["api_key_set"] = bool(p.pop("api_key", ""))
        p["access_code_set"] = bool(p.pop("access_code", ""))
    return cfg


def monitor_or_404(request: Request, printer_id: str):
    mon = svc(request).fleet.get(printer_id)
    if mon is None:
        raise HTTPException(404, "impressora não encontrada")
    return mon


@router.get("/health")
async def health():
    return {"ok": True, "version": __version__}


@router.get("/estado")
async def state(request: Request):
    s = svc(request)
    tg = s.store.config.telegram
    return {
        "version": __version__,
        "setup_done": s.store.config.setup_done,
        "language": s.store.config.language,
        "printers": [m.snapshot() for m in s.fleet.ordered()],
        "telegram": {
            "enabled": tg.enabled,
            "configured": bool(tg.token),
            "bot_username": tg.bot_username,
            "chats": len(tg.chat_ids),
            "error": s.bot.last_error,
        },
        "events": s.events.recent(15),
    }


@router.get("/eventos")
async def events(request: Request, limit: int = 50):
    return svc(request).events.recent(max(1, min(limit, 500)))


@router.get("/perfis")
async def printer_profiles(request: Request):
    return profiles.public(svc(request).store.config.language)


@router.get("/portas-seriais")
async def serial_ports():
    return await asyncio.to_thread(list_serial_ports)


# ---- configuração ------------------------------------------------------------------------
@router.get("/config")
async def get_config(request: Request):
    return masked_config(svc(request))


class GeneralIn(BaseModel):
    language: str


class PrinterIn(BaseModel):
    name: str = ""
    profile: str = profiles.DEFAULT_PROFILE
    host: str = ""
    port: int = Field(8899, ge=1, le=65535)
    serial_port: str = ""
    baudrate: int = Field(115200, ge=1200, le=2_000_000)
    poll_seconds: float = Field(5.0, ge=2.0, le=60.0)
    lan_mode: bool = False
    check_code: str | None = Field(None, max_length=32)  # None ou "" = mantém o salvo
    http_port: int = Field(8898, ge=1, le=65535)
    api_key: str | None = Field(None, max_length=128)  # Moonraker; None ou "" = mantém a salva
    serial_number: str = Field("", max_length=40)       # Bambu (na Flashforge vem sozinho)
    access_code: str | None = Field(None, max_length=32)  # Bambu; None ou "" = mantém o salvo
    mqtt_port: int = Field(8883, ge=1, le=65535)
    camera_port: int = Field(6000, ge=1, le=65535)


class PrinterTestIn(PrinterIn):
    id: str | None = None  # impressora já salva: o teste usa o driver dela


class CameraIn(BaseModel):
    enabled: bool
    name: str = Field("", max_length=40)
    source: str = ""
    width: int = 1280
    height: int = 720
    fps: int = Field(15, ge=1, le=30)
    rotate: int = 0
    flip_h: bool = False
    flip_v: bool = False


class TimelapseIn(BaseModel):
    enabled: bool
    interval_seconds: int = Field(30, ge=5, le=600)
    fps: int = Field(30, ge=10, le=60)
    telegram: bool = True
    camera: str = ""


class TelegramIn(BaseModel):
    enabled: bool
    token: str | None = None  # None = mantém o atual; "" = apaga
    notify_start: bool = True
    notify_pause: bool = True
    notify_finish: bool = True
    notify_offline: bool = True
    send_photo: bool = True


def _clean_printer(body: PrinterIn, saved: PrinterConfig | None = None) -> dict:
    if profiles.get(body.profile) is None:
        raise HTTPException(400, "modelo de impressora desconhecido")
    data = body.model_dump(exclude={"id"})
    _lan_fields(body, data, saved)
    data.update(name=body.name.strip(), host=body.host.strip(), serial_port=body.serial_port.strip())
    driver = profiles.driver_of(body.profile)
    data["api_key"] = _api_key(body, saved) if driver == "moonraker" else ""
    _bambu_fields(body, data, saved, driver)
    if driver == "marlin" and not data["serial_port"]:
        raise HTTPException(400, "escolha a porta USB da impressora")
    if driver == "flashforge" and not data["host"]:
        raise HTTPException(400, "informe o IP da impressora")
    if driver == "moonraker":
        host = data["host"].removeprefix("http://").removeprefix("https://").split("/")[0]
        if ":" in host and not host.startswith("[") and host.count(":") == 1:
            host, _, port = host.partition(":")  # colou "ip:porta"
            if port.isdigit():
                data["port"] = int(port)
        data["host"] = host
        if not host:
            raise HTTPException(400, "informe o endereço do Klipper (IP ou nome, como mainsailos.local)")
    return data


def _bambu_fields(body: PrinterIn, data: dict, saved: PrinterConfig | None, driver: str) -> None:
    """Bambu: IP, número de série e código de acesso (vazio mantém o salvo; nunca volta pela API)."""
    if driver != "bambu":
        data["access_code"] = ""
        return
    if not data["host"]:
        raise HTTPException(400, "informe o IP da impressora")
    serial = body.serial_number.strip().upper()
    if not serial or not serial.isalnum():
        raise HTTPException(400, "informe o número de série da impressora (aparece na tela, em Configurações)")
    code = (body.access_code or "").strip()
    if not code and saved and saved.driver == "bambu":
        code = saved.access_code
    if not code:
        raise HTTPException(400, "informe o código de acesso (aparece na tela da impressora, em Configurações › Rede)")
    if any(ch.isspace() for ch in code):
        raise HTTPException(400, "o código de acesso não tem espaços")
    data.update(serial_number=serial, access_code=code)


def _api_key(body: PrinterIn, saved: PrinterConfig | None) -> str:
    """Chave de API do Moonraker: vazio mantém a salva (a tela nunca recebe a chave de volta)."""
    key = (body.api_key or "").strip()
    if not key and saved and saved.driver == "moonraker":
        key = saved.api_key
    if any(ch.isspace() for ch in key):
        raise HTTPException(400, "a chave de API não tem espaços")
    return key


def _lan_fields(body: PrinterIn, data: dict, saved: PrinterConfig | None) -> None:
    """Modo Somente LAN: exige o código; vazio mantém o salvo; desligar apaga."""
    required = profiles.lan_required(body.profile)   # Creator 5: só a API, modo sempre ligado
    lan = (body.lan_mode or required) and profiles.driver_of(body.profile) == "flashforge" and profiles.lan_api(body.profile)
    data["lan_mode"] = bool(lan)
    if not lan:
        data.update(check_code="", serial_number="")
        return
    code = (body.check_code or "").strip()
    if not code and saved and saved.lan_mode:
        code = saved.check_code
    if not code:
        raise HTTPException(400, "informe o código de acesso (aparece na tela da impressora, junto do Somente LAN)")
    if any(ch.isspace() for ch in code):
        raise HTTPException(400, "o código de acesso não tem espaços")
    data["check_code"] = code
    data["serial_number"] = saved.serial_number if saved and saved.check_code == code else ""


async def _verify_lan(data: dict, saved: PrinterConfig | None) -> None:
    """Confere o código na impressora (só quando algo da conexão mudou) e guarda o número de série."""
    if not data.get("lan_mode"):
        return
    candidate = PrinterConfig(**{k: v for k, v in data.items() if k in PrinterConfig.model_fields})
    if saved and saved.lan_mode and saved.serial_number and saved.connection_key() == candidate.connection_key():
        return
    tcp_port = None if profiles.lan_required(candidate.profile) else candidate.port
    driver = FlashforgeHttpClient(candidate.host, candidate.check_code, "", candidate.http_port, tcp_port)
    try:
        data["serial_number"] = await driver.check()
    except base.PrinterError as e:
        raise HTTPException(400, f"não deu para ligar o modo Somente LAN: {e}") from e
    finally:
        await driver.close()


def _check_conflicts(s, data: dict, printer_id: str | None, camera_source: str | None = None,
                     camera_id: str | None = None) -> None:
    """A mesma porta USB não pode ser de duas impressoras, nem a mesma webcam de duas câmeras."""
    candidate = PrinterConfig(**{k: v for k, v in data.items() if k in PrinterConfig.model_fields})
    src = (camera_source or "").strip()
    for other in s.store.config.printers:
        name = s.fleet.get(other.id).name if s.fleet.get(other.id) else other.name
        if (src.startswith("/dev/") and any(c.enabled and c.source.strip() == src and c.id != camera_id
                                            for c in other.cameras)):
            if other.id == printer_id:
                raise HTTPException(400, "essa webcam já é usada por outra câmera desta impressora")
            raise HTTPException(400, f"essa webcam já é usada pela impressora {name}")
        if other.id == printer_id:
            continue
        if data and other.configured and other.connection_key() == candidate.connection_key():
            raise HTTPException(400, f"essa conexão já é usada pela impressora {name}")


@router.put("/config/geral")
async def put_general(body: GeneralIn, request: Request):
    if body.language not in LANGUAGES:
        raise HTTPException(400, "idioma inválido")
    s = svc(request)
    s.store.update(language=body.language)
    return masked_config(s)


@router.post("/impressoras")
async def add_printer(body: PrinterIn, request: Request):
    s = svc(request)
    data = _clean_printer(body)
    _check_conflicts(s, data, None)
    await _verify_lan(data, None)
    printer = s.store.add_printer(PrinterConfig(**data))
    await s.fleet.sync()
    return {"id": printer.id, "config": masked_config(s)}


@router.put("/impressoras/{printer_id}")
async def put_printer(printer_id: str, body: PrinterIn, request: Request):
    s = svc(request)
    saved = s.store.config.printer(printer_id)
    if saved is None:
        raise HTTPException(404, "impressora não encontrada")
    data = _clean_printer(body, saved)
    _check_conflicts(s, data, printer_id)
    await _verify_lan(data, saved)
    s.store.update_printer(printer_id, **data)
    await s.fleet.sync()
    return masked_config(s)


@router.delete("/impressoras/{printer_id}")
async def delete_printer(printer_id: str, request: Request):
    s = svc(request)
    if s.store.config.printer(printer_id) is None:
        raise HTTPException(404, "impressora não encontrada")
    s.store.remove_printer(printer_id)
    await s.fleet.sync()
    return masked_config(s)


def _camera_fields(s, printer_id: str, body: CameraIn, camera_id: str | None) -> dict:
    if body.rotate not in (0, 90, 180, 270):
        raise HTTPException(400, "rotação inválida")
    if s.store.config.printer(printer_id) is None:
        raise HTTPException(404, "impressora não encontrada")
    source = body.source.strip()
    if body.enabled:
        _check_conflicts(s, {}, printer_id, camera_source=source, camera_id=camera_id)
    return {**body.model_dump(), "source": source, "name": body.name.strip()}


def _camera_or_404(s, printer_id: str, camera_id: str):
    p = s.store.config.printer(printer_id)
    if p is None or p.camera_by_id(camera_id) is None:
        raise HTTPException(404, "câmera não encontrada")
    return p.camera_by_id(camera_id)


@router.post("/impressoras/{printer_id}/cameras")
async def add_camera(printer_id: str, body: CameraIn, request: Request):
    s = svc(request)
    fields = _camera_fields(s, printer_id, body, None)
    try:
        cam = s.store.save_camera(printer_id, fields)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    await s.fleet.sync()
    return {"id": cam.id, "config": masked_config(s)}


@router.put("/impressoras/{printer_id}/cameras/{camera_id}")
async def put_camera_by_id(printer_id: str, camera_id: str, body: CameraIn, request: Request):
    s = svc(request)
    _camera_or_404(s, printer_id, camera_id)
    s.store.save_camera(printer_id, _camera_fields(s, printer_id, body, camera_id), camera_id)
    await s.fleet.sync()
    return masked_config(s)


@router.delete("/impressoras/{printer_id}/cameras/{camera_id}")
async def delete_camera(printer_id: str, camera_id: str, request: Request):
    s = svc(request)
    _camera_or_404(s, printer_id, camera_id)
    s.store.remove_camera(printer_id, camera_id)
    await s.fleet.sync()
    return masked_config(s)


@router.post("/impressoras/{printer_id}/cameras/{camera_id}/principal")
async def main_camera(printer_id: str, camera_id: str, request: Request):
    s = svc(request)
    _camera_or_404(s, printer_id, camera_id)
    s.store.make_main_camera(printer_id, camera_id)
    await s.fleet.sync()
    return masked_config(s)


@router.put("/impressoras/{printer_id}/camera")
async def put_camera(printer_id: str, body: CameraIn, request: Request):
    """Câmera principal (cria se a impressora ainda não tiver nenhuma). Usado pelo assistente."""
    s = svc(request)
    p = s.store.config.printer(printer_id)
    main = p.camera if p else None
    fields = _camera_fields(s, printer_id, body, main.id if main else None)
    if main is None and not (body.enabled or fields["source"]):
        return masked_config(s)   # nada a criar
    s.store.save_camera(printer_id, fields, main.id if main else None)
    await s.fleet.sync()
    return masked_config(s)


@router.put("/impressoras/{printer_id}/timelapse")
async def put_timelapse(printer_id: str, body: TimelapseIn, request: Request):
    s = svc(request)
    if s.store.config.printer(printer_id) is None:
        raise HTTPException(404, "impressora não encontrada")
    p = s.store.config.printer(printer_id)
    if body.camera and p.camera_by_id(body.camera) is None:
        raise HTTPException(400, "câmera não encontrada")
    s.store.update_printer(printer_id, timelapse=body.model_dump())
    mon = s.fleet.get(printer_id)
    if mon:
        mon.wake()
    return masked_config(s)


@router.put("/config/telegram")
async def put_telegram(body: TelegramIn, request: Request):
    s = svc(request)
    current = s.store.config.telegram
    data = body.model_dump(exclude={"token"})
    if body.token is not None:
        token = body.token.strip()
        if token and token != current.token:
            try:
                data["bot_username"] = await s.bot.validate_token(token)
            except TelegramError as e:
                raise HTTPException(400, f"token recusado pelo Telegram: {e}") from e
            data.update(token=token, chat_ids=[], pairing_code=new_pairing_code())
        elif not token:
            data.update(token="", bot_username="", chat_ids=[], enabled=False)
    s.store.update(telegram=data)
    return masked_config(s)


@router.post("/configuracao/concluir")
async def finish_setup(request: Request):
    s = svc(request)
    s.store.update(setup_done=True)
    return {"ok": True}


# ---- impressoras ---------------------------------------------------------------------------
@router.post("/impressoras/testar")
async def test_printer(body: PrinterTestIn, request: Request):
    s = svc(request)
    saved = s.store.config.printer(body.id) if body.id else None
    data = _clean_printer(body, saved)
    candidate = PrinterConfig(**data)
    mon = s.fleet.get(body.id) if body.id else None
    try:
        if saved and mon and saved.connection_key() == candidate.connection_key():
            info, status = await mon.test()
        else:
            _check_conflicts(s, data, body.id)
            if saved and mon and saved.driver == "marlin":
                await mon.close_driver()  # libera a porta antiga enquanto testa a nova
            driver = make_driver(candidate)
            try:
                info = await driver.info()
                status = await driver.status()
            finally:
                await driver.close()
    except base.PrinterError as e:
        raise HTTPException(400, str(e)) from e
    return {"info": info.to_dict(), "status": status.to_dict()}


class AdjustIn(BaseModel):
    kind: str = Field(pattern="^(nozzle|bed|speed|flow|fan|z)$")
    value: float


@router.post("/impressoras/{printer_id}/ajustar")
async def printer_adjust(printer_id: str, body: AdjustIn, request: Request):
    mon = monitor_or_404(request, printer_id)
    try:
        value = await mon.adjust(body.kind, body.value, by="panel")
    except base.Refused as e:
        raise HTTPException(409, str(e)) from e
    except base.PrinterError as e:
        raise HTTPException(502, str(e)) from e
    return {"ok": True, "value": value}


class MeshPoint(BaseModel):
    i: int = Field(ge=0, le=15)
    j: int = Field(ge=0, le=15)
    z: float = Field(ge=-2, le=2)


class CalibrateIn(BaseModel):
    kind: str = Field(pattern="^(leveling|pid_nozzle|pid_bed|mesh|mesh_edit)$")
    temp: float | None = None
    points: list[MeshPoint] | None = Field(default=None, max_length=256)


@router.post("/impressoras/{printer_id}/calibrar")
async def printer_calibrate(printer_id: str, body: CalibrateIn, request: Request):
    mon = monitor_or_404(request, printer_id)
    try:
        points = [(p.i, p.j, p.z) for p in body.points] if body.points else None
        await mon.calibrate(body.kind, body.temp, by="panel", points=points)
    except base.Refused as e:
        raise HTTPException(409, str(e)) from e
    except base.PrinterError as e:
        raise HTTPException(502, str(e)) from e
    return {"ok": True}


@router.post("/impressoras/{printer_id}/calibrar/parar")
async def printer_calibrate_stop(printer_id: str, request: Request):
    mon = monitor_or_404(request, printer_id)
    try:
        await mon.stop_calibration()
    except base.PrinterError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True}


@router.post("/impressoras/{printer_id}/{acao}")
async def printer_action(printer_id: str, acao: str, request: Request):
    action = ACTIONS.get(acao)
    if action is None:
        raise HTTPException(404, "ação desconhecida")
    mon = monitor_or_404(request, printer_id)
    try:
        await mon.command(action, by="panel")
    except base.PrinterError as e:
        raise HTTPException(502, str(e)) from e
    return {"ok": True}


# ---- câmera --------------------------------------------------------------------------------
@router.get("/camera/dispositivos")
async def camera_devices():
    return await asyncio.to_thread(list_devices)


def _live_camera(request: Request, printer_id: str, camera_id: str | None):
    camera = monitor_or_404(request, printer_id).camera_by_id(camera_id)
    if camera is None:
        raise HTTPException(404, "câmera não encontrada")
    return camera


@router.get("/impressoras/{printer_id}/foto.jpg")
async def camera_snapshot(printer_id: str, request: Request, camera: str | None = None,
                          largura: int | None = Query(None, ge=160, le=3840)):
    """Foto da câmera (``?camera=<id>``; sem id, a principal). ``largura`` reduz a imagem."""
    cam = _live_camera(request, printer_id, camera)
    data = await asyncio.to_thread(cam.jpeg, 80 if largura else 90, largura)
    if data is None:
        raise HTTPException(503, "câmera indisponível")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/impressoras/{printer_id}/ao-vivo")
async def camera_stream(printer_id: str, request: Request, camera: str | None = None):
    camera = _live_camera(request, printer_id, camera)

    async def frames():
        while not await request.is_disconnected():
            data = await asyncio.to_thread(camera.stream_jpeg)
            if data:
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
            fps = camera.cfg.fps if camera.cfg else 10
            await asyncio.sleep(1.0 / max(fps, 1))

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store"})


# ---- timelapses ----------------------------------------------------------------------------
@router.get("/timelapses")
async def timelapses(request: Request, impressora: str | None = None):
    s = svc(request)
    items = await asyncio.to_thread(s.library.all, impressora)
    names = {m.id: m.name for m in s.fleet.ordered()}
    for it in items:
        it["printer"] = names.get(it.get("printer_id"), it.get("printer"))
        it["video_url"] = f"/api/timelapses/{it['id']}/video"
        it["poster_url"] = f"/api/timelapses/{it['id']}/miniatura.jpg"
    return items


def _video_or_404(request: Request, video_id: str):
    found = svc(request).library.get(video_id)
    if found is None:
        raise HTTPException(404, "vídeo não encontrado")
    return found


@router.get("/timelapses/{video_id}/video")
async def timelapse_video(video_id: str, request: Request, baixar: bool = False):
    info, video, _ = _video_or_404(request, video_id)
    if not video.exists():
        raise HTTPException(404, "vídeo não encontrado")
    media = "video/mp4" if video.suffix == ".mp4" else "video/webm"
    name = f"{(info.get('file') or 'timelapse').rsplit('.', 1)[0]}-{video.stem}{video.suffix}"
    return FileResponse(video, media_type=media, filename=name if baixar else None,
                        content_disposition_type="attachment" if baixar else "inline")


@router.get("/timelapses/{video_id}/miniatura.jpg")
async def timelapse_poster(video_id: str, request: Request):
    _, _, poster = _video_or_404(request, video_id)
    if not poster.exists():
        raise HTTPException(404, "miniatura não encontrada")
    return FileResponse(poster, media_type="image/jpeg")


@router.delete("/timelapses/{video_id}")
async def timelapse_delete(video_id: str, request: Request):
    _video_or_404(request, video_id)
    await asyncio.to_thread(svc(request).library.delete, video_id)
    return {"ok": True}


# ---- telegram ------------------------------------------------------------------------------
@router.post("/telegram/teste")
async def telegram_test(request: Request):
    s = svc(request)
    if not s.store.config.telegram.chat_ids:
        raise HTTPException(400, "nenhum chat pareado ainda")
    try:
        sent = await s.bot.send_test()
    except TelegramError as e:
        raise HTTPException(502, str(e)) from e
    return {"sent": sent}


@router.post("/telegram/novo-codigo")
async def telegram_new_code(request: Request):
    s = svc(request)
    s.store.update(telegram={"pairing_code": new_pairing_code()})
    return masked_config(s)


@router.delete("/telegram/chats/{chat_id}")
async def telegram_remove_chat(chat_id: int, request: Request):
    s = svc(request)
    chats = [c for c in s.store.config.telegram.chat_ids if c != chat_id]
    s.store.update(telegram={"chat_ids": chats})
    return masked_config(s)

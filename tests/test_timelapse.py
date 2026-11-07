"""Spec 03: timelapse — gravação, vídeo, marcação de camada do Marlin, monitor, API e Telegram."""
import asyncio
import json

import cv2
import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.config import ConfigStore, PrinterConfig, TimelapseConfig
from app.main import create_app
from app.printer import base
from app.printer.marlin import MarlinClient
from app.services import timelapse
from app.services.events import EventLog
from app.services.monitor import PrinterMonitor
from app.services.telegram import TelegramBot
from tests.fake_marlin import FakeMarlin
from tests.fake_printer import FakePrinter


def jpeg(i: int, w: int = 64, h: int = 48) -> bytes:
    img = np.full((h, w, 3), (i * 7) % 255, np.uint8)
    cv2.putText(img, str(i), (5, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    return cv2.imencode(".jpg", img)[1].tobytes()


class FakeCamera:
    def __init__(self, cfg=None):
        self.ok = True
        self.n = 0
        self.cfg = cfg

    def jpeg(self, quality: int = 80, max_width=None):
        self.n += 1
        return jpeg(self.n) if self.ok else None

    def stream_jpeg(self):
        return self.jpeg()

    def apply(self, cfg):
        pass

    def stop(self):
        pass

    def status(self):
        return {"enabled": True, "ok": self.ok, "error": "", "resolution": [64, 48], "source": "fake"}


# ---- gravação e vídeo ------------------------------------------------------------------------
def test_recorder_resume_switch_and_discard(tmp_path):
    rec = timelapse.Recorder(tmp_path, "abcd1234")
    assert rec.begin("Vaso.gcode", "Ender", "interval")
    for i in range(3):
        assert rec.capture(jpeg(i))
    rec.switch_mode("marks")          # a marcação apareceu: fotos por tempo vão embora
    assert rec.session["frames"] == 0 and rec.session["mode"] == "marks"
    assert not list((tmp_path / "abcd1234").glob("rec_*/frames/*.jpg"))
    rec.capture(jpeg(9), layer=1, total=50)

    # o Vigia reiniciou no meio da impressão: continua a mesma gravação
    again = timelapse.Recorder(tmp_path, "abcd1234")
    assert again.begin("Vaso.gcode", "Ender", "interval")
    assert again.session["frames"] == 1 and again.session["mode"] == "marks"
    assert again.session["last_layer"] == 1 and again.session["layers_total"] == 50
    # poucas fotos: não vira vídeo
    assert again.end("cancelled") is None
    assert not list((tmp_path / "abcd1234").glob("rec_*"))


def test_render_mp4_poster_meta_and_library(tmp_path):
    rec = timelapse.Recorder(tmp_path, "abcd1234")
    rec.begin("Árvore de Natal.gcode", "AD5X", "layers")
    for i in range(1, 16):
        rec.capture(jpeg(i), layer=i, total=15)
    folder = rec.end("finished")
    info = timelapse.render(folder, fps=30)
    assert timelapse.ffmpeg_exe(), "imageio-ffmpeg deveria trazer o ffmpeg"
    assert info["video"].endswith(".mp4") and info["frames"] == 15 and info["result"] == "finished"
    assert info["seconds"] == pytest.approx(15 / 30 + timelapse.HOLD_SECONDS, abs=0.1)
    assert not folder.exists()        # as fotos são apagadas depois do vídeo

    lib = timelapse.Library(tmp_path)
    items = lib.all()
    assert [i["id"] for i in items] == [info["id"]]
    data, video, poster = lib.get(info["id"])
    assert video.stat().st_size > 1000 and poster.exists()
    cap = cv2.VideoCapture(str(video))
    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    assert (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))) == (64, 48)
    cap.release()
    assert frames >= 15 + int(timelapse.HOLD_SECONDS * 30) - 2   # termina parado na peça pronta
    assert lib.get("../../etc_20260101-000000") is None and lib.get("x") is None
    assert lib.delete(info["id"]) and lib.all() == [] and not video.exists()


def test_prune_keeps_the_newest(tmp_path):
    d = tmp_path / "abcd1234"
    d.mkdir()
    for n in range(5):
        stem = f"2026110{n}-120000"
        (d / f"{stem}.mp4").write_bytes(b"x")
        (d / f"{stem}.json").write_text(json.dumps({"id": f"abcd1234_{stem}", "video": f"{stem}.mp4"}))
    (d / "state.json").write_text("{}")
    timelapse.prune(d, keep=2)
    assert sorted(p.name for p in d.glob("*.mp4")) == ["20261103-120000.mp4", "20261104-120000.mp4"]
    assert (d / "state.json").exists()


# ---- marcação de camada no Marlin ---------------------------------------------------------------
@pytest.fixture
def fake():
    f = FakeMarlin()
    f.start()
    yield f
    f.stop()


async def test_marlin_layer_marks(fake):
    client = MarlinClient(fake.port, command_timeout=1.0)
    try:
        await client.status()
        assert client.layer_mark() == (0, None, None)
        fake.start_print("Vaso.gcode")
        fake.emit("VIGIA_LAYER 1/120")
        st = await client.status()
        assert st.state == base.PRINTING and (st.layer, st.layer_total) == (1, 120)
        fake.emit("VIGIA_LAYER 2/120")
        n = len(fake.commands)
        await asyncio.sleep(0.1)
        await client.tick()                       # só lê; não manda comando
        assert client.layer_mark() == (2, 2, 120) and len(fake.commands) == n
        fake.emit("echo:VIGIA_LAYER")             # Cura: sem número, o Vigia conta
        await asyncio.sleep(0.1)
        await client.tick()
        assert client.layer_mark() == (3, 3, 120)
        fake.finish()
        st = await client.status()
        assert st.layer is None and client.layer_mark()[0] == 3
    finally:
        await client.close()


# ---- monitor: impressão inteira ---------------------------------------------------------------
@pytest.fixture
async def ender(tmp_path, fake):
    store = ConfigStore(tmp_path)
    p = store.add_printer(PrinterConfig(profile="creality-ender-3-v3-se", serial_port=fake.port,
                                        timelapse=TimelapseConfig(enabled=True, interval_seconds=5)))
    events = EventLog(tmp_path / "eventos.db")
    mon = PrinterMonitor(store, p.id, events, camera=FakeCamera())
    seen = []

    async def listener(event, _m):
        seen.append(event)

    mon.listeners.append(listener)
    yield fake, mon, seen, tmp_path
    await mon.close_driver()
    events.close()


async def test_monitor_records_by_marks_and_renders(ender):
    fake, mon, seen, tmp_path = ender
    await mon.poll_once()
    snap = mon.timelapse_snapshot()
    assert snap["needs_marks"] and snap["marks_at"] is None and not snap["recording"]

    fake.start_print("Vaso.gcode")
    await mon.poll_once()                         # sem marcação ainda: foto por tempo
    assert mon.recorder.session["mode"] == "interval" and mon.recorder.session["frames"] == 1
    assert mon._fast_tick()

    for layer in range(1, 13):
        fake.emit(f"VIGIA_LAYER {layer}/12")
        await asyncio.sleep(0.05)
        await mon._driver.tick()
        await mon._timelapse_marks()
    s = mon.recorder.session
    assert s["mode"] == "marks" and s["frames"] == 12 and s["last_layer"] == 12
    assert mon.timelapse_snapshot()["marks_at"]   # Configurações: "recebi as camadas"
    assert mon.status.layer is None or mon.status.layer <= 12

    fake.finish()
    await mon.poll_once()
    assert not mon.recorder.recording
    await asyncio.gather(*mon._tasks)
    kinds = [e["kind"] for e in seen]
    assert kinds == ["started", "finished", "timelapse_ready"]
    ready = seen[-1]["data"]
    assert ready["frames"] == 12 and ready["mode"] == "marks" and ready["result"] == "finished"
    assert timelapse.Library(tmp_path / "timelapse").get(ready["video"]) is not None


async def test_monitor_interval_when_no_marks_and_cancel(ender):
    fake, mon, seen, _ = ender
    await mon.poll_once()
    fake.start_print("Sem marca.gcode")
    for _ in range(12):
        await mon.poll_once()
        mon.recorder.session["last_capture"] -= 10   # finge que passaram 10 s
    assert mon.recorder.session["mode"] == "interval" and mon.recorder.session["frames"] == 12
    await mon.command("cancel")
    await mon.poll_once()
    await asyncio.gather(*mon._tasks)
    ready = [e for e in seen if e["kind"] == "timelapse_ready"][0]["data"]
    assert ready["mode"] == "interval" and ready["result"] == "cancelled"


async def test_monitor_disabled_or_no_camera_records_nothing(ender):
    fake, mon, _seen, _ = ender
    mon.store.update_printer(mon.id, timelapse={"enabled": False})
    await mon.poll_once()
    fake.start_print()
    await mon.poll_once()
    assert not mon.recorder.recording
    mon.store.update_printer(mon.id, timelapse={"enabled": True})
    mon.camera.ok = False
    await mon.poll_once()
    assert not mon.recorder.recording


async def test_monitor_layers_from_flashforge(tmp_path):
    printer = FakePrinter()
    port = await printer.start()
    store = ConfigStore(tmp_path)
    p = store.add_printer(PrinterConfig(host="127.0.0.1", port=port, timelapse=TimelapseConfig(enabled=True)))
    events = EventLog(tmp_path / "eventos.db")
    mon = PrinterMonitor(store, p.id, events, camera=FakeCamera())
    try:
        await mon.poll_once()
        assert not mon.timelapse_snapshot()["needs_marks"]
        printer.start_print("Peca.3mf")
        await mon.poll_once()
        assert mon.recorder.session["mode"] == "layers"
        printer.layer = 1
        await mon.poll_once()
        await mon.poll_once()                    # mesma camada: uma foto só
        printer.layer = 2
        await mon.poll_once()
        assert mon.recorder.session["frames"] == 2
    finally:
        await mon.close_driver()
        events.close()
        await printer.stop()


# ---- API --------------------------------------------------------------------------------------
def test_api_timelapse_config_list_video_delete(tmp_path):
    rec = timelapse.Recorder(tmp_path / "timelapse", "abcd1234")
    rec.begin("Vaso.gcode", "Ender", "marks")
    for i in range(12):
        rec.capture(jpeg(i), layer=i + 1)
    info = timelapse.render(rec.end("finished"))
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True})))
    with TestClient(create_app(tmp_path, start_background=False, http=http)) as c:
        pid = c.post("/api/impressoras", json={"profile": "creality-ender-3-v3-se",
                                                "serial_port": "/dev/nao-existe"}).json()["id"]
        r = c.put(f"/api/impressoras/{pid}/timelapse", json={"enabled": True, "interval_seconds": 20, "fps": 24})
        assert r.status_code == 200
        tl = next(p for p in r.json()["printers"] if p["id"] == pid)["timelapse"]
        assert tl == {"enabled": True, "interval_seconds": 20, "fps": 24, "telegram": True, "camera": ""}
        assert c.put(f"/api/impressoras/{pid}/timelapse", json={"enabled": True, "fps": 500}).status_code == 422
        snap = next(p for p in c.get("/api/estado").json()["printers"] if p["id"] == pid)["timelapse"]
        assert snap["needs_marks"] and snap["mark_line"].startswith("M118 VIGIA_LAYER")

        items = c.get("/api/timelapses").json()
        assert [i["id"] for i in items] == [info["id"]]
        v = c.get(items[0]["video_url"])
        assert v.status_code == 200 and v.headers["content-type"] == "video/mp4"
        part = c.get(items[0]["video_url"], headers={"Range": "bytes=0-99"})
        assert part.status_code == 206 and len(part.content) == 100   # o navegador pula no vídeo
        dl = c.get(items[0]["video_url"] + "?baixar=1")
        assert "attachment" in dl.headers["content-disposition"] and "Vaso" in dl.headers["content-disposition"]
        assert c.get(items[0]["poster_url"]).headers["content-type"] == "image/jpeg"
        assert c.get("/api/timelapses/nao_existe/video").status_code == 404
        assert c.get("/timelapses").status_code == 200
        assert c.delete(f"/api/timelapses/{info['id']}").status_code == 200
        assert c.get("/api/timelapses").json() == []


# ---- Telegram ---------------------------------------------------------------------------------
async def test_telegram_sends_the_video(tmp_path):
    rec = timelapse.Recorder(tmp_path / "timelapse", "abcd1234")
    rec.begin("Vaso.gcode", "Ender", "interval")
    for i in range(12):
        rec.capture(jpeg(i))
    info = timelapse.render(rec.end("finished"))
    store = ConfigStore(tmp_path)
    store.update(telegram={"enabled": True, "token": "123:ABC", "chat_ids": [7]})
    sent = []

    def handler(request):
        sent.append((request.url.path.rsplit("/", 1)[1], request.headers.get("content-type", ""), request.content))
        return httpx.Response(200, json={"ok": True, "result": True})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    bot = TelegramBot(store, fleet=None, http=http, api_base="https://tg.test",
                      library=timelapse.Library(tmp_path / "timelapse"))
    event = {"kind": "timelapse_ready", "data": {"printer": "Ender", "file": "Vaso.gcode", "video": info["id"],
                                                  "frames": 12, "seconds": 1.9, "mode": "interval"}}
    await bot.on_event(event)
    method, ctype, body = sent[-1]
    assert method == "sendVideo" and ctype.startswith("multipart/form-data")
    assert b"timelapse pronto" in body and b"por tempo" in body   # avisa que faltou a marcação
    await http.aclose()

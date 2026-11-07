"""Bambu Lab A1 / A1 mini pela rede local (spec 12)."""
import asyncio
import json
import time

import pytest

from app.config import CameraConfig, ConfigStore, PrinterConfig
from app.printer import base
from app.printer.bambu import BambuClient, parse_report, speed_level
from app.services.camera import BambuCapture, Camera
from app.services.events import EventLog
from app.services.monitor import PrinterMonitor, make_driver
from tests.fake_bambu import FakeBambu


# ---- leitura do report ----------------------------------------------------------------------
def test_parse_states():
    for raw, state in (("IDLE", base.READY), ("PREPARE", base.PRINTING), ("RUNNING", base.PRINTING),
                       ("PAUSE", base.PAUSED), ("FINISH", base.COMPLETED), ("FAILED", base.READY),
                       ("SLICING", base.BUSY), ("NOVO", base.UNKNOWN)):
        assert parse_report({"gcode_state": raw}).state == state, raw


def test_parse_values():
    st = parse_report({"gcode_state": "RUNNING", "subtask_name": "Benchy", "mc_percent": 42, "layer_num": 84,
                       "total_layer_num": 200, "mc_remaining_time": 35, "nozzle_temper": 219.5,
                       "nozzle_target_temper": 220, "bed_temper": 64.9, "bed_target_temper": 65, "spd_lvl": 3,
                       "cooling_fan_speed": "12"})
    assert (st.file, st.progress, st.layer, st.layer_total) == ("Benchy", 42, 84, 200)
    assert (st.nozzle, st.nozzle_target, st.bed, st.bed_target) == (219.5, 220, 64.9, 65)
    assert st.remaining == 2100 and not st.remaining_frozen
    assert (st.speed, st.fan) == (124, 80)
    prep = parse_report({"gcode_state": "PREPARE", "gcode_file": "/data/Metadata/plate_1.gcode",
                         "mc_remaining_time": 60})
    assert prep.file == "plate_1.gcode" and prep.remaining_frozen
    idle = parse_report({"gcode_state": "IDLE", "spd_lvl": 2, "mc_percent": 0})
    assert idle.speed is None and idle.progress is None and idle.remaining is None
    assert json.loads(st.raw["print"][0])["spd_lvl"] == 3


def test_speed_levels():
    assert [speed_level(v) for v in (40, 50, 90, 110, 124, 150, 200)] == [1, 1, 2, 2, 3, 4, 4]


# ---- driver contra a A1 falsa -----------------------------------------------------------------
@pytest.fixture
async def fake():
    f = FakeBambu()
    await f.start()
    yield f
    await f.stop()


def client_for(fake, code=None, serial=None):
    return BambuClient("127.0.0.1", serial or fake.serial, code or fake.code, port=fake.port, timeout=3)


async def settle():
    await asyncio.sleep(0.2)


async def test_driver_status_actions_and_adjust(fake):
    drv = client_for(fake)
    try:
        info = await drv.info()
        assert (info.machine_type, info.name, info.firmware) == ("Bambu Lab", "Bambu Lab A1 mini", "01.04.00.00")
        assert (await drv.status()).state == base.READY
        fake.start_print("Vaso", layers=200, minutes=80)
        fake.advance(25)
        await settle()
        st = await drv.status()
        assert (st.state, st.file, st.progress, st.layer, st.layer_total) == (base.PRINTING, "Vaso", 25, 50, 200)
        assert st.remaining == 60 * 60 and st.speed == 100
        await drv.pause()
        await settle()
        assert (await drv.status()).state == base.PAUSED
        await drv.resume()
        await settle()
        await drv.adjust("speed", 130)          # nível mais perto: esportivo
        await drv.adjust("fan", 60)
        await drv.adjust("nozzle", 215)
        await drv.adjust("bed", 70)
        await settle()
        st = await drv.status()
        assert (st.speed, st.fan, st.nozzle_target, st.bed_target) == (124, 60, 215, 70)
        cmds = [r["print"]["command"] for r in fake.requests if "print" in r]
        assert cmds == ["pause", "resume", "print_speed", "gcode_line", "gcode_line", "gcode_line"]
        lines = [r["print"]["param"] for r in fake.requests if r.get("print", {}).get("command") == "gcode_line"]
        assert lines == ["M106 P1 S153\n", "M104 S215\n", "M140 S70\n"]
        await drv.cancel()
        await settle()
        assert (await drv.status()).state == base.READY        # FAILED depois de parar
        assert fake.logins[0] == ("bblp", fake.code)
    finally:
        await drv.close()


async def test_partial_reports_are_merged(fake):
    drv = client_for(fake)
    try:
        fake.start_print("Gato", layers=100)
        await settle()
        assert (await drv.status()).nozzle_target == 220
        fake.set(mc_percent=10)                  # só o que mudou
        await settle()
        st = await drv.status()
        assert st.progress == 10 and st.nozzle_target == 220 and st.file == "Gato"
    finally:
        await drv.close()


async def test_commands_refused_without_developer_mode(fake):
    fake.dev_mode = False
    drv = client_for(fake)
    try:
        fake.start_print()
        assert (await drv.status()).state == base.PRINTING   # o estado continua chegando
        with pytest.raises(base.PrinterError, match="Modo Desenvolvedor"):
            await drv.pause()
        with pytest.raises(base.PrinterError, match="Modo Desenvolvedor"):
            await drv.adjust("nozzle", 210)
    finally:
        await drv.close()


async def test_connection_errors(fake):
    bad = client_for(fake, code="00000000")
    try:
        with pytest.raises(base.PrinterError, match="recusou o código de acesso"):
            await bad.status()
        assert "00000000" not in repr(bad)
    finally:
        await bad.close()
    wrong = client_for(fake, serial="01P00A000000000")
    try:
        with pytest.raises(base.PrinterError, match="número de série"):
            await wrong.status()
    finally:
        await wrong.close()
    port = fake.port
    await fake.stop()
    off = BambuClient("127.0.0.1", "SN", "12345678", port=port, timeout=2)
    try:
        with pytest.raises(base.PrinterError, match="sem conexão|não respondeu"):
            await off.status()
    finally:
        await off.close()


def test_make_driver_and_config():
    cfg = PrinterConfig(profile="bambu-a1", host="192.168.1.40", serial_number="03919C450100001",
                        access_code="12345678")
    assert cfg.driver == "bambu" and cfg.configured and cfg.connection_label() == "192.168.1.40"
    drv = make_driver(cfg)
    assert isinstance(drv, BambuClient) and drv.report_topic == "device/03919C450100001/report"
    assert "12345678" not in repr(drv)
    assert not PrinterConfig(profile="bambu-a1", host="192.168.1.40").configured
    other = cfg.model_copy(update={"access_code": "87654321"})
    assert cfg.connection_key() != other.connection_key()


# ---- câmera (porta 6000) ----------------------------------------------------------------------
async def test_printer_camera(fake):
    cap = await asyncio.to_thread(BambuCapture, "127.0.0.1", fake.code, fake.camera_port, 3)
    try:
        assert cap.isOpened()
        ok, frame = await asyncio.to_thread(cap.read)
        assert ok and frame.shape == (360, 640, 3)
    finally:
        cap.release()
    assert fake.camera_logins == [("bblp", fake.code)]

    wrong = await asyncio.to_thread(BambuCapture, "127.0.0.1", "errado", fake.camera_port, 3)
    ok, _ = await asyncio.to_thread(wrong.read)        # a impressora fecha sem mandar imagem
    wrong.release()
    assert not ok

    cam = Camera()
    cam.link = ("127.0.0.1", fake.code, fake.camera_port)
    await asyncio.to_thread(cam.apply, CameraConfig(enabled=True, source="bambu"))
    try:
        for _ in range(50):
            if cam.ok:
                break
            await asyncio.sleep(0.1)
        assert cam.ok and cam.jpeg()[:2] == b"\xff\xd8"
        assert cam.status()["source"] == "bambu" and fake.code not in json.dumps(cam.status())
    finally:
        await asyncio.to_thread(cam.stop)


# ---- monitor ----------------------------------------------------------------------------------
async def test_monitor_events_eta_and_levels(fake, tmp_path):
    store = ConfigStore(tmp_path)
    p = store.add_printer(PrinterConfig(profile="bambu-a1", host="127.0.0.1", mqtt_port=fake.port,
                                        serial_number=fake.serial, access_code=fake.code))
    events = EventLog(tmp_path / "eventos.db")
    mon = PrinterMonitor(store, p.id, events)
    try:
        assert set(mon.adjustments) == {"nozzle", "bed", "speed", "fan"}
        assert mon.adjustments["speed"]["levels"] == [50, 100, 124, 166]
        await mon.poll_once()
        assert mon.online and mon.info.name == "Bambu Lab A1 mini"
        fake.start_print("Benchy", layers=150, minutes=40)
        await settle()
        await mon.poll_once()
        fake.advance(50)
        await settle()
        await mon.poll_once()
        eta = mon.snapshot()["eta"]
        assert eta["source"] == "printer" and eta["remaining"] == 20 * 60 and eta["finish_at"] > time.time()
        assert await mon.adjust("speed", 166) == 166
        assert await mon.adjust("speed", 110) == 100              # Telegram: o nível mais perto
        await mon.command("pause")
        await settle()
        await mon.poll_once()
        await mon.command("resume")
        await settle()
        await mon.poll_once()
        await mon.command("cancel")
        await settle()
        await mon.poll_once()
        fake.start_print("Outro")
        await settle()
        await mon.poll_once()
        fake.finish()
        await settle()
        await mon.poll_once()
        kinds = [e["kind"] for e in events.recent(20)][::-1]
        assert kinds == ["started", "adjusted", "adjusted", "paused", "resumed", "cancelled", "started", "finished"]
    finally:
        await mon.close_driver()
        events.close()

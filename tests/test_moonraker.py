"""Klipper pelo Moonraker (spec 11)."""
import json

import pytest

from app.config import ConfigStore, PrinterConfig
from app.printer import base
from app.printer.moonraker import MoonrakerClient, layer_from_height, parse_status
from app.services.events import EventLog
from app.services.monitor import PrinterMonitor, make_driver
from tests.fake_moonraker import FakeMoonraker


# ---- leitura dos objetos --------------------------------------------------------------------
def objs(state="printing", **extra):
    out = {"webhooks": {"state": "ready"},
           "print_stats": {"state": state, "filename": "Benchy.gcode", "print_duration": 600,
                           "info": {"total_layer": None, "current_layer": None}},
           "virtual_sdcard": {"progress": 0.25}, "display_status": {"progress": 0.0},
           "extruder": {"temperature": 214.6, "target": 215}, "heater_bed": {"temperature": 59.8, "target": 60},
           "gcode_move": {"speed_factor": 1.1, "extrude_factor": 0.95, "homing_origin": [0, 0, -0.05, 0],
                          "gcode_position": [10, 10, 2.0, 0]},
           "fan": {"speed": 0.8}}
    out.update(extra)
    return out


def test_parse_states():
    assert parse_status(objs("standby")).state == base.READY
    assert parse_status(objs("paused")).state == base.PAUSED
    assert parse_status(objs("complete")).state == base.COMPLETED
    assert parse_status(objs("cancelled")).state == base.READY
    assert parse_status(objs("error")).state == base.ERROR
    assert parse_status(objs("algo_novo")).state == base.UNKNOWN
    down = parse_status({"webhooks": {"state": "shutdown"}})
    assert down.state == base.ERROR and down.machine_status == "KLIPPER_SHUTDOWN"
    assert parse_status({"webhooks": {"state": "startup"}}).state == base.BUSY


def test_parse_values_and_layer_fallback():
    meta = {"estimated_time": 3000, "layer_height": 0.2, "first_layer_height": 0.2, "object_height": 20.0}
    st = parse_status(objs(), meta)
    assert (st.file, st.progress) == ("Benchy.gcode", 25.0)
    assert (st.nozzle, st.nozzle_target, st.bed, st.bed_target) == (214.6, 215, 59.8, 60)
    assert (st.speed, st.flow, st.fan, st.z_offset) == (110, 95, 80, -0.05)
    assert (st.layer, st.layer_total) == (10, 100)           # z 2.0 com camadas de 0,2
    assert st.elapsed == 600 and st.remaining == 2400 and not st.remaining_frozen
    assert json.loads(st.raw["status"][0])["print_stats"]["filename"] == "Benchy.gcode"
    # M73 do fatiador tem preferência; SET_PRINT_STATS_INFO também
    st = parse_status(objs(display_status={"progress": 0.31},
                           print_stats={"state": "paused", "filename": "a.gcode", "print_duration": 10,
                                        "info": {"total_layer": 50, "current_layer": 7}}), meta)
    assert (st.progress, st.layer, st.layer_total, st.remaining_frozen) == (31.0, 7, 50, True)
    idle = parse_status(objs("standby"))
    assert idle.speed is None and idle.progress is None and idle.remaining is None


def test_layer_from_height():
    meta = {"layer_height": 0.12, "first_layer_height": 0.2, "layer_count": 80}
    assert layer_from_height(0.2, meta) == (1, 80)
    assert layer_from_height(0.32, meta) == (2, 80)
    assert layer_from_height(50.0, meta) == (80, 80)        # nunca passa do total
    assert layer_from_height(1.0, {}) == (None, None)


# ---- driver contra o Moonraker falso --------------------------------------------------------
@pytest.fixture
async def fake():
    m = FakeMoonraker()
    await m.start()
    yield m
    await m.stop()


async def test_driver_status_and_actions(fake):
    drv = MoonrakerClient("127.0.0.1", fake.port)
    try:
        info = await drv.info()
        assert (info.machine_type, info.name, info.firmware) == ("Klipper", "voron-falsa", "v0.12.0-fake")
        assert (await drv.status()).state == base.READY
        fake.start_print("Vaso.gcode", layers=200, estimated_time=4000)
        fake.advance(25, seconds=1000)
        st = await drv.status()
        assert st.state == base.PRINTING and st.progress == 25.0 and st.layer == 50 and st.layer_total == 200
        assert st.remaining == 3000
        await drv.pause()
        assert (await drv.status()).state == base.PAUSED
        await drv.resume()
        assert (await drv.status()).state == base.PRINTING
        await drv.cancel()
        assert (await drv.status()).state == base.READY
        assert ("POST", "/printer/print/cancel") in fake.calls
        with pytest.raises(base.PrinterError, match="Print not in progress"):
            await drv.pause()
        meta_calls = [c for c in fake.calls if c[1] == "/server/files/metadata"]
        assert len(meta_calls) == 1                          # dados do arquivo lidos uma vez
    finally:
        await drv.close()


async def test_layer_without_print_stats_info_only_goes_up(fake):
    drv = MoonrakerClient("127.0.0.1", fake.port)
    try:
        fake.start_print("Sem.gcode", layers=100, layer_info=False)
        fake.advance(10)
        assert (await drv.status()).layer == 10
        fake.z += 0.4                                        # z-hop
        assert (await drv.status()).layer == 12
        fake.z -= 0.4
        st = await drv.status()
        assert (st.layer, st.layer_total) == (12, 100)       # não volta
    finally:
        await drv.close()


async def test_adjustments(fake):
    drv = MoonrakerClient("127.0.0.1", fake.port)
    try:
        fake.z_origin = -0.1                                 # offset que já vinha da macro de início
        fake.start_print()
        assert (await drv.status()).z_offset == 0.0
        for kind, value in (("nozzle", 220), ("bed", 65), ("speed", 120), ("flow", 105), ("fan", 60)):
            await drv.adjust(kind, value)
        await drv.adjust("z", 0.05)
        await drv.adjust("z", 0.03)
        assert fake.gcodes == ["M104 S220", "M140 S65", "M220 S120", "M221 S105", "M106 S153",
                               "SET_GCODE_OFFSET Z_ADJUST=+0.050 MOVE=1", "SET_GCODE_OFFSET Z_ADJUST=-0.020 MOVE=1"]
        st = await drv.status()
        assert (st.nozzle_target, st.bed_target, st.speed, st.flow, st.fan) == (220, 65, 120, 105, 60)
        assert st.z_offset == 0.03 and fake.z_origin == pytest.approx(-0.07)
    finally:
        await drv.close()


async def test_errors_and_api_key(fake):
    fake.api_key = "segredo-123"
    drv = MoonrakerClient("127.0.0.1", fake.port)
    try:
        with pytest.raises(base.PrinterError, match="chave de API"):
            await drv.status()
    finally:
        await drv.close()
    drv = MoonrakerClient("127.0.0.1", fake.port, api_key="segredo-123")
    try:
        assert (await drv.status()).state == base.READY
        assert "segredo" not in repr(drv)
        fake.klippy = "disconnected"
        st = await drv.status()                              # Moonraker no ar, Klipper não
        assert st.state == base.ERROR and st.machine_status == "KLIPPER_DISCONNECTED"
        fake.klippy = "startup"
        assert (await drv.status()).state == base.BUSY
        fake.klippy = "shutdown"
        assert (await drv.status()).state == base.ERROR
    finally:
        await drv.close()
    await fake.stop()
    drv = MoonrakerClient("127.0.0.1", fake.port)
    try:
        with pytest.raises(base.PrinterError, match="sem conexão com o Moonraker"):
            await drv.status()
    finally:
        await drv.close()


async def test_printer_without_part_fan(fake):
    fake.has_fan = False
    drv = MoonrakerClient("127.0.0.1", fake.port)
    try:
        fake.start_print()
        st = await drv.status()
        assert st.state == base.PRINTING and st.fan is None
    finally:
        await drv.close()


def test_make_driver_and_connection_key():
    cfg = PrinterConfig(profile="klipper", host="voron.local", port=7125, api_key="k1")
    assert cfg.driver == "moonraker" and cfg.configured
    drv = make_driver(cfg)
    assert isinstance(drv, MoonrakerClient) and drv.base_url == "http://voron.local:7125"
    assert cfg.connection_key() != PrinterConfig(profile="klipper", host="voron.local", port=7125).connection_key()
    assert cfg.connection_label() == "voron.local:7125"
    assert MoonrakerClient("fe80::1").base_url == "http://[fe80::1]:7125"


# ---- monitor --------------------------------------------------------------------------------
async def test_monitor_events_eta_and_adjust(fake, tmp_path):
    store = ConfigStore(tmp_path)
    p = store.add_printer(PrinterConfig(profile="klipper", host="127.0.0.1", port=fake.port))
    events = EventLog(tmp_path / "eventos.db")
    mon = PrinterMonitor(store, p.id, events)
    try:
        assert set(mon.adjustments) == {"nozzle", "bed", "speed", "flow", "fan", "z"}
        assert mon.capabilities == {"light": False, "layers": True, "camera": False}
        await mon.poll_once()
        assert mon.info.name == "voron-falsa"
        fake.start_print("Vaso.gcode", estimated_time=3600)
        await mon.poll_once()
        fake.advance(50, seconds=1800)
        await mon.poll_once()
        eta = mon.snapshot()["eta"]
        assert eta["source"] == "printer" and eta["remaining"] == 1800 and eta["finish_at"]
        assert await mon.adjust("speed", 150) == 150 and fake.speed_factor == 1.5
        with pytest.raises(base.Refused):
            await mon.adjust("flow", 150)
        await mon.command("pause")
        await mon.poll_once()
        await mon.command("resume")
        await mon.poll_once()
        await mon.command("cancel")
        await mon.poll_once()
        fake.start_print("Outro.gcode")
        await mon.poll_once()
        fake.advance(100)
        fake.finish()
        await mon.poll_once()
        kinds = [e["kind"] for e in events.recent(20)][::-1]
        assert kinds == ["started", "adjusted", "paused", "resumed", "cancelled", "started", "finished"]
        fake.klippy = "shutdown"
        await mon.poll_once()
        assert events.recent(1)[0]["kind"] == "error" and mon.online
    finally:
        await mon.close_driver()
        events.close()

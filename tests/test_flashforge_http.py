"""Modo Somente LAN: API HTTP da Flashforge (spec 10)."""
import json

import pytest

from app.config import ConfigStore, PrinterConfig
from app.printer import base
from app.printer.flashforge_http import FlashforgeHttpClient, discover, parse_detail, parse_discovery
from app.services.events import EventLog
from app.services.monitor import PrinterMonitor, make_driver
from tests.fake_printer import CAPTURES, FakePrinter


# ---- leitura do /detail -------------------------------------------------------------------
def test_parse_detail_states():
    assert parse_detail({"status": "ready"}).state == base.READY
    heating = parse_detail({"status": "heating", "printProgress": 0.0, "estimatedTime": 3600})
    assert heating.state == base.PRINTING and heating.remaining == 3600 and heating.remaining_frozen
    assert parse_detail({"status": "pause"}).state == base.PAUSED
    assert parse_detail({"status": "completed"}).state == base.COMPLETED
    assert parse_detail({"status": "canceling"}).state == base.BUSY
    assert parse_detail({"status": "error"}).state == base.ERROR
    assert parse_detail({"status": "algo_novo"}).state == base.UNKNOWN


def test_parse_detail_values():
    st = parse_detail({"status": "printing", "printFileName": "Noel.3mf", "printProgress": 0.4567,
                       "printLayer": 94, "targetPrintLayer": 225, "leftTemp": 219.6, "leftTargetTemp": 220,
                       "rightTemp": 0, "rightTargetTemp": 0, "platTemp": 64.8, "platTargetTemp": 65,
                       "lightStatus": "close", "printSpeedAdjust": 110, "coolingFanSpeed": 80,
                       "zAxisCompensation": 0.04, "estimatedTime": 4800.0, "printDuration": 3000})
    assert (st.file, st.progress, st.layer, st.layer_total) == ("Noel.3mf", 45.7, 94, 225)
    assert (st.nozzle, st.nozzle_target, st.bed, st.bed_target) == (219.6, 220, 64.8, 65)
    assert st.led is False and (st.speed, st.fan, st.z_offset) == (110, 80, 0.04)
    assert st.remaining == 4800 and not st.remaining_frozen and st.elapsed == 3000
    assert json.loads(st.raw["detail"][0])["printFileName"] == "Noel.3mf"
    idle = parse_detail({"status": "ready", "printSpeedAdjust": 100, "estimatedTime": 0})
    assert idle.speed is None and idle.remaining is None   # fora de impressão não mostra ajustes


# ---- driver contra a impressora falsa -----------------------------------------------------
@pytest.fixture
async def fake():
    printer = FakePrinter()
    await printer.start()
    yield printer
    await printer.stop()


def client_for(fake, code="12345"):
    return FlashforgeHttpClient("127.0.0.1", code, "", fake.http_port, fake.port)


async def test_driver_status_and_actions(fake):
    drv = client_for(fake)
    try:
        assert await drv.check() == "SNFAKE0001"         # número de série veio do ~M115
        fake.start_print("Vaso.3mf", layers=200)
        fake.advance(25)
        fake.remaining = 5400
        st = await drv.status()
        assert st.state == base.PRINTING and st.progress == 25.0 and st.layer == 50 and st.remaining == 5400
        await drv.pause()
        assert (await drv.status()).state == base.PAUSED
        await drv.resume()
        assert (await drv.status()).state == base.PRINTING
        await drv.light(False)
        assert fake.led is False
        await drv.cancel()
        assert (await drv.status()).state == base.READY
        controls = [c["payload"] for c in fake.http_calls if c["path"] == "/control"]
        assert controls[0] == {"cmd": "jobCtl_cmd", "args": {"jobID": "", "action": "pause"}}
        assert all(c["serialNumber"] == "SNFAKE0001" and c["checkCode"] == "12345" for c in fake.http_calls)
    finally:
        await drv.close()


async def test_adjust_sends_only_the_changed_field(fake):
    drv = client_for(fake)
    try:
        fake.start_print()
        await drv.adjust("speed", 120)
        await drv.adjust("fan", 60)
        await drv.adjust("z", -0.04)
        args = [c["payload"]["args"] for c in fake.http_calls if c["path"] == "/control"]
        assert args == [{"speed": 120}, {"coolingFan": 60}, {"zAxisCompensation": -0.04}]
        st = await drv.status()
        assert (st.speed, st.fan, st.z_offset) == (120, 60, -0.04)
        await drv.adjust("nozzle", 215)                  # temperatura continua pelo 8899
        assert "~M104 S215" in fake.commands
    finally:
        await drv.close()


async def test_driver_errors(fake):
    drv = client_for(fake, code="99999")
    try:
        with pytest.raises(base.PrinterError, match="recusou o código"):
            await drv.status()
        fake.lan_mode = False
        with pytest.raises(base.PrinterError, match="Somente LAN está desligado"):
            await drv.status()
        await fake.stop()
        with pytest.raises(base.PrinterError) as e:
            await FlashforgeHttpClient("127.0.0.1", "12345", "SN", fake.http_port, fake.port).status()
        assert "99999" not in str(e.value) and "12345" not in str(e.value)
    finally:
        await drv.close()


def test_make_driver_picks_lan_mode():
    lan = PrinterConfig(host="1.2.3.4", lan_mode=True, check_code="12345", serial_number="SN1")
    assert isinstance(make_driver(lan), FlashforgeHttpClient)
    assert "12345" not in repr(make_driver(lan))
    assert not isinstance(make_driver(PrinterConfig(host="1.2.3.4")), FlashforgeHttpClient)
    assert lan.connection_key() != PrinterConfig(host="1.2.3.4").connection_key()


# ---- monitor -------------------------------------------------------------------------------
async def test_monitor_uses_printer_time_and_extra_adjustments(fake, tmp_path):
    store = ConfigStore(tmp_path)
    p = store.add_printer(PrinterConfig(host="127.0.0.1", port=fake.port, http_port=fake.http_port,
                                        lan_mode=True, check_code="12345", serial_number="SNFAKE0001"))
    events = EventLog(tmp_path / "eventos.db")
    mon = PrinterMonitor(store, p.id, events)
    try:
        assert {"speed", "fan", "z"} <= set(mon.adjustments)
        fake.start_print("Noel.3mf")
        fake.advance(40)
        fake.remaining = 3600
        await mon.poll_once()
        eta = mon.snapshot()["eta"]
        assert eta["source"] == "printer" and eta["remaining"] == 3600 and eta["finish_at"]
        fake.http_status_override = "heating"
        await mon.poll_once()
        eta = mon.eta_snapshot()
        assert eta["remaining"] == 3600 and eta["finish_at"] is None   # congelado: sem hora do fim
        fake.http_status_override = ""
        assert await mon.adjust("speed", 130) == 130 and fake.speed == 130
        with pytest.raises(base.Refused):
            await mon.adjust("speed", 200)
    finally:
        await mon.close_driver()
        events.close()


async def test_without_lan_mode_no_extra_adjustments(fake, tmp_path):
    store = ConfigStore(tmp_path)
    p = store.add_printer(PrinterConfig(host="127.0.0.1", port=fake.port))
    mon = PrinterMonitor(store, p.id, EventLog(tmp_path / "e.db"))
    assert set(mon.adjustments) == {"nozzle", "bed"}
    fake.start_print()
    await mon.poll_once()
    assert mon.eta_snapshot()["source"] == "vigia"
    assert not any(c["path"] == "/detail" for c in fake.http_calls)
    await mon.close_driver()


# ---- Creator 5: só a API, descoberta UDP e 4 cabeças ----------------------------------------
def test_parse_creator5_detail_shows_the_head_in_use():
    real = json.loads((CAPTURES / "creator5_api.json").read_text("utf-8"))["detail"]["detail"]
    st = parse_detail(real)   # cabeças 1-3 a 119/120, a 4 (currentSlot) a 220/220
    assert st.state == base.PRINTING and st.layer_total == 240 and st.remaining == 3295
    assert (st.nozzle, st.nozzle_target, st.bed, st.bed_target) == (220, 220, 64, 65)
    no_slot = {**real, "matlStationInfo": {}}
    assert parse_detail(no_slot).nozzle_target == 220   # sem a cabeça em uso: a mais quente pedida


def test_parse_creator5_discovery():
    assert parse_discovery((CAPTURES / "creator5_discovery.bin").read_bytes()) == ("Creator 5", "SNFAKEC500001")
    with pytest.raises(base.PrinterError):
        parse_discovery(b"curto")


@pytest.fixture
async def c5():
    printer = FakePrinter(creator5=True)
    await printer.start()
    yield printer
    await printer.stop()


async def test_creator5_driver_without_tcp(c5):
    assert await discover("127.0.0.1", c5.discovery_port) == ("Creator 5", "SNFAKEC500001")
    drv = FlashforgeHttpClient("127.0.0.1", "12345", "", c5.http_port, None, discovery_port=c5.discovery_port)
    try:
        assert await drv.check() == "SNFAKEC500001"
        info = await drv.info()
        assert (info.name, info.firmware, info.serial) == ("Creator 5", "2.0.0", "SNFAKEC500001")
        c5.active_head = 2
        c5.start_print("Benchy.3mf", layers=240)
        st = await drv.status()
        assert st.state == base.PRINTING and (st.nozzle, st.nozzle_target) == (220, 220)
        await drv.pause()
        assert (await drv.status()).state == base.PAUSED
        await drv.adjust("speed", 120)
        assert c5.speed == 120
        with pytest.raises(base.Refused):
            await drv.adjust("nozzle", 215)                 # sem o 8899, temperatura não
        assert c5.discovery_requests == 2                  # o discover() acima e um só do driver
    finally:
        await drv.close()


async def test_discovery_without_answer():
    import asyncio
    silent, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0))   # recebe e não responde
    try:
        port = silent.get_extra_info("sockname")[1]
        with pytest.raises(base.PrinterError, match="não respondeu à descoberta"):
            await discover("127.0.0.1", port, timeout=0.4)
    finally:
        silent.close()


def test_make_driver_for_creator5_skips_tcp():
    cfg = PrinterConfig(profile="flashforge-creator-5", host="1.2.3.4", lan_mode=True, check_code="1",
                        serial_number="SN1")
    drv = make_driver(cfg)
    assert isinstance(drv, FlashforgeHttpClient) and drv.tcp is None
    assert cfg.connection_label() == "1.2.3.4:8898"

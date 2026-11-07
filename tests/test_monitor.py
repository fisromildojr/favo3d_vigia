import pytest

from app.config import ConfigStore, PrinterConfig
from app.printer.base import PrinterError, Refused
from app.services.events import EventLog
from app.services.monitor import OFFLINE_AFTER, PrinterMonitor
from tests.fake_printer import FakePrinter


@pytest.fixture
async def setup(tmp_path):
    fake = FakePrinter()
    port = await fake.start()
    store = ConfigStore(tmp_path)
    printer = store.add_printer(PrinterConfig(host="127.0.0.1", port=port))
    events = EventLog(tmp_path / "eventos.db")
    monitor = PrinterMonitor(store, printer.id, events)
    seen = []

    async def listener(event, _m):
        seen.append(event)

    monitor.listeners.append(listener)
    yield fake, monitor, seen
    await monitor.close_driver()
    events.close()
    await fake.stop()


def kinds(seen):
    return [e["kind"] for e in seen]


async def test_full_print_cycle(setup):
    fake, monitor, seen = setup
    await monitor.poll_once()
    assert monitor.online and monitor.info.name == "AD5X Falsa"
    assert seen == []  # primeiro contato não gera evento

    fake.start_print("Peca.3mf")
    await monitor.poll_once()
    assert kinds(seen) == ["started"]
    assert seen[0]["data"]["file"] == "Peca.3mf"
    assert seen[0]["data"]["printer"] == "AD5X Falsa"  # nome que a impressora informa
    assert seen[0]["data"]["printer_id"] == monitor.id

    await monitor.command("pause", by="telegram")
    await monitor.poll_once()
    assert kinds(seen)[-1] == "paused"
    assert seen[-1]["data"]["by"] == "telegram"

    await monitor.command("resume")
    await monitor.poll_once()
    assert kinds(seen)[-1] == "resumed"
    assert seen[-1]["data"]["by"] == "panel"

    fake.finish()
    await monitor.poll_once()
    assert kinds(seen) == ["started", "paused", "resumed", "finished"]
    assert seen[-1]["data"]["duration"] is not None
    assert [e["kind"] for e in monitor.events.recent()] == ["finished", "resumed", "paused", "started"]


async def test_pause_on_printer_screen(setup):
    fake, monitor, seen = setup
    fake.start_print()
    await monitor.poll_once()
    fake.machine_status = fake.move_mode = "PAUSED"
    await monitor.poll_once()
    assert seen[-1]["kind"] == "paused" and seen[-1]["data"]["by"] == "printer"


async def test_cancel_vs_finish(setup):
    fake, monitor, seen = setup
    await monitor.poll_once()
    fake.start_print()
    fake.advance(40)
    await monitor.poll_once()
    await monitor.command("cancel")
    await monitor.poll_once()
    assert kinds(seen) == ["started", "cancelled"]
    assert seen[-1]["data"]["progress"] == 40.0


async def test_completed_state(setup):
    fake, monitor, seen = setup
    await monitor.poll_once()
    fake.start_print()
    await monitor.poll_once()
    fake.finish(completed_state=True)
    await monitor.poll_once()
    assert kinds(seen) == ["started", "finished"]


async def test_started_while_vigia_was_off(setup):
    fake, monitor, seen = setup
    fake.start_print()
    await monitor.poll_once()
    assert seen == [] and monitor.status.active


async def test_offline_and_back(setup):
    fake, monitor, seen = setup
    fake.start_print()
    await monitor.poll_once()
    port = fake.port
    await fake.stop()
    for _ in range(OFFLINE_AFTER):
        await monitor.poll_once()
    assert not monitor.online
    assert kinds(seen) == ["offline"]
    assert seen[0]["data"]["was_active"] is True

    await fake.start(port=port)
    await monitor.poll_once()
    assert monitor.online
    assert kinds(seen) == ["offline", "online"]


async def test_custom_name_and_no_light_on_marlin_profile(setup):
    fake, monitor, seen = setup
    monitor.store.update_printer(monitor.id, name="Oficina")
    assert monitor.name == "Oficina"
    monitor.store.update_printer(monitor.id, profile="creality-ender-3-v3-se", serial_port="/dev/x")
    with pytest.raises(PrinterError, match="luz"):
        await monitor.command("light_on")


async def test_adjust_only_while_printing_and_within_limits(setup):
    fake, monitor, seen = setup
    await monitor.poll_once()
    with pytest.raises(Refused, match="não está imprimindo"):
        await monitor.adjust("nozzle", 215)

    fake.start_print()
    await monitor.poll_once()
    assert await monitor.adjust("nozzle", 214.6) == 215
    assert fake.nozzle[1] == 215.0
    assert seen[-1]["kind"] == "adjusted"
    assert {"setting": "nozzle", "value": 215.0, "shown": "215 °C", "by": "panel"}.items() <= seen[-1]["data"].items()

    with pytest.raises(Refused, match="limite"):
        await monitor.adjust("nozzle", 400)
    with pytest.raises(Refused, match="não aceita"):
        await monitor.adjust("speed", 120)   # a AD5X ainda não tem velocidade no perfil
    assert set(monitor.snapshot()["adjust"]) == {"nozzle", "bed"}


async def test_cancel_detected_when_printer_goes_busy_after_job(setup):
    # Ender: depois de cancelar uma pausa ela fica "ocupada" estacionando a cabeça, sem passar por "pronta"
    fake, monitor, seen = setup
    fake.start_print()
    await monitor.poll_once()
    from app.printer import base
    busy = base.PrinterStatus(state=base.BUSY)
    await monitor._transitions(base.PrinterStatus(state=base.PAUSED, file="Peca.3mf", progress=49.4), busy)
    assert kinds(seen)[-1] == "cancelled" and seen[-1]["data"]["file"] == "Peca.3mf"
    await monitor._transitions(busy, base.PrinterStatus(state=base.READY))
    assert kinds(seen).count("cancelled") == 1


async def test_eta_in_snapshot(setup, monkeypatch):
    import app.services.monitor as monitor_mod
    fake, monitor, _seen = setup
    now = [1000.0]
    monkeypatch.setattr(monitor_mod.time, "time", lambda: now[0])
    fake.start_print("Peca.3mf")
    for pct in (0, 0, 1, 2, 3):   # aquecendo, depois 1% a cada 300 s
        fake.advance(pct)
        await monitor.poll_once()
        now[0] += 300
    eta = monitor.snapshot()["eta"]
    assert eta["remaining"] == 97 * 300 - 300 and eta["finish_at"] == now[0] + eta["remaining"]
    fake.finish()
    await monitor.poll_once()
    assert monitor.snapshot()["eta"]["remaining"] is None

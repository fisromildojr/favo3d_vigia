import asyncio
import errno
import time

import pytest
import serial

from app.printer import base
from app.printer.marlin import MarlinClient, parse_current_file, parse_m115
from tests.fake_marlin import CAPS, CAPS_SD_AUTOREPORT, M115, FakeMarlin


@pytest.fixture
def fake():
    f = FakeMarlin()
    f.start()
    yield f
    f.stop()


@pytest.fixture
async def client(fake):
    c = MarlinClient(fake.port, command_timeout=1.0)
    yield c
    await c.close()


def test_parse_m115():
    info, caps = parse_m115([M115, *CAPS])
    assert info.firmware.startswith("Marlin V1.0.9_F401")
    assert info.machine_type == info.name == "Ender-3 V3 SE"
    assert caps["AUTOREPORT_TEMP"] and not caps["HOST_ACTION_COMMANDS"]


def test_parse_current_file():
    assert parse_current_file(" VASO~1.GCO Vaso grande.gcode") == "Vaso grande.gcode"
    assert parse_current_file(" VASO~1.GCO") == "VASO~1.GCO"
    assert parse_current_file(" (no file)") == ""


async def test_idle_and_autoreport_setup(fake, client):
    info = await client.info()
    assert info.name == "Ender-3 V3 SE"
    st = await client.status()
    assert st.state == base.READY and not st.active
    assert st.nozzle == 24.0 and st.bed_target == 0.0
    # a Ender real só anuncia o relatório automático de temperatura
    assert "M155 S5" in fake.commands and "M27 S5" not in fake.commands


async def test_sd_autoreport_enabled_when_advertised():
    fake = FakeMarlin(caps=CAPS_SD_AUTOREPORT)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=1.0)
    try:
        await client.status()
        assert "M155 S5" in fake.commands and "M27 S5" in fake.commands
    finally:
        await client.close()
        fake.stop()


async def test_print_pause_resume_cancel(fake, client):
    fake.start_print("Vaso grande.gcode")
    fake.advance(42)
    st = await client.status()
    assert st.state == base.PRINTING
    assert st.file == "Vaso grande.gcode" and st.progress == 42.0
    assert (st.nozzle, st.nozzle_target) == (210.0, 210.0)

    await client.pause()
    assert "M25" in fake.commands
    st = await client.status()
    assert st.progress == 42.0   # pausada, continua mostrando onde parou
    assert st.state == base.PAUSED and st.active  # "Not SD printing", mas o arquivo continua aberto

    await client.resume()
    assert (await client.status()).state == base.PRINTING

    await client.cancel()
    assert "M524" in fake.commands
    assert (await client.status()).state == base.READY


async def test_after_cancel_waits_for_the_abort_routine():
    # Ender 3 V3 SE: M79 S4 só depois que a rotina de fim do cancelamento terminou
    fake = FakeMarlin(abort_seconds=2.0)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=0.5, after_cancel=["M79 S4"])
    try:
        fake.start_print("Teste.gcode")
        fake.advance(20)
        assert (await client.status()).state == base.PRINTING
        await client.cancel()
        for _ in range(12):
            st = await client.status()
            assert "M79 S4" not in fake.commands or not fake.m79_too_early
            if "M79 S4" in fake.commands:
                break
            await asyncio.sleep(0.4)
        assert fake.commands.count("M79 S4") == 1 and not fake.m79_too_early
        assert fake.commands.index("M79 S4") > fake.commands.index("M524")
        assert st.state == base.READY
        await asyncio.sleep(0.5)
        await client.status()
        assert fake.commands.count("M79 S4") == 1   # uma vez só
    finally:
        await client.close()
        fake.stop()


async def test_no_after_cancel_without_profile(fake, client):
    fake.start_print()
    await client.status()
    await client.cancel()
    await client.status()
    assert not any(c.startswith("M79") for c in fake.commands)


async def test_adjustments_during_print(fake, client):
    fake.start_print("Vaso.gcode")
    fake.advance(10)
    st = await client.status()
    assert (st.speed, st.flow, st.fan, st.z_offset) == (100, 100, 0, 0.0)

    await client.adjust("nozzle", 215)
    await client.adjust("bed", 55)
    await client.adjust("speed", 120)
    await client.adjust("flow", 95)
    await client.adjust("fan", 50)
    assert {"M104 S215", "M140 S55", "M220 S120", "M221 S95", "M106 S128"} <= set(fake.commands)
    st = await client.status()
    assert (st.nozzle_target, st.bed_target, st.speed, st.flow, st.fan) == (215, 55, 120, 95, 50)
    await client.adjust("fan", 0)
    assert fake.commands[-1] == "M107" or "M107" in fake.commands

    # Z: o valor é o total desta impressão; manda só a diferença e sem mexer no offset da sonda
    await client.adjust("z", 0.04)
    await client.adjust("z", 0.02)
    assert "M290 Z0.040 P0" in fake.commands and "M290 Z-0.020 P0" in fake.commands
    assert abs(fake.babystep - 0.02) < 1e-9 and fake.probe_offset == -1.48
    assert (await client.status()).z_offset == 0.02

    # retomar uma pausa não zera o Z; uma impressão nova, sim
    await client.pause()
    await client.status()
    await client.resume()
    assert (await client.status()).z_offset == 0.02
    fake.finish()
    await client.status()
    fake.start_print("Outra.gcode")
    assert (await client.status()).z_offset == 0.0


async def test_speed_and_flow_back_to_100_after_the_print(fake, client):
    fake.start_print()
    await client.status()
    await client.adjust("speed", 130)
    assert fake.speed == 130 and fake.flow == 100
    await client.status()
    assert fake.speed == 130          # imprimindo: fica como o usuário pediu
    fake.finish()
    st = await client.status()
    assert fake.speed == 100 and st.speed == 100
    assert "M221 S100" not in fake.commands   # o fluxo o Vigia não mexeu


async def test_cancel_while_paused_turns_heaters_off(fake, client):
    # Marlin: pausada, o M524 só fecha o arquivo; o bico ficaria quente sem o Vigia desligar
    fake.start_print()
    await client.status()
    await client.pause()
    assert (await client.status()).state == base.PAUSED
    await client.cancel()
    st = await client.status()
    assert st.state == base.READY
    assert (fake.nozzle[1], fake.bed[1], fake.fan_pwm) == (0.0, 0.0, 0)
    assert fake.commands.index("M104 S0") > fake.commands.index("M524")


async def test_cancel_while_printing_leaves_heaters_to_the_firmware(fake, client):
    fake.start_print()
    await client.status()
    await client.cancel()
    assert "M104 S0" not in fake.commands


async def test_speed_read_back_from_printer(fake, client):
    fake.start_print()
    fake.speed, fake.flow = 80, 110   # mudados na tela da impressora
    st = await client.status()
    assert (st.speed, st.flow) == (80, 110)


async def test_pause_on_printer_screen(fake, client):
    fake.start_print()
    await client.status()
    fake.pause_on_screen()
    assert (await client.status()).state == base.PAUSED


async def test_done_printing_file_is_completed(fake, client):
    fake.start_print("Peca.gcode")
    await client.status()
    fake.finish()
    await asyncio.sleep(0.1)
    st = await client.status()
    assert st.state == base.COMPLETED and st.file == "Peca.gcode" and st.progress == 100.0
    fake.start_print("Outra.gcode")
    assert (await client.status()).state == base.PRINTING


async def test_firmware_without_m524():
    fake = FakeMarlin(support_m524=False)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=1.0)
    try:
        fake.start_print()
        await client.status()
        with pytest.raises(base.PrinterError, match="cancele na tela"):
            await client.cancel()
        assert "M25" in fake.commands
        assert (await client.status()).state == base.PAUSED
    finally:
        await client.close()
        fake.stop()


async def test_firmware_without_m27c_trusts_its_own_pause():
    fake = FakeMarlin(support_m27c=False)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=1.0)
    try:
        fake.start_print()
        assert (await client.status()).state == base.PRINTING
        await client.pause()
        assert (await client.status()).state == base.PAUSED
        await client.resume()
        assert (await client.status()).state == base.PRINTING
    finally:
        await client.close()
        fake.stop()


async def test_busy_printer_is_not_flooded_nor_offline(fake, client):
    await client.status()
    fake.start_print()
    fake.block(2.5)  # aquecendo a mesa: não responde "ok"
    sent_before = len(fake.commands)
    t0 = time.monotonic()
    st = await client.status()   # M105 fica sem "ok"
    st = await client.status()   # não manda mais nada enquanto isso
    assert len(fake.commands) == sent_before + 1
    assert time.monotonic() - t0 < 2.5
    # só a temperatura chega sozinha (como na Ender real): "ocupada", nem "pronta" nem "sem conexão"
    await asyncio.sleep(1.2)
    st = await client.status()
    assert st.state == base.BUSY and st.nozzle is not None
    await asyncio.sleep(1.5)     # terminou de aquecer: o "ok" chega e a fila volta ao normal
    st = await client.status()
    assert len(fake.commands) > sent_before + 1
    assert st.state == base.PRINTING and not client._outstanding


async def test_busy_with_sd_autoreport_keeps_printing():
    fake = FakeMarlin(caps=CAPS_SD_AUTOREPORT)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=1.0)
    try:
        await client.status()
        fake.start_print()
        fake.block(2.5)
        await client.status()
        await asyncio.sleep(1.2)   # o "SD printing byte" chega sozinho mesmo com a fila presa
        st = await client.status()
        assert st.state == base.PRINTING
    finally:
        await client.close()
        fake.stop()


async def test_missing_port_message():
    c = MarlinClient("/dev/serial/by-id/nao-existe")
    with pytest.raises(base.PrinterError, match="não encontrada"):
        await c.status()


def test_io_error_message_points_to_power_and_cable():
    c = MarlinClient("/dev/ttyUSB0")
    e = serial.SerialException(errno.EIO, "could not open port /dev/ttyUSB0: [Errno 5] Input/output error")
    assert "impressora está ligada" in c._open_error(e)


async def test_port_in_use_by_another_program(fake, client):
    await client.status()
    other = MarlinClient(fake.port, command_timeout=0.5)
    with pytest.raises(base.PrinterError, match="ocupada por outro programa"):
        await other.status()


async def test_silent_port_reports_baud_hint():
    fake = FakeMarlin()
    fake.start()
    fake._stop.set()  # a "impressora" não responde nada
    fake._thread.join()
    client = MarlinClient(fake.port, command_timeout=0.3)
    try:
        with pytest.raises(base.PrinterError, match="baud"):
            await client.status()
    finally:
        await client.close()
        fake.stop()


async def test_reset_on_open_is_tolerated(fake, client):
    await client.status()
    client._outstanding = 1
    client._oldest_sent = time.monotonic()
    fake.emit("start")
    st = await client.status()
    assert client.reset_seen and st.state == base.READY


async def _until_done(client, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        st = await client.status()
        cal = client.calibration()
        if cal and not cal["running"]:
            return st, cal
        await asyncio.sleep(0.2)
    raise AssertionError("a calibração não terminou")


async def test_leveling_runs_home_g29_saves_and_reads_mesh():
    fake = FakeMarlin(calib_seconds=1.0)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=0.5)
    try:
        await client.status()
        await client.calibrate("leveling")
        assert (await client.status()).state == base.BUSY
        _, cal = await _until_done(client)
        assert cal["ok"] and cal["kind"] == "leveling"
        assert [c for c in fake.commands if c in ("G28", "G29", "M500", "M420 V")] == ["G28", "G29", "M500", "M420 V"]
        assert cal["result"]["mesh"][0] == [round(v * 0.5, 3) for v in (-0.469, -0.160, 0.138, 0.401)]  # a nova
        assert cal["result"]["range"] == 0.435
        assert (await client.status()).state == base.READY
    finally:
        await client.close()
        fake.stop()


async def test_pid_autotune_saves_values_and_counts_cycles():
    fake = FakeMarlin(calib_seconds=1.5)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=0.5)
    try:
        await client.status()
        await client.calibrate("pid_nozzle", 220)
        cycles = []
        end = time.monotonic() + 10
        while time.monotonic() < end:
            await client.status()
            cal = client.calibration()
            cycles.append(cal["progress"].get("cycle", 0))
            if not cal["running"]:
                break
            await asyncio.sleep(0.15)
        assert cal["ok"] and cal["result"] == {"kp": 20.73, "ki": 1.41, "kd": 76.15}
        assert "M303 E0 S220 C8 U1" in fake.commands
        assert max(cycles) == 8 and fake.saved == 1
    finally:
        await client.close()
        fake.stop()


async def test_pid_failure_is_not_saved():
    fake = FakeMarlin(calib_seconds=0.6, pid_fail=True)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=0.5)
    try:
        await client.status()
        await client.calibrate("pid_bed", 60)
        _, cal = await _until_done(client)
        assert "M303 E-1 S60 C8 U1" in fake.commands
        assert not cal["ok"] and "Temperature too high" in cal["error"]
        assert fake.saved == 0
    finally:
        await client.close()
        fake.stop()


async def test_pid_can_be_stopped():
    fake = FakeMarlin(calib_seconds=30)
    fake.start()
    client = MarlinClient(fake.port, command_timeout=0.5)
    try:
        await client.status()
        await client.calibrate("pid_nozzle", 200)
        await asyncio.sleep(0.3)
        await client.stop_calibration()
        _, cal = await _until_done(client)
        assert cal["error"] == "interrompida" and fake.saved == 0
        assert {"M108", "M104 S0", "M140 S0"} <= set(fake.commands)
    finally:
        await client.close()
        fake.stop()


async def test_calibration_refused_while_printing_and_leveling_cannot_stop(fake, client):
    fake.start_print()
    await client.status()
    with pytest.raises(base.PrinterError, match="ocupada"):
        await client.calibrate("leveling")
    fake.finish()
    await client.status()
    await client.calibrate("mesh")      # só lê a malha salva
    _, cal = await _until_done(client)
    assert cal["ok"] and cal["result"]["range"] == 0.87


async def test_mesh_edit_changes_only_those_points_and_saves(fake, client):
    await client.status()
    await client.calibrate("mesh_edit", points=[(0, 0, -0.40), (3, 3, 0.20)])
    _, cal = await _until_done(client)
    assert cal["ok"], cal["error"]
    assert [c for c in fake.commands if c.startswith(("M421", "M500", "M420", "G29"))] == \
        ["M421 I0 J0 Z-0.400", "M421 I3 J3 Z0.200", "M500", "M420 V"]
    assert fake.saved_mesh[0] == [-0.40, -0.160, 0.138, 0.401]     # linha 0 (frente), coluna 0 mudou
    assert fake.saved_mesh[3] == [-0.160, -0.068, 0.050, 0.20]
    assert fake.saved_mesh[1] == [-0.426, -0.183, 0.081, 0.347]    # o resto ficou como estava
    assert cal["result"]["mesh"][0][0] == -0.40


async def test_mesh_edit_error_does_not_save(fake, client):
    await client.status()
    await client.calibrate("mesh_edit", points=[(0, 0, -0.40), (9, 9, 0.1)])
    _, cal = await _until_done(client)
    assert not cal["ok"] and "nada foi salvo" in cal["error"]
    assert "M500" not in fake.commands and "M501" in fake.commands
    assert fake.mesh[0][0] == -0.469     # o M501 desfez o ponto que tinha mudado na memória

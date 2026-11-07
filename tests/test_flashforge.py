import pytest

from app.printer import flashforge as ff
from tests.fake_printer import FakePrinter

# Respostas reais da AD5X (firmware v3.1.7) capturadas em 2026-11-03, imprimindo
REAL_M119 = ["Endstop: X-max: 110 Y-max: 110 Z-min: 0", "MachineStatus: BUILDING", "MoveMode: HOMING",
             "Status: S:1 L:0 J:0 F:0", "LED: 1", "CurrentFile: Sagrada_Familia_Atualizada.3mf"]
REAL_M27 = ["SD printing byte 67/100", "Layer: 299/544"]
REAL_M105 = ["T0:220.2/220.0 T1:0.0/0.0 B:65.1/65.0"]
REAL_M115 = ["Machine Type: Flashforge AD5X", "Machine Name: AD5X", "Firmware: v3.1.7", "SN: SNMVTF0000000",
             "X: 220 Y: 220 Z: 220", "Tool Count: 1", "Mac Address:24:A1:0D:B7:49:7A"]


def test_parse_real_status():
    st = ff.parse_status(REAL_M119, REAL_M27, REAL_M105)
    assert st.state == ff.PRINTING
    assert st.active
    assert st.file == "Sagrada_Familia_Atualizada.3mf"
    assert st.progress == 67.0
    assert (st.layer, st.layer_total) == (299, 544)
    assert (st.nozzle, st.nozzle_target, st.bed, st.bed_target) == (220.2, 220.0, 65.1, 65.0)
    assert st.led is True


def test_parse_real_info():
    info = ff.parse_info(REAL_M115)
    assert info.machine_type == "Flashforge AD5X"
    assert info.firmware == "v3.1.7"
    assert info.serial == "SNMVTF0000000"
    assert info.mac == "24:A1:0D:B7:49:7A"


@pytest.mark.parametrize("ms,mm,expected", [
    ("READY", "READY", ff.READY),
    ("BUILDING_FROM_SD", "MOVING", ff.PRINTING),
    ("PAUSED", "PAUSED", ff.PAUSED),
    ("BUILDING", "PAUSED", ff.PAUSED),
    ("BUILDING_COMPLETED", "READY", ff.COMPLETED),
    ("BUSY", "READY", ff.BUSY),
    ("ERROR", "READY", ff.ERROR),
    ("???", "", ff.UNKNOWN),
])
def test_normalize_state(ms, mm, expected):
    assert ff.normalize_state(ms, mm) == expected


async def test_client_against_fake_printer():
    fake = FakePrinter()
    port = await fake.start()
    try:
        client = ff.FlashforgeClient("127.0.0.1", port, timeout=2)
        info = await client.info()
        assert info.name == "AD5X Falsa"
        assert (await client.status()).state == ff.READY

        fake.start_print("Peca.3mf", layers=200)
        fake.advance(50)
        st = await client.status()
        assert st.state == ff.PRINTING and st.progress == 50.0 and st.layer == 100

        await client.pause()
        assert (await client.status()).state == ff.PAUSED
        await client.resume()
        assert (await client.status()).state == ff.PRINTING
        await client.light(False)
        assert (await client.status()).led is False
        await client.cancel()
        assert (await client.status()).state == ff.READY

        # só as ações pedem o controle, e sempre o devolvem
        assert fake.commands[0] in ("~M115", "~M119")
        assert fake.commands.count("~M601 S1") == fake.commands.count("~M602") == 4
    finally:
        await fake.stop()


async def test_adjust_temperatures():
    fake = FakePrinter()
    port = await fake.start()
    try:
        client = ff.FlashforgeClient("127.0.0.1", port, timeout=2)
        fake.start_print()
        await client.adjust("nozzle", 215)
        await client.adjust("bed", 60)
        st = await client.status()
        assert (st.nozzle_target, st.bed_target) == (215.0, 60.0)
        i = fake.commands.index("~M104 S215")
        assert fake.commands[i - 1] == "~M601 S1" and fake.commands[i + 1] == "~M602"
        with pytest.raises(ff.PrinterError, match="não aceita"):
            await client.adjust("speed", 120)
    finally:
        await fake.stop()


async def test_control_refused_still_shows_status():
    # visto na AD5X real: o container antigo caiu no meio de uma sessão e ela passou a responder
    # "Control failed." ao ~M601, mas as consultas continuaram funcionando
    fake = FakePrinter()
    fake.refuse_control = True
    port = await fake.start()
    try:
        client = ff.FlashforgeClient("127.0.0.1", port, timeout=2)
        assert (await client.status()).state == ff.READY
        with pytest.raises(ff.PrinterError, match="recusou o controle"):
            await client.pause()
    finally:
        await fake.stop()


async def test_connection_refused():
    fake = FakePrinter()
    port = await fake.start()
    await fake.stop()
    with pytest.raises(ff.PrinterError, match="sem conexão"):
        await ff.FlashforgeClient("127.0.0.1", port, timeout=1).status()


async def test_unconfigured_host():
    with pytest.raises(ff.PrinterError):
        await ff.FlashforgeClient("").status()

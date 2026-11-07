import json

import httpx
import pytest

from app.config import ConfigStore, PrinterConfig
from app.services.events import EventLog
from app.services.monitor import Fleet
from app.services.telegram import MAX_ATTEMPTS_PER_CHAT, TelegramBot
from tests.fake_printer import FakePrinter

TOKEN = "123:ABC"
OWNER = 1001
STRANGER = 2002


class FakeTelegram:
    """Responde como a API do Telegram e guarda o que o bot enviou."""

    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.raw: list[tuple[str, bytes]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[1]
        if request.url.path.split("/")[1] != f"bot{TOKEN}":
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        body = {}
        if request.headers.get("content-type", "").startswith("application/json"):
            body = json.loads(request.content or b"{}")
        self.sent.append((method, body))
        self.raw.append((method, request.content))
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "vigia_teste_bot"}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def texts(self, chat_id=None):
        return [b.get("text", "") for m, b in self.sent
                if m == "sendMessage" and (chat_id is None or b.get("chat_id") == chat_id)]


def msg(chat_id, text, update_id=1):
    return {"update_id": update_id, "message": {"chat": {"id": chat_id}, "text": text}}


def callback(chat_id, data, update_id=9):
    return {"update_id": update_id, "callback_query": {"id": "q1", "data": data,
                                                       "message": {"chat": {"id": chat_id}}}}


def last_buttons(tg):
    ask = [b for m, b in tg.sent if m == "sendMessage" and "reply_markup" in b][-1]
    return [btn for row in ask["reply_markup"]["inline_keyboard"] for btn in row]


@pytest.fixture
async def env(tmp_path):
    fake = FakePrinter()
    port = await fake.start()
    store = ConfigStore(tmp_path)
    store.add_printer(PrinterConfig(host="127.0.0.1", port=port))
    store.update(telegram={"enabled": True, "token": TOKEN, "pairing_code": "424242"})
    events = EventLog(tmp_path / "eventos.db")
    fleet = Fleet(store, events)
    await fleet.sync()
    monitor = fleet.ordered()[0]
    tg = FakeTelegram()
    http = httpx.AsyncClient(transport=httpx.MockTransport(tg.handler))
    bot = TelegramBot(store, fleet, http=http, api_base="https://tg.test")
    fleet.listeners.append(bot.on_event)
    yield fake, store, monitor, bot, tg
    await fleet.stop()
    await http.aclose()
    events.close()
    await fake.stop()


@pytest.fixture
async def two(env, tmp_path):
    """Duas impressoras: a AD5X falsa do ``env`` e uma segunda, também falsa."""
    fake, store, monitor, bot, tg = env
    fake2 = FakePrinter()
    port2 = await fake2.start()
    store.add_printer(PrinterConfig(name="Ender", host="127.0.0.1", port=port2))
    await bot.fleet.sync()
    second = bot.fleet.ordered()[1]
    store.update(telegram={"chat_ids": [OWNER]})
    yield fake, fake2, monitor, second, bot, tg
    await fake2.stop()


async def test_validate_token(env):
    *_, bot, _tg = env
    assert await bot.validate_token(TOKEN) == "vigia_teste_bot"


async def test_pairing_with_deep_link(env):
    _fake, store, _m, bot, tg = env
    await bot.handle(msg(OWNER, "/start 424242"))
    assert store.config.telegram.chat_ids == [OWNER]
    assert store.config.telegram.pairing_code != "424242"  # código é de uso único
    assert "Pronto" in tg.texts(OWNER)[0]


async def test_stranger_cannot_command(env):
    fake, store, monitor, bot, tg = env
    fake.start_print()
    await monitor.poll_once()
    await bot.handle(msg(STRANGER, "/pausar"))
    assert store.config.telegram.chat_ids == []
    assert "~M25" not in fake.commands
    assert "autorizado" in tg.texts(STRANGER)[0]


async def test_lockout_after_wrong_codes(env):
    _fake, store, _m, bot, tg = env
    for i in range(MAX_ATTEMPTS_PER_CHAT):
        await bot.handle(msg(STRANGER, f"00000{i}"))
    await bot.handle(msg(STRANGER, "424242"))  # certo, mas o chat já está bloqueado
    assert store.config.telegram.chat_ids == []
    assert "Muitas tentativas" in tg.texts(STRANGER)[-1]


async def test_owner_pauses_and_cancel_asks_first(env):
    fake, store, monitor, bot, tg = env
    store.update(telegram={"chat_ids": [OWNER]})
    fake.start_print("Vaso.3mf")
    await monitor.poll_once()

    await bot.handle(msg(OWNER, "/pausar"))
    assert "~M25" in fake.commands

    await bot.handle(msg(OWNER, "/cancelar"))
    assert "~M26" not in fake.commands  # só pergunta
    datas = [b["callback_data"] for b in last_buttons(tg)]
    assert datas == [f"cancel!:{monitor.id}", "cancel-no"]

    await bot.handle(callback(OWNER, f"cancel!:{monitor.id}"))
    assert "~M26" in fake.commands


async def test_old_buttons_without_printer_id_still_work(env):
    fake, store, monitor, bot, _tg = env
    store.update(telegram={"chat_ids": [OWNER]})
    fake.start_print()
    await monitor.poll_once()
    await bot.handle(callback(OWNER, "pause"))
    assert "~M25" in fake.commands


async def test_status_text(env):
    fake, store, monitor, bot, _tg = env
    fake.start_print("Vaso.3mf", layers=200)
    fake.advance(25)
    await monitor.poll_once()
    text = bot.status_text(monitor)
    assert "AD5X Falsa" in text and "Imprimindo" in text and "Vaso.3mf" in text and "25.0%" in text and "camada 50/200" in text
    assert "Calculando o tempo restante" in text


async def test_event_notification_goes_to_paired_chats(env):
    fake, store, monitor, _bot, tg = env
    store.update(telegram={"chat_ids": [OWNER]})
    await monitor.poll_once()
    fake.start_print("Vaso.3mf")
    await monitor.poll_once()
    texts = tg.texts(OWNER)
    assert texts and texts[-1].startswith("▶️ AD5X Falsa · impressão iniciada: Vaso.3mf")


async def test_notifications_can_be_turned_off(env):
    fake, store, monitor, _bot, tg = env
    store.update(telegram={"chat_ids": [OWNER], "notify_start": False})
    await monitor.poll_once()
    fake.start_print()
    await monitor.poll_once()
    assert tg.texts(OWNER) == []


async def test_english(env):
    fake, store, monitor, bot, _tg = env
    store.update(language="en")
    fake.start_print("Vase.3mf")
    await monitor.poll_once()
    assert "Printing" in bot.status_text(monitor)


async def test_two_printers_pause_asks_which_only_when_both_print(two):
    fake, fake2, first, second, bot, tg = two
    fake.start_print("A.3mf")
    await first.poll_once()
    await second.poll_once()
    await bot.handle(msg(OWNER, "/pausar"))           # só a primeira imprime: age direto
    assert "~M25" in fake.commands and "~M25" not in fake2.commands
    assert tg.texts(OWNER)[-1].startswith("AD5X Falsa")

    fake.machine_status, fake.move_mode = "BUILDING", "MOVING"  # retomada na tela
    fake2.start_print("B.3mf")
    await first.poll_once()
    await second.poll_once()
    await bot.handle(msg(OWNER, "/pausar"))           # as duas imprimem: pergunta qual
    assert tg.texts(OWNER)[-1] == "Qual impressora?"
    buttons = last_buttons(tg)
    assert [b["text"] for b in buttons] == ["AD5X Falsa", "Ender"]
    await bot.handle(callback(OWNER, buttons[1]["callback_data"]))
    assert "~M25" in fake2.commands


async def test_two_printers_by_name_and_number(two):
    fake, fake2, first, second, bot, tg = two
    fake2.start_print("B.3mf")
    await second.poll_once()
    await bot.handle(msg(OWNER, "/pausar ender"))
    assert "~M25" in fake2.commands
    await bot.handle(msg(OWNER, "/retomar 2"))
    assert "~M24" in fake2.commands
    await bot.handle(msg(OWNER, "/pausar xyz"))
    assert "Não achei" in tg.texts(OWNER)[-1]


async def test_two_printers_nothing_to_resume(two):
    *_, bot, tg = two
    await bot.handle(msg(OWNER, "/retomar"))
    assert tg.texts(OWNER)[-1] == "Nenhuma impressora está pausada."


async def test_status_lists_every_printer(two):
    fake, fake2, first, second, bot, tg = two
    await first.poll_once()
    await second.poll_once()
    await bot.handle(msg(OWNER, "/status"))
    texts = tg.texts(OWNER)
    assert any(t.startswith("🖨️ AD5X Falsa") for t in texts)
    assert any(t.startswith("🖨️ Ender") for t in texts)


async def test_cancel_with_two_printers_still_confirms(two):
    fake, fake2, first, second, bot, tg = two
    fake.start_print("A.3mf")
    fake2.start_print("B.3mf")
    await first.poll_once()
    await second.poll_once()
    await bot.handle(msg(OWNER, "/cancelar"))
    which = last_buttons(tg)
    assert [b["callback_data"] for b in which] == [f"cancel?:{first.id}", f"cancel?:{second.id}"]
    await bot.handle(callback(OWNER, which[1]["callback_data"]))
    assert "~M26" not in fake2.commands               # escolher a impressora ainda não cancela
    assert last_buttons(tg)[0]["callback_data"] == f"cancel!:{second.id}"
    await bot.handle(callback(OWNER, f"cancel!:{second.id}"))
    assert "~M26" in fake2.commands and "~M26" not in fake.commands


async def test_adjust_from_telegram(env):
    fake, store, monitor, bot, tg = env
    store.update(telegram={"chat_ids": [OWNER]})
    fake.start_print()
    await monitor.poll_once()
    before = len(tg.texts())
    await bot.handle(msg(OWNER, "/ajustar bico 215"))
    assert fake.nozzle[1] == 215.0 and "Bico: 215 °C" in tg.texts()[-1]
    await monitor.poll_once()
    await bot.handle(msg(OWNER, "/ajustar bico -10"))
    assert fake.nozzle[1] == 205.0 and "205 °C" in tg.texts()[-1]
    await bot.handle(msg(OWNER, "/ajustar velocidade 120"))
    assert "não aceita" in tg.texts()[-1]
    await bot.handle(msg(OWNER, "/ajustar"))
    assert "Exemplos" in tg.texts()[-1]
    # cada pedido teve uma resposta só: o evento "adjusted" não vira aviso extra
    assert len(tg.texts()) == before + 4


async def test_adjust_asks_which_when_two_print(two):
    fake, fake2, monitor, second, bot, tg = two
    fake.start_print()
    fake2.start_print()
    await monitor.poll_once()
    await second.poll_once()
    await bot.handle(msg(OWNER, "/ajustar mesa 60"))
    buttons = last_buttons(tg)
    assert [b["callback_data"] for b in buttons] == [f"adj:{monitor.id}:bed:60", f"adj:{second.id}:bed:60"]
    await bot.handle(callback(OWNER, f"adj:{second.id}:bed:60"))
    assert fake2.bed[1] == 60.0 and fake.bed[1] == 65.0
    await bot.handle(msg(OWNER, "/ajustar ender mesa 55"))
    assert fake2.bed[1] == 55.0


async def test_calibration_events_text(env):
    fake, store, monitor, bot, tg = env
    text = bot.event_text({"kind": "calibrated", "data": {
        "printer": "Ender", "calibration": "pid_nozzle", "summary": "Kp 20.73 · Ki 1.41 · Kd 76.15"}})
    assert text == "✅ Ender · Calibração de temperatura do bico concluída: Kp 20.73 · Ki 1.41 · Kd 76.15"
    store.update(telegram={"chat_ids": [OWNER]})
    before = len(tg.texts())
    await bot.on_event({"kind": "calibration_started", "data": {"calibration": "leveling", "by": "panel"}}, monitor)
    assert len(tg.texts()) == before   # o começo não vira aviso
    await bot.on_event({"kind": "calibration_failed", "data": {"calibration": "leveling", "error": "x"}}, monitor)
    assert "Nivelamento da mesa falhou: x" in tg.texts()[-1]


async def test_photo_command_sends_every_camera(env):
    from app.config import CameraConfig
    from tests.test_timelapse import FakeCamera
    fake, store, monitor, bot, tg = env
    store.update(telegram={"chat_ids": [OWNER]})
    await monitor.poll_once()
    geral, mesa = FakeCamera(CameraConfig(name="Visão geral")), FakeCamera(CameraConfig(name=""))
    monitor.cameras = {"a": geral, "b": mesa}
    await bot.handle(msg(OWNER, "/foto"))
    method, body = tg.raw[-1]
    assert method == "sendMediaGroup"
    media = json.loads(body.split(b'name="media"\r\n\r\n')[1].split(b"\r\n--")[0])
    assert [m["caption"].split("\n")[0] for m in media] == ["Visão geral", "Câmera 2"]   # sem nome: pela posição
    assert "AD5X Falsa" in media[0]["caption"] and media[1]["media"] == "attach://foto1"
    assert body.count(b"image/jpeg") == 2
    # câmera principal sem imagem: o aviso usa a outra
    geral.ok = False
    assert monitor.photo() is not None
    await bot.handle(msg(OWNER, "/foto"))
    assert tg.raw[-1][0] == "sendPhoto"

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.fake_marlin import FakeMarlin
from tests.fake_printer import FakePrinter


def fake_telegram(request: httpx.Request) -> httpx.Response:
    if "bot999:GOOD" not in request.url.path:
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
    return httpx.Response(200, json={"ok": True, "result": {"username": "meu_vigia_bot"}})


@pytest.fixture
def printer():
    fake = FakePrinter()
    fake.start_in_thread()
    yield fake
    fake.stop_thread()


@pytest.fixture
def marlin():
    fake = FakeMarlin()
    fake.start()
    yield fake
    fake.stop()


def add(client, **body):
    r = client.post("/api/impressoras", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.fixture
def client(tmp_path):
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake_telegram))
    app = create_app(tmp_path, start_background=False, telegram_api="https://tg.test", http=http)
    with TestClient(app) as c:
        c.data_dir = tmp_path
        yield c


def test_first_run_opens_wizard_and_persists_config(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/configurar"
    assert client.get("/configurar").status_code == 200
    saved = json.loads((client.data_dir / "config.json").read_text())
    assert saved["setup_done"] is False
    assert len(saved["telegram"]["pairing_code"]) == 6


def test_wizard_flow(client, printer):
    body = {"profile": "flashforge-ad5x", "host": "127.0.0.1", "port": printer.port}
    r = client.post("/api/impressoras/testar", json=body)
    assert r.status_code == 200 and r.json()["info"]["name"] == "AD5X Falsa"

    r = client.post("/api/impressoras", json={**body, "host": " 127.0.0.1 "})
    pid = r.json()["id"]
    [p] = r.json()["config"]["printers"]
    assert p["host"] == "127.0.0.1" and p["driver"] == "flashforge" and p["id"] == pid

    r = client.post("/api/impressoras/testar", json={**body, "id": pid})  # usa o monitor dela
    assert r.status_code == 200

    client.put(f"/api/impressoras/{pid}/camera", json={"enabled": False, "source": ""})
    client.post("/api/configuracao/concluir")
    r = client.get("/")
    assert r.status_code == 200 and "Vigia" in r.text


def test_printer_test_error(client):
    r = client.post("/api/impressoras/testar", json={"profile": "flashforge-ad5x", "host": "127.0.0.1", "port": 1})
    assert r.status_code == 400 and "sem conexão" in r.json()["detail"]


def test_printer_validation(client):
    assert client.post("/api/impressoras", json={"profile": "nao-existe", "host": "x"}).status_code == 400
    r = client.post("/api/impressoras", json={"profile": "creality-ender-3-v3-se"})
    assert r.status_code == 400 and "porta USB" in r.json()["detail"]
    r = client.post("/api/impressoras", json={"profile": "flashforge-ad5x"})
    assert r.status_code == 400 and "IP" in r.json()["detail"]


def test_actions_reach_printer(client, printer):
    pid = add(client, profile="flashforge-ad5x", host="127.0.0.1", port=printer.port)
    printer.start_print()
    assert client.post(f"/api/impressoras/{pid}/pausar").status_code == 200
    assert printer.machine_status == "PAUSED"
    assert client.post(f"/api/impressoras/{pid}/retomar").status_code == 200
    assert client.post(f"/api/impressoras/{pid}/explodir").status_code == 404
    assert client.post("/api/impressoras/naoexiste/pausar").status_code == 404


def test_cross_site_post_is_blocked(client, printer):
    pid = add(client, profile="flashforge-ad5x", host="127.0.0.1", port=printer.port)
    printer.start_print()
    r = client.post(f"/api/impressoras/{pid}/cancelar", headers={"Origin": "http://site-malicioso.example"})
    assert r.status_code == 403
    assert printer.machine_status == "BUILDING"


def test_usb_printer_end_to_end(client, marlin):
    body = {"profile": "creality-ender-3-v3-se", "serial_port": marlin.port}
    r = client.post("/api/impressoras/testar", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["info"]["name"] == "Ender-3 V3 SE"
    pid = add(client, **body)
    marlin.start_print("Vaso.gcode")
    assert client.post(f"/api/impressoras/{pid}/pausar").status_code == 200
    assert "M25" in marlin.commands
    r = client.post(f"/api/impressoras/{pid}/luz-ligar")
    assert r.status_code == 502 and "luz" in r.json()["detail"]
    r = client.post("/api/impressoras/testar", json={**body, "id": pid})  # reaproveita a porta aberta
    assert r.status_code == 200 and r.json()["status"]["state"] == "paused"
    snap = client.get("/api/estado").json()["printers"][0]
    assert snap["driver"] == "marlin" and snap["capabilities"] == {"light": False, "layers": False, "camera": False}


def test_same_usb_port_or_webcam_cannot_be_shared(client, marlin, printer):
    add(client, profile="creality-ender-3-v3-se", serial_port=marlin.port)
    r = client.post("/api/impressoras", json={"profile": "marlin-usb", "serial_port": marlin.port})
    assert r.status_code == 400 and "já é usada" in r.json()["detail"]
    a = client.get("/api/config").json()["printers"][0]["id"]
    b = add(client, profile="flashforge-ad5x", host="127.0.0.1", port=printer.port)
    assert client.put(f"/api/impressoras/{a}/camera", json={"enabled": True, "source": "/dev/video7"}).status_code == 200
    r = client.put(f"/api/impressoras/{b}/camera", json={"enabled": True, "source": "/dev/video7"})
    assert r.status_code == 400 and "webcam" in r.json()["detail"]
    # câmera IP pode ser compartilhada
    assert client.put(f"/api/impressoras/{b}/camera", json={"enabled": False, "source": "rtsp://cam/1"}).status_code == 200


def test_edit_and_remove_printer(client, printer):
    pid = add(client, profile="flashforge-ad5x", host="127.0.0.1", port=printer.port)
    r = client.put(f"/api/impressoras/{pid}", json={"profile": "flashforge-ad5x", "name": "Sala",
                                                     "host": "127.0.0.1", "port": printer.port})
    assert r.json()["printers"][0]["name"] == "Sala"
    assert client.get("/api/estado").json()["printers"][0]["name"] == "Sala"
    assert client.delete(f"/api/impressoras/{pid}").json()["printers"] == []
    assert client.get("/api/estado").json()["printers"] == []
    assert client.delete(f"/api/impressoras/{pid}").status_code == 404


def test_profiles_and_serial_ports(client):
    profiles = client.get("/api/perfis").json()
    ender = next(p for p in profiles if p["id"] == "creality-ender-3-v3-se")
    assert ender["driver"] == "marlin" and ender["defaults"]["baudrate"] == 115200
    assert "cartão SD" in ender["hint"]
    c5 = next(p for p in profiles if p["id"] == "flashforge-creator-5")
    assert c5["name"] == "Flashforge Creator 5" and c5["driver"] == "flashforge"
    assert c5["defaults"]["port"] == 8898 and c5["lan_api"] and c5["lan_required"]
    assert isinstance(client.get("/api/portas-seriais").json(), list)


def test_telegram_token_is_validated_and_masked(client):
    r = client.put("/api/config/telegram", json={"enabled": True, "token": "bad"})
    assert r.status_code == 400

    r = client.put("/api/config/telegram", json={"enabled": True, "token": "bot999:GOOD"[3:]})
    assert r.status_code == 200
    tg = r.json()["telegram"]
    assert "token" not in tg and tg["token_set"] and tg["token_hint"] == "…GOOD"
    assert tg["bot_username"] == "meu_vigia_bot"
    assert "GOOD" not in client.get("/api/config").text.replace("…GOOD", "")

    # token None mantém o atual
    r = client.put("/api/config/telegram", json={"enabled": True, "notify_start": False})
    assert r.json()["telegram"]["token_set"] and r.json()["telegram"]["notify_start"] is False

    # "" apaga
    r = client.put("/api/config/telegram", json={"enabled": True, "token": ""})
    assert r.json()["telegram"]["token_set"] is False


def test_state_endpoint(client):
    s = client.get("/api/estado").json()
    assert s["printers"] == [] and s["setup_done"] is False


def test_language_switch(client):
    client.put("/api/config/geral", json={"language": "en"})
    assert "Let's connect Vigia" in client.get("/configurar").text
    assert client.put("/api/config/geral", json={"language": "xx"}).status_code == 400


def test_snapshot_without_camera(client, printer):
    pid = add(client, profile="flashforge-ad5x", host="127.0.0.1", port=printer.port)
    assert client.get(f"/api/impressoras/{pid}/foto.jpg").status_code == 503
    assert client.get("/api/impressoras/naoexiste/foto.jpg").status_code == 404


def test_adjust_usb_printer(client, marlin):
    pid = add(client, profile="creality-ender-3-v3-se", serial_port=marlin.port)
    mon = client.app.state.svc.fleet.get(pid)
    client.portal.call(mon.poll_once)
    r = client.post(f"/api/impressoras/{pid}/ajustar", json={"kind": "speed", "value": 120})
    assert r.status_code == 409 and "não está imprimindo" in r.json()["detail"]

    marlin.start_print("Vaso.gcode")
    client.portal.call(mon.poll_once)
    r = client.post(f"/api/impressoras/{pid}/ajustar", json={"kind": "speed", "value": 120})
    assert r.status_code == 200 and r.json()["value"] == 120
    assert "M220 S120" in marlin.commands
    assert client.post(f"/api/impressoras/{pid}/ajustar", json={"kind": "z", "value": 0.5}).status_code == 409
    assert client.post(f"/api/impressoras/{pid}/ajustar", json={"kind": "laser", "value": 1}).status_code == 422
    client.portal.call(mon.poll_once)
    snap = client.get("/api/estado").json()["printers"][0]
    assert set(snap["adjust"]) == {"nozzle", "bed", "speed", "flow", "fan", "z"}
    assert snap["status"]["speed"] == 120
    events = client.get("/api/eventos").json()
    events = events if isinstance(events, list) else events.get("events", [])
    assert any(e["kind"] == "adjusted" and e["data"]["setting"] == "speed" for e in events)


def test_bot_token_never_reaches_the_logs(capsys):
    import logging

    from app.main import RedactTokens
    record = logging.LogRecord("httpx", logging.INFO, __file__, 1,
                               "POST https://api.telegram.org/bot%s/getUpdates", ("123456789:FAKEtokenFAKEtokenFAKEtoken_0123456",), None)
    RedactTokens().filter(record)
    assert "FAKEtoken" not in record.getMessage() and "<token>" in record.getMessage()


def _poll_until(client, mon, cond, seconds=12.0):
    import time as _t
    end = _t.monotonic() + seconds
    while _t.monotonic() < end:
        client.portal.call(mon.poll_once)
        if cond():
            return
        _t.sleep(0.2)
    raise AssertionError("tempo esgotado")


def test_calibration_from_panel(client, marlin, printer):
    pid = add(client, profile="creality-ender-3-v3-se", serial_port=marlin.port)
    ff = add(client, profile="flashforge-ad5x", host="127.0.0.1", port=printer.port)
    mon = client.app.state.svc.fleet.get(pid)
    client.portal.call(mon.poll_once)
    snap = next(p for p in client.get("/api/estado").json()["printers"] if p["id"] == pid)
    assert set(snap["calibrate"]) == {"leveling", "pid_nozzle", "pid_bed"}

    r = client.post(f"/api/impressoras/{ff}/calibrar", json={"kind": "leveling"})
    assert r.status_code == 409 and "não faz" in r.json()["detail"]
    r = client.post(f"/api/impressoras/{pid}/calibrar", json={"kind": "pid_nozzle", "temp": 300})
    assert r.status_code == 409 and "limite" in r.json()["detail"]

    marlin.start_print()
    client.portal.call(mon.poll_once)
    r = client.post(f"/api/impressoras/{pid}/calibrar", json={"kind": "leveling"})
    assert r.status_code == 409 and "parada" in r.json()["detail"]
    marlin.finish()
    client.portal.call(mon.poll_once)

    assert client.post(f"/api/impressoras/{pid}/calibrar", json={"kind": "leveling"}).status_code == 200
    r = client.post(f"/api/impressoras/{pid}/calibrar", json={"kind": "pid_bed"})
    assert r.status_code == 409   # uma por vez
    _poll_until(client, mon, lambda: not mon.calibration()["running"])
    cal = mon.calibration()
    assert cal["ok"] and cal["result"]["range"] > 0
    kinds = [e["kind"] for e in client.get("/api/eventos").json()]
    assert "calibration_started" in kinds and "calibrated" in kinds

    # ver a malha salva não pede confirmação nem gera evento
    assert client.post(f"/api/impressoras/{pid}/calibrar", json={"kind": "mesh"}).status_code == 200
    _poll_until(client, mon, lambda: mon.calibration()["kind"] == "mesh" and not mon.calibration()["running"])
    assert [e["kind"] for e in client.get("/api/eventos").json()].count("calibrated") == 1
    r = client.post(f"/api/impressoras/{pid}/calibrar/parar")
    assert r.status_code == 409


def test_mesh_edit_from_panel(client, marlin):
    pid = add(client, profile="creality-ender-3-v3-se", serial_port=marlin.port)
    mon = client.app.state.svc.fleet.get(pid)
    client.portal.call(mon.poll_once)
    body = {"kind": "mesh_edit", "points": [{"i": 0, "j": 0, "z": -0.40}]}
    r = client.post(f"/api/impressoras/{pid}/calibrar", json=body)
    assert r.status_code == 409 and "leia a malha" in r.json()["detail"]
    assert client.post(f"/api/impressoras/{pid}/calibrar", json={"kind": "mesh"}).status_code == 200
    _poll_until(client, mon, lambda: mon.last_mesh is not None)
    far = {"kind": "mesh_edit", "points": [{"i": 0, "j": 0, "z": 0.2}]}   # +0.67 mm do medido
    r = client.post(f"/api/impressoras/{pid}/calibrar", json=far)
    assert r.status_code == 409 and "0.3 mm" in r.json()["detail"]
    assert client.post(f"/api/impressoras/{pid}/calibrar", json=body).status_code == 200
    _poll_until(client, mon, lambda: mon.last_mesh["mesh"][0][0] == -0.40)
    assert marlin.saved_mesh[0][0] == -0.40 and marlin.saved_mesh[1][0] == -0.426
    assert not any(c.startswith("G29") for c in marlin.commands)
    events = client.get("/api/eventos").json()
    assert events[0]["kind"] == "calibrated" and events[0]["data"]["calibration"] == "mesh_edit"


def make_video(path, color):
    import cv2
    import numpy as np
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (320, 240))
    for _ in range(5):
        out.write(np.full((240, 320, 3), color, np.uint8))
    out.release()
    return str(path)


def test_several_cameras(client, printer, tmp_path):
    import time
    pid = add(client, profile="flashforge-ad5x", host="127.0.0.1", port=printer.port)
    v1, v2 = make_video(tmp_path / "a.avi", 40), make_video(tmp_path / "b.avi", 200)
    r = client.post(f"/api/impressoras/{pid}/cameras", json={"enabled": True, "source": v1, "name": " Visão geral "})
    assert r.status_code == 200
    geral = r.json()["id"]
    mesa = client.post(f"/api/impressoras/{pid}/cameras", json={"enabled": True, "source": v2}).json()["id"]
    cams = client.get("/api/config").json()["printers"][0]["cameras"]
    assert [c["name"] for c in cams] == ["Visão geral", ""]

    deadline = time.time() + 10
    while time.time() < deadline:
        snap = client.get("/api/estado").json()["printers"][0]
        if all(c["ok"] for c in snap["cameras"]):
            break
        time.sleep(0.2)
    assert [(c["id"], c["name"], c["main"], c["ok"]) for c in snap["cameras"]] == [
        (geral, "Visão geral", True, True), (mesa, "Câmera 2", False, True)]
    assert snap["camera"]["id"] == geral

    import cv2
    import numpy as np
    r = client.get(f"/api/impressoras/{pid}/foto.jpg?camera={mesa}&largura=160")
    img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    assert r.status_code == 200 and img.shape[1] == 160 and img.mean() > 150   # é a câmera clara
    assert client.get(f"/api/impressoras/{pid}/foto.jpg").status_code == 200   # sem id: a principal
    assert client.get(f"/api/impressoras/{pid}/foto.jpg?camera=xyz").status_code == 404
    assert client.get(f"/api/impressoras/{pid}/ao-vivo?camera=xyz").status_code == 404

    # a mesma webcam não pode ser duas câmeras da mesma impressora
    r = client.put(f"/api/impressoras/{pid}/cameras/{mesa}", json={"enabled": True, "source": "/dev/video7"})
    assert r.status_code == 200
    r = client.post(f"/api/impressoras/{pid}/cameras", json={"enabled": True, "source": "/dev/video7"})
    assert r.status_code == 400 and "desta impressora" in r.json()["detail"]
    # mas a própria câmera pode ser salva de novo com a mesma webcam
    r = client.put(f"/api/impressoras/{pid}/cameras/{mesa}", json={"enabled": True, "source": "/dev/video7", "name": "Mesa"})
    assert r.status_code == 200

    tl = {"enabled": True, "interval_seconds": 30, "fps": 30, "telegram": True}
    assert client.put(f"/api/impressoras/{pid}/timelapse", json={**tl, "camera": "xyz"}).status_code == 400
    assert client.put(f"/api/impressoras/{pid}/timelapse", json={**tl, "camera": mesa}).status_code == 200

    cfg = client.post(f"/api/impressoras/{pid}/cameras/{mesa}/principal").json()
    assert [c["id"] for c in cfg["printers"][0]["cameras"]] == [mesa, geral]
    cfg = client.delete(f"/api/impressoras/{pid}/cameras/{mesa}").json()
    p = cfg["printers"][0]
    assert [c["id"] for c in p["cameras"]] == [geral] and p["timelapse"]["camera"] == ""
    assert client.delete(f"/api/impressoras/{pid}/cameras/{mesa}").status_code == 404
    assert client.get("/api/estado").json()["printers"][0]["camera"]["id"] == geral

    for _ in range(3):
        assert client.post(f"/api/impressoras/{pid}/cameras", json={"enabled": False}).status_code == 200
    r = client.post(f"/api/impressoras/{pid}/cameras", json={"enabled": False})
    assert r.status_code == 400 and "no máximo" in r.json()["detail"]


def test_wizard_camera_endpoint_edits_main_camera(client, printer):
    pid = add(client, profile="flashforge-ad5x", host="127.0.0.1", port=printer.port)
    client.put(f"/api/impressoras/{pid}/camera", json={"enabled": False, "source": ""})
    assert client.get("/api/config").json()["printers"][0]["cameras"] == []   # nada para criar
    client.put(f"/api/impressoras/{pid}/camera", json={"enabled": False, "source": "rtsp://cam/1"})
    client.put(f"/api/impressoras/{pid}/camera", json={"enabled": False, "source": "rtsp://cam/2", "rotate": 90})
    [cam] = client.get("/api/config").json()["printers"][0]["cameras"]
    assert (cam["source"], cam["rotate"]) == ("rtsp://cam/2", 90)


def test_lan_mode_requires_and_checks_the_code(client, printer):
    base = {"profile": "flashforge-ad5x", "host": "127.0.0.1", "port": printer.port, "http_port": printer.http_port}
    pid = add(client, **base)
    r = client.put(f"/api/impressoras/{pid}", json={**base, "lan_mode": True})
    assert r.status_code == 400 and "código de acesso" in r.json()["detail"]
    r = client.put(f"/api/impressoras/{pid}", json={**base, "lan_mode": True, "check_code": "00000"})
    assert r.status_code == 400 and "recusou o código" in r.json()["detail"]
    printer.lan_mode = False
    r = client.put(f"/api/impressoras/{pid}", json={**base, "lan_mode": True, "check_code": "12345"})
    assert r.status_code == 400 and "desligado na impressora" in r.json()["detail"]
    printer.lan_mode = True

    r = client.put(f"/api/impressoras/{pid}", json={**base, "lan_mode": True, "check_code": "12345"})
    assert r.status_code == 200, r.text
    saved = r.json()["printers"][0]
    assert saved["lan_mode"] and saved["check_code_set"] and "check_code" not in saved
    assert saved["serial_number"] == "SNFAKE0001"
    assert "12345" not in r.text and "12345" not in client.get("/api/config").text
    on_disk = json.loads((client.data_dir / "config.json").read_text())["printers"][0]
    assert on_disk["check_code"] == "12345"

    # campo vazio mantém o código (sem conferir de novo); o estado vem pela API
    calls = len(printer.http_calls)
    r = client.put(f"/api/impressoras/{pid}", json={**base, "name": "Sala", "lan_mode": True, "check_code": ""})
    assert r.status_code == 200 and r.json()["printers"][0]["check_code_set"]
    assert len(printer.http_calls) == calls
    printer.start_print("Vaso.3mf")
    printer.remaining = 1800
    mon = client.app.state.svc.fleet.get(pid)
    client.portal.call(mon.poll_once)
    snap = client.get("/api/estado").json()["printers"][0]
    assert snap["eta"]["source"] == "printer" and snap["eta"]["remaining"] == 1800
    assert {"speed", "fan", "z"} <= set(snap["adjust"])
    r = client.post(f"/api/impressoras/{pid}/ajustar", json={"kind": "fan", "value": 50})
    assert r.status_code == 200 and printer.fan == 50

    # desligar apaga o código e volta ao protocolo antigo
    r = client.put(f"/api/impressoras/{pid}", json={**base, "lan_mode": False})
    assert not r.json()["printers"][0]["check_code_set"]
    assert json.loads((client.data_dir / "config.json").read_text())["printers"][0]["check_code"] == ""


@pytest.fixture
def creator5(monkeypatch):
    from app.printer import flashforge_http
    fake = FakePrinter(creator5=True)
    fake.start_in_thread()
    monkeypatch.setattr(flashforge_http, "DISCOVERY_PORT", fake.discovery_port)
    yield fake
    fake.stop_thread()


def test_creator5_only_through_the_api(client, creator5):
    base = {"profile": "flashforge-creator-5", "host": "127.0.0.1", "port": 8899,
            "http_port": creator5.http_port}
    # o modo Somente LAN é obrigatório, mesmo com lan_mode desligado no pedido
    r = client.post("/api/impressoras/testar", json=base)
    assert r.status_code == 400 and "código de acesso" in r.json()["detail"]
    r = client.post("/api/impressoras/testar", json={**base, "check_code": "12345"})
    assert r.status_code == 200, r.text
    assert r.json()["info"]["name"] == "Creator 5" and r.json()["info"]["firmware"] == "2.0.0"
    r = client.post("/api/impressoras", json={**base, "check_code": "00000"})
    assert r.status_code == 400 and "recusou o código" in r.json()["detail"]

    pid = add(client, **base, check_code="12345")
    saved = client.get("/api/config").json()["printers"][0]
    assert saved["lan_mode"] and saved["serial_number"] == "SNFAKEC500001"   # veio da descoberta UDP
    assert "12345" not in client.get("/api/config").text

    creator5.active_head = 3
    creator5.start_print("Benchy.3mf")
    mon = client.app.state.svc.fleet.get(pid)
    client.portal.call(mon.poll_once)
    snap = client.get("/api/estado").json()["printers"][0]
    assert snap["online"] and snap["connection"] == f"127.0.0.1:{creator5.http_port}"
    assert snap["status"]["nozzle"] == 220 and snap["status"]["state"] == "printing"
    assert set(snap["adjust"]) == {"speed", "fan", "z"}   # temperatura ainda não pela API
    r = client.post(f"/api/impressoras/{pid}/ajustar", json={"kind": "nozzle", "value": 210})
    assert r.status_code == 409 and "não aceita" in r.json()["detail"]


def test_lan_mode_ignored_for_models_without_api(client, marlin):
    pid = add(client, profile="creality-ender-3-v3-se", serial_port=marlin.port, lan_mode=True, check_code="1")
    p = client.get("/api/config").json()["printers"][0]
    assert p["id"] == pid and not p["lan_mode"] and not p["check_code_set"]
    assert any(x["lan_api"] for x in client.get("/api/perfis").json() if x["id"] == "flashforge-ad5x")


# ---- Klipper (spec 11) ------------------------------------------------------------------------
@pytest.fixture
def klipper():
    from tests.fake_moonraker import FakeMoonraker
    fake = FakeMoonraker(api_key="chave-secreta")
    fake.start_in_thread()
    yield fake
    fake.stop_thread()


def test_klipper_printer_with_api_key(client, klipper):
    r = client.post("/api/impressoras", json={"profile": "klipper", "host": "", "port": 7125})
    assert r.status_code == 400 and "endereço do Klipper" in r.json()["detail"]
    body = {"profile": "klipper", "host": f"http://127.0.0.1:{klipper.port}/", "port": 7125}
    r = client.post("/api/impressoras/testar", json=body)
    assert r.status_code == 400 and "chave de API" in r.json()["detail"]
    r = client.post("/api/impressoras/testar", json={**body, "api_key": "chave-secreta"})
    assert r.status_code == 200, r.text
    assert r.json()["info"]["name"] == "voron-falsa" and r.json()["status"]["state"] == "ready"

    pid = add(client, **body, api_key="chave-secreta")
    saved = client.get("/api/config").json()["printers"][0]
    assert (saved["driver"], saved["host"], saved["port"]) == ("moonraker", "127.0.0.1", klipper.port)
    assert saved["api_key_set"] and "api_key" not in saved
    assert "chave-secreta" not in client.get("/api/config").text
    on_disk = json.loads((client.data_dir / "config.json").read_text())["printers"][0]
    assert on_disk["api_key"] == "chave-secreta"

    # campo vazio mantém a chave; o estado e os ajustes vêm do Moonraker
    r = client.put(f"/api/impressoras/{pid}", json={**body, "name": "Voron", "api_key": ""})
    assert r.status_code == 200 and r.json()["printers"][0]["api_key_set"]
    klipper.start_print("Benchy.gcode", layers=120, estimated_time=2400)
    klipper.advance(50, seconds=1200)
    mon = client.app.state.svc.fleet.get(pid)
    client.portal.call(mon.poll_once)
    snap = client.get("/api/estado").json()["printers"][0]
    assert snap["status"]["state"] == "printing" and snap["status"]["layer"] == 60
    assert snap["eta"]["source"] == "printer" and snap["eta"]["remaining"] == 1200
    assert set(snap["adjust"]) == {"nozzle", "bed", "speed", "flow", "fan", "z"}
    r = client.post(f"/api/impressoras/{pid}/ajustar", json={"kind": "flow", "value": 110})
    assert r.status_code == 200 and klipper.extrude_factor == 1.1

    # trocar para outro modelo apaga a chave
    r = client.put(f"/api/impressoras/{pid}", json={"profile": "flashforge-ad5x", "host": "127.0.0.1"})
    assert not r.json()["printers"][0]["api_key_set"]


# ---- Bambu Lab (spec 12) ----------------------------------------------------------------------
@pytest.fixture
def bambu():
    from tests.fake_bambu import FakeBambu
    fake = FakeBambu()
    fake.start_in_thread()
    yield fake
    fake.stop_thread()


def test_bambu_printer_with_access_code(client, bambu):
    body = {"profile": "bambu-a1-mini", "host": "127.0.0.1", "mqtt_port": bambu.port,
            "camera_port": bambu.camera_port}
    r = client.post("/api/impressoras", json=body)
    assert r.status_code == 400 and "número de série" in r.json()["detail"]
    r = client.post("/api/impressoras", json={**body, "serial_number": bambu.serial})
    assert r.status_code == 400 and "código de acesso" in r.json()["detail"]
    r = client.post("/api/impressoras/testar", json={**body, "serial_number": bambu.serial, "access_code": "0000"})
    assert r.status_code == 400 and "recusou o código" in r.json()["detail"]
    full = {**body, "serial_number": bambu.serial.lower(), "access_code": bambu.code}
    r = client.post("/api/impressoras/testar", json=full)
    assert r.status_code == 200, r.text
    assert r.json()["info"]["name"] == "Bambu Lab A1 mini" and r.json()["status"]["state"] == "ready"

    pid = add(client, **full)
    saved = client.get("/api/config").json()["printers"][0]
    assert (saved["driver"], saved["serial_number"]) == ("bambu", bambu.serial)
    assert saved["access_code_set"] and "access_code" not in saved
    assert bambu.code not in client.get("/api/config").text
    on_disk = json.loads((client.data_dir / "config.json").read_text())["printers"][0]
    assert on_disk["access_code"] == bambu.code

    # campo vazio mantém o código; câmera da impressora sem expor o código
    r = client.put(f"/api/impressoras/{pid}", json={**full, "name": "A1 mini", "access_code": ""})
    assert r.status_code == 200 and r.json()["printers"][0]["access_code_set"]
    r = client.post(f"/api/impressoras/{pid}/cameras", json={"enabled": True, "source": "bambu"})
    assert r.status_code == 200, r.text
    assert bambu.code not in client.get("/api/config").text and bambu.code not in client.get("/api/estado").text

    bambu.call(bambu.start_print, "Benchy", 120, 30)
    mon = client.app.state.svc.fleet.get(pid)
    for _ in range(20):
        client.portal.call(mon.poll_once)
        if mon.status and mon.status.state == "printing":
            break
    snap = client.get("/api/estado").json()["printers"][0]
    assert snap["status"]["state"] == "printing" and snap["eta"]["source"] == "printer"
    assert snap["adjust"]["speed"]["levels"] == [50, 100, 124, 166]
    r = client.post(f"/api/impressoras/{pid}/ajustar", json={"kind": "speed", "value": 124})
    assert r.status_code == 200 and bambu.state["spd_lvl"] == 3
    bambu.dev_mode = False
    r = client.post(f"/api/impressoras/{pid}/pausar")
    assert r.status_code == 502 and "Modo Desenvolvedor" in r.json()["detail"]

    # trocar para outro modelo apaga o código
    r = client.put(f"/api/impressoras/{pid}", json={"profile": "flashforge-ad5x", "host": "127.0.0.1"})
    assert not r.json()["printers"][0]["access_code_set"]

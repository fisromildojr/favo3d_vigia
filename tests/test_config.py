import json

from app.config import ConfigStore, PrinterConfig


V1 = {
    "setup_done": True,
    "language": "pt-BR",
    "printer": {"host": "192.168.1.31", "port": 8899, "poll_seconds": 5.0},
    "camera": {"enabled": True, "source": "/dev/video0", "width": 1280, "height": 720, "fps": 15,
               "rotate": 180, "flip_h": False, "flip_v": False},
    "telegram": {"enabled": True, "token": "123:ABC", "bot_username": "b", "chat_ids": [7],
                 "pairing_code": "111111"},
}


def test_v1_config_is_migrated_with_backup(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps(V1))
    store = ConfigStore(tmp_path)
    cfg = store.config
    assert cfg.version == 3 and cfg.setup_done
    [p] = cfg.printers
    assert (p.profile, p.driver, p.host, p.port) == ("flashforge-ad5x", "flashforge", "192.168.1.31", 8899)
    assert p.camera.source == "/dev/video0" and p.camera.rotate == 180
    assert cfg.telegram.chat_ids == [7] and cfg.telegram.token == "123:ABC"
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved["version"] == 3 and "printer" not in saved
    assert json.loads((tmp_path / "config.v1.json").read_text()) == V1
    assert ConfigStore(tmp_path).config.printers[0].id == p.id  # recarregar não migra de novo


def test_v1_without_printer_gives_empty_list(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"setup_done": False, "printer": {"host": ""}}))
    assert ConfigStore(tmp_path).config.printers == []


def test_env_prefills_first_printer(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTER_PROFILE", "creality-ender-3-v3-se")
    monkeypatch.setenv("PRINTER_SERIAL", "/dev/ttyUSB0")
    [p] = ConfigStore(tmp_path).config.printers
    assert p.driver == "marlin" and p.serial_port == "/dev/ttyUSB0" and p.baudrate == 115200


def test_printer_crud(tmp_path):
    store = ConfigStore(tmp_path)
    a = store.add_printer(PrinterConfig(name="AD5X", host="10.0.0.2"))
    b = store.add_printer(PrinterConfig(name="Ender", profile="creality-ender-3-v3-se", serial_port="/dev/ttyUSB0"))
    store.update_printer(b.id, timelapse={"enabled": True})
    assert store.config.printer(b.id).timelapse.enabled
    assert store.config.printer(b.id).timelapse.fps == 30  # mesclou, não substituiu
    store.remove_printer(a.id)
    assert [p.name for p in ConfigStore(tmp_path).config.printers] == ["Ender"]


V2 = {
    "version": 2, "setup_done": True, "language": "pt-BR",
    "printers": [
        {"id": "aaaa1111", "profile": "flashforge-ad5x", "host": "192.168.1.31",
         "camera": {"enabled": True, "source": "/dev/video0", "rotate": 90}},
        {"id": "bbbb2222", "profile": "creality-ender-3-v3-se", "serial_port": "/dev/ttyUSB0",
         "camera": {"enabled": False, "source": ""}},
    ],
}


def test_v2_camera_becomes_list(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps(V2))
    cfg = ConfigStore(tmp_path).config
    a, b = cfg.printers
    assert cfg.version == 3
    [cam] = a.cameras
    assert (cam.source, cam.rotate, cam.enabled, cam.name) == ("/dev/video0", 90, True, "") and cam.id
    assert a.camera is cam
    assert b.cameras == [] and b.camera is None   # câmera nunca configurada: lista vazia
    assert json.loads((tmp_path / "config.v2.json").read_text()) == V2
    saved = json.loads((tmp_path / "config.json").read_text())
    assert "camera" not in saved["printers"][0] and saved["printers"][0]["cameras"][0]["id"] == cam.id


def test_cameras_crud(tmp_path):
    store = ConfigStore(tmp_path)
    p = store.add_printer(PrinterConfig(name="AD5X", host="10.0.0.2"))
    geral = store.save_camera(p.id, {"name": "Visão geral", "enabled": True, "source": "/dev/video0"})
    mesa = store.save_camera(p.id, {"name": "Mesa", "enabled": True, "source": "rtsp://cam/1", "fps": 10})
    assert [c.name for c in store.config.printer(p.id).cameras] == ["Visão geral", "Mesa"]
    store.save_camera(p.id, {"rotate": 180}, mesa.id)
    m = store.config.printer(p.id).camera_by_id(mesa.id)
    assert (m.rotate, m.fps, m.source) == (180, 10, "rtsp://cam/1")   # mesclou
    store.update_printer(p.id, timelapse={"camera": mesa.id})
    store.make_main_camera(p.id, mesa.id)
    assert store.config.printer(p.id).camera.id == mesa.id
    store.remove_camera(p.id, mesa.id)
    cfg = ConfigStore(tmp_path).config.printer(p.id)
    assert [c.id for c in cfg.cameras] == [geral.id] and cfg.timelapse.camera == ""   # timelapse volta à principal
    for _ in range(3):
        store.save_camera(p.id, {"enabled": False})
    try:
        store.save_camera(p.id, {"enabled": False})
        raise AssertionError("passou do limite")
    except ValueError:
        pass

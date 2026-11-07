import time

import cv2
import numpy as np
import pytest

from app.config import CameraConfig
from app import devices
from app.services.camera import Camera, _resolve


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "teste.avi"
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (320, 240))
    for i in range(10):
        frame = np.full((240, 320, 3), i * 20, np.uint8)
        cv2.putText(frame, str(i), (130, 140), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 165, 255), 3)
        out.write(frame)
    out.release()
    return path


def wait_for(cond, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_video_file_source_loops_and_encodes(video):
    cam = Camera()
    try:
        cam.apply(CameraConfig(enabled=True, source=str(video), fps=30))
        assert wait_for(lambda: cam.ok)
        assert cam.resolution == (320, 240)
        jpg = cam.jpeg()
        assert jpg[:2] == b"\xff\xd8"
        first_id, _ = cam.frame()
        assert wait_for(lambda: cam.frame()[0] > first_id + 15)  # passou do fim do vídeo: recomeçou
        assert cam.status()["ok"] is True
    finally:
        cam.stop()
    assert not cam.ok


def test_rotation(video):
    cam = Camera()
    try:
        cam.apply(CameraConfig(enabled=True, source=str(video), rotate=90))
        assert wait_for(lambda: cam.ok)
        assert cam.resolution == (240, 320)
    finally:
        cam.stop()


def test_missing_source_reports_error():
    cam = Camera()
    try:
        cam.apply(CameraConfig(enabled=True, source="/dev/video99"))
        assert wait_for(lambda: bool(cam.error))
        assert not cam.ok and cam.jpeg() is None
    finally:
        cam.stop()


def test_disabled_camera_does_nothing():
    cam = Camera()
    cam.apply(CameraConfig(id="c1", enabled=False, source="/dev/video0"))
    assert cam.status() == {"id": "c1", "name": "", "enabled": False, "source": "/dev/video0", "ok": False, "error": "", "resolution": None}


def test_device_paths_are_translated(monkeypatch):
    monkeypatch.setattr(devices, "DEV_DIR", "/hostdev")
    assert _resolve("/dev/video2") == ("/hostdev/video2", cv2.CAP_V4L2, False)
    assert _resolve("0") == ("/hostdev/video0", cv2.CAP_V4L2, False)
    assert _resolve("rtsp://cam/1")[1] is None


def test_stream_jpeg_is_downscaled_and_photo_is_not(video, monkeypatch):
    import cv2
    import numpy as np
    from app.services import camera as camera_mod
    monkeypatch.setattr(camera_mod, "STREAM_MAX_WIDTH", 160)
    cam = Camera()
    try:
        cam.apply(CameraConfig(enabled=True, source=str(video)))
        assert wait_for(lambda: cam.ok)
        decode = lambda b: cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR).shape[:2]
        assert decode(cam.stream_jpeg()) == (120, 160)
        assert decode(cam.jpeg(90)) == (240, 320)  # foto: resolução cheia, cache separado
    finally:
        cam.stop()

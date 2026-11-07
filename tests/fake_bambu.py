"""Bambu Lab A1 falsa: corretor MQTT 3.1.1 mínimo sobre TLS e a câmera da porta 6000.

Responde como uma A1 em modo LAN: estado parcial em ``device/<série>/report``, ``pushall``,
``get_version``, pausa/retomada/parada, ``print_speed`` e ``gcode_line`` (M104, M140, M106 P1). Com
``dev_mode = False`` recusa os comandos, como o firmware sem Modo Desenvolvedor.

    uv run python -m tests.fake_bambu --port 8883 --camera-port 6000 --print "Benchy" --seconds 300
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import re
import ssl
import struct
import threading
from pathlib import Path

import cv2
import numpy as np

CERTS = Path(__file__).with_name("certs")
SERIAL = "03919C450100001"
CODE = "12345678"


def server_ssl() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERTS / "fake_bambu.crt", CERTS / "fake_bambu.key")
    return ctx


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _str(s: str) -> bytes:
    b = s.encode()
    return struct.pack(">H", len(b)) + b


def publish_packet(topic: str, payload: bytes) -> bytes:
    body = _str(topic) + payload
    return bytes([0x30]) + _varint(len(body)) + body


class FakeBambu:
    def __init__(self, serial: str = SERIAL, code: str = CODE, product: str = "Bambu Lab A1 mini"):
        self.serial, self.code, self.product = serial, code, product
        self.dev_mode = True
        self.answer_commands = True
        self.port = 0
        self.camera_port = 0
        self.state: dict = {
            "gcode_state": "IDLE", "mc_percent": 0, "mc_remaining_time": 0, "layer_num": 0,
            "total_layer_num": 0, "subtask_name": "", "gcode_file": "", "nozzle_temper": 26.0,
            "nozzle_target_temper": 0.0, "bed_temper": 25.0, "bed_target_temper": 0.0, "spd_lvl": 2,
            "spd_mag": 100, "cooling_fan_speed": "0", "print_error": 0,
        }
        self.requests: list[dict] = []
        self.logins: list[tuple[str, str]] = []
        self.camera_logins: list[tuple[str, str]] = []
        self._writers: list[asyncio.StreamWriter] = []
        self._servers: list[asyncio.AbstractServer] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- simulação ---------------------------------------------------------------------------
    def set(self, **fields) -> None:
        """Muda o estado e manda só o que mudou, como a A1."""
        self.state.update(fields)
        self._push(fields)

    def start_print(self, name: str = "Benchy", layers: int = 100, minutes: int = 60) -> None:
        self.set(gcode_state="RUNNING", subtask_name=name, gcode_file=f"/data/Metadata/{name}.gcode",
                 mc_percent=0, mc_remaining_time=minutes, layer_num=1, total_layer_num=layers,
                 nozzle_temper=220.0, nozzle_target_temper=220.0, bed_temper=65.0, bed_target_temper=65.0)

    def advance(self, pct: int) -> None:
        p = min(100, self.state["mc_percent"] + pct)
        total = self.state["total_layer_num"] or 1
        self.set(mc_percent=p, layer_num=max(1, round(total * p / 100)),
                 mc_remaining_time=round(self.state["mc_remaining_time"] * (100 - p) / max(1, 100 - p + pct)))

    def finish(self) -> None:
        self.set(gcode_state="FINISH", mc_percent=100, mc_remaining_time=0, nozzle_target_temper=0.0,
                 bed_target_temper=0.0)

    def _push(self, fields: dict, full: bool = False) -> None:
        msg = {"print": {"command": "push_status", "msg": 0 if full else 1, "sequence_id": "0", **fields}}
        self._send_all(msg)

    def _send_all(self, msg: dict) -> None:
        packet = publish_packet(f"device/{self.serial}/report", json.dumps(msg).encode())
        for w in list(self._writers):
            with contextlib.suppress(Exception):
                w.write(packet)

    # ---- pedidos -----------------------------------------------------------------------------
    def _request(self, body: dict) -> None:
        self.requests.append(body)
        if "pushing" in body:
            self._push(dict(self.state), full=True)
            return
        if "info" in body:
            info = body["info"]
            self._send_all({"info": {"command": "get_version", "sequence_id": info.get("sequence_id"),
                                     "module": [{"name": "ota", "product_name": self.product,
                                                 "sw_ver": "01.04.00.00", "sn": self.serial},
                                                {"name": "mc", "sw_ver": "00.00.30.66"}]}})
            return
        cmd = body.get("print") or {}
        seq, name = cmd.get("sequence_id"), cmd.get("command")
        if not self.dev_mode:
            self._send_all({"print": {"command": name, "sequence_id": seq, "result": "fail",
                                      "reason": "verify failed", "err_code": 84033543}})
            return
        st = self.state["gcode_state"]
        if name == "pause" and st == "RUNNING":
            self.set(gcode_state="PAUSE")
        elif name == "resume" and st == "PAUSE":
            self.set(gcode_state="RUNNING")
        elif name == "stop" and st in ("RUNNING", "PAUSE", "PREPARE"):
            self.set(gcode_state="FAILED", print_error=50348044, nozzle_target_temper=0.0, bed_target_temper=0.0)
        elif name == "print_speed":
            level = int(cmd.get("param", 2))
            self.set(spd_lvl=level, spd_mag={1: 50, 2: 100, 3: 124, 4: 166}[level])
        elif name == "gcode_line":
            for line in str(cmd.get("param", "")).splitlines():
                s = re.search(r"S(\d+)", line)
                value = int(s.group(1)) if s else 0
                if line.startswith("M104"):
                    self.set(nozzle_target_temper=float(value))
                elif line.startswith("M140"):
                    self.set(bed_target_temper=float(value))
                elif line.startswith("M106") and "P1" in line:
                    self.set(cooling_fan_speed=str(round(value / 255 * 15)))
        if self.answer_commands:
            self._send_all({"print": {"command": name, "sequence_id": seq, "result": "success", "reason": ""}})

    # ---- MQTT --------------------------------------------------------------------------------
    async def _read_packet(self, reader: asyncio.StreamReader) -> tuple[int, bytes]:
        head = (await reader.readexactly(1))[0]
        mult, length = 1, 0
        while True:
            b = (await reader.readexactly(1))[0]
            length += (b & 0x7F) * mult
            mult *= 128
            if not b & 0x80:
                break
        return head, await reader.readexactly(length) if length else b""

    async def _mqtt(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head, body = await self._read_packet(reader)
            if head >> 4 != 1:  # CONNECT
                return
            i = 2 + struct.unpack(">H", body[:2])[0]       # nome do protocolo
            flags = body[i + 1]
            i += 4                                        # nível, flags, keepalive
            def field(j):
                n = struct.unpack(">H", body[j:j + 2])[0]
                return body[j + 2:j + 2 + n], j + 2 + n
            _, i = field(i)                               # client id
            if flags & 0x04:                              # will
                _, i = field(i)
                _, i = field(i)
            user, i = field(i) if flags & 0x80 else (b"", i)
            pwd, i = field(i) if flags & 0x40 else (b"", i)
            self.logins.append((user.decode(), pwd.decode()))
            if user.decode() != "bblp" or pwd.decode() != self.code:
                writer.write(bytes([0x20, 2, 0, 5]))      # CONNACK: não autorizado
                await writer.drain()
                return
            writer.write(bytes([0x20, 2, 0, 0]))
            self._writers.append(writer)
            while True:
                head, body = await self._read_packet(reader)
                kind = head >> 4
                if kind == 8:                             # SUBSCRIBE
                    pid = body[:2]
                    j, codes = 2, b""
                    while j < len(body):
                        n = struct.unpack(">H", body[j:j + 2])[0]
                        topic = body[j + 2:j + 2 + n].decode()
                        j += 3 + n
                        codes += b"\x00" if topic == f"device/{self.serial}/report" else b"\x80"
                    writer.write(bytes([0x90]) + _varint(2 + len(codes)) + pid + codes)
                elif kind == 3:                           # PUBLISH (QoS 0)
                    n = struct.unpack(">H", body[:2])[0]
                    topic, payload = body[2:2 + n].decode(), body[2 + n:]
                    if topic == f"device/{self.serial}/request":
                        self._request(json.loads(payload))
                elif kind == 12:                          # PINGREQ
                    writer.write(bytes([0xD0, 0]))
                elif kind == 14:                          # DISCONNECT
                    return
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError, ValueError):
            pass
        finally:
            if writer in self._writers:
                self._writers.remove(writer)
            with contextlib.suppress(Exception):
                writer.close()

    # ---- câmera (porta 6000) -------------------------------------------------------------------
    def frame(self) -> bytes:
        img = np.full((360, 640, 3), (40, 110, 200), np.uint8)
        cv2.putText(img, f"A1 falsa {self.state['mc_percent']}%", (30, 190), cv2.FONT_HERSHEY_SIMPLEX, 1.5,
                    (255, 255, 255), 3)
        return cv2.imencode(".jpg", img)[1].tobytes()

    async def _camera(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            auth = await reader.readexactly(80)
            user = auth[16:48].rstrip(b"\0").decode()
            code = auth[48:80].rstrip(b"\0").decode()
            self.camera_logins.append((user, code))
            if struct.unpack("<IIII", auth[:16]) != (0x40, 0x3000, 0, 0) or user != "bblp" or code != self.code:
                return
            while True:
                jpg = self.frame()
                writer.write(struct.pack("<IIII", len(jpg), 0, 1, 0) + jpg)
                await writer.drain()
                await asyncio.sleep(0.2)
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    # ---- ciclo de vida -------------------------------------------------------------------------
    async def start(self, host: str = "127.0.0.1", port: int = 0, camera_port: int = 0) -> int:
        mqtt = await asyncio.start_server(self._mqtt, host, port, ssl=server_ssl())
        cam = await asyncio.start_server(self._camera, host, camera_port, ssl=server_ssl())
        self._servers = [mqtt, cam]
        self.port = mqtt.sockets[0].getsockname()[1]
        self.camera_port = cam.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        for w in list(self._writers):
            with contextlib.suppress(Exception):
                w.close()
        for s in self._servers:
            s.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(s.wait_closed(), 2)

    def call(self, fn, *args, **kw):
        """Chama um método da simulação no laço do servidor (testes com ``start_in_thread``)."""
        if self._loop is None:
            return fn(*args, **kw)
        done = threading.Event()
        out = {}

        def run():
            out["v"] = fn(*args, **kw)
            done.set()
        self._loop.call_soon_threadsafe(run)
        done.wait(5)
        return out.get("v")

    def start_in_thread(self) -> int:
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            self._loop.run_until_complete(self.start())
            ready.set()
            self._loop.run_forever()

        threading.Thread(target=run, daemon=True).start()
        ready.wait(5)
        return self.port

    def stop_thread(self) -> None:
        if self._loop:
            asyncio.run_coroutine_threadsafe(self.stop(), self._loop).result(5)
            self._loop.call_soon_threadsafe(self._loop.stop)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8883)
    ap.add_argument("--camera-port", type=int, default=6000)
    ap.add_argument("--print", dest="file", help="simula uma impressão com esse nome")
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--sem-modo-dev", action="store_true", help="recusa comandos (sem Modo Desenvolvedor)")
    args = ap.parse_args()

    async def run():
        fake = FakeBambu()
        fake.dev_mode = not args.sem_modo_dev
        await fake.start(args.host, args.port, args.camera_port)
        print(f"A1 falsa: MQTT {args.host}:{fake.port}, câmera {fake.camera_port}, "
              f"série {fake.serial}, código {fake.code}")
        if args.file:
            fake.start_print(args.file, minutes=max(1, round(args.seconds / 60)))
            while True:
                await asyncio.sleep(args.seconds / 100)
                if fake.state["gcode_state"] == "RUNNING":
                    fake.advance(1)
                    if fake.state["mc_percent"] >= 100:
                        fake.finish()
    asyncio.run(run())


if __name__ == "__main__":
    main()

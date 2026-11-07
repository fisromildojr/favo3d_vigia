"""Moonraker falso (Klipper), para testes e para usar o Vigia sem impressora.

Responde as rotas que o driver ``moonraker`` usa: ``/printer/info``, ``/server/info``,
``/printer/objects/query``, ``/server/files/metadata``, ``/printer/print/{pause,resume,cancel}`` e
``/printer/gcode/script`` (entende M104, M140, M220, M221, M106 e SET_GCODE_OFFSET Z_ADJUST).

    uv run python -m tests.fake_moonraker --port 7125 --print "Benchy.gcode" --seconds 300
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import threading
from urllib.parse import parse_qs, unquote, urlsplit


class FakeMoonraker:
    def __init__(self, api_key: str = ""):
        self.api_key = api_key
        self.port = 0
        self.klippy = "ready"          # ready, startup, shutdown, error, disconnected
        self.state = "standby"         # print_stats.state
        self.filename = ""
        self.progress = 0.0            # 0–1 (virtual_sdcard)
        self.m73 = 0.0                 # display_status.progress (0 = fatiador sem M73)
        self.duration = 0.0            # print_stats.print_duration
        self.layer_info = True         # o fatiador manda SET_PRINT_STATS_INFO
        self.layer = 0
        self.layers = 0
        self.z = 0.0                   # gcode_position z
        self.metadata: dict[str, dict] = {}
        self.nozzle, self.nozzle_target = 25.0, 0.0
        self.bed, self.bed_target = 24.0, 0.0
        self.speed_factor, self.extrude_factor, self.fan = 1.0, 1.0, 0.0
        self.z_origin = 0.0            # gcode_move.homing_origin[2]
        self.has_fan = True
        self.calls: list[tuple[str, str]] = []
        self.gcodes: list[str] = []
        self._server: asyncio.AbstractServer | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- simulação ---------------------------------------------------------------------------
    def start_print(self, filename: str = "Teste.gcode", layers: int = 100, layer_info: bool = True,
                    estimated_time: float | None = 3600, layer_height: float = 0.2) -> None:
        self.state, self.filename, self.progress, self.m73, self.duration = "printing", filename, 0.0, 0.0, 0.0
        self.layer_info, self.layers, self.layer, self.z = layer_info, layers, 1, 0.2
        self.nozzle = self.nozzle_target = 215.0
        self.bed = self.bed_target = 60.0
        meta = {"filename": filename, "layer_height": layer_height, "first_layer_height": 0.2,
                "object_height": round(0.2 + (layers - 1) * layer_height, 3)}
        if estimated_time:
            meta["estimated_time"] = estimated_time
        self.metadata[filename] = meta

    def advance(self, pct: float, seconds: float = 60) -> None:
        self.progress = min(1.0, self.progress + pct / 100)
        self.duration += seconds
        self.layer = max(1, min(self.layers, round(self.layers * self.progress)))
        lh = self.metadata.get(self.filename, {}).get("layer_height", 0.2)
        self.z = round(0.2 + (self.layer - 1) * lh, 3)

    def finish(self) -> None:
        self.state, self.progress = "complete", 1.0
        self.nozzle_target = self.bed_target = 0.0

    def objects(self) -> dict:
        info = {"total_layer": self.layers, "current_layer": self.layer} if self.layer_info and self.layers else \
            {"total_layer": None, "current_layer": None}
        out = {
            "webhooks": {"state": self.klippy, "state_message": f"Klipper {self.klippy}"},
            "print_stats": {"filename": self.filename, "state": self.state, "print_duration": self.duration,
                            "total_duration": self.duration, "message": "", "info": info},
            "virtual_sdcard": {"progress": self.progress, "is_active": self.state == "printing"},
            "display_status": {"progress": self.m73, "message": None},
            "extruder": {"temperature": self.nozzle, "target": self.nozzle_target},
            "heater_bed": {"temperature": self.bed, "target": self.bed_target},
            "gcode_move": {"speed_factor": self.speed_factor, "extrude_factor": self.extrude_factor,
                           "homing_origin": [0.0, 0.0, self.z_origin, 0.0],
                           "gcode_position": [100.0, 100.0, self.z, 0.0]},
        }
        if self.has_fan:
            out["fan"] = {"speed": self.fan}
        return out

    def _gcode(self, script: str) -> None:
        self.gcodes.append(script)
        for line in script.splitlines():
            words = line.split()
            if not words:
                continue
            arg = {w[0].upper(): w[1:] for w in words[1:] if w[:1].isalpha() and "=" not in w}
            cmd = words[0].upper()
            if cmd == "M104":
                self.nozzle_target = float(arg.get("S", 0))
            elif cmd == "M140":
                self.bed_target = float(arg.get("S", 0))
            elif cmd == "M220":
                self.speed_factor = float(arg.get("S", 100)) / 100
            elif cmd == "M221":
                self.extrude_factor = float(arg.get("S", 100)) / 100
            elif cmd == "M106":
                self.fan = float(arg.get("S", 255)) / 255
            elif cmd == "SET_GCODE_OFFSET":
                m = re.search(r"Z_ADJUST=([-+]?[\d.]+)", line, re.I)
                if m:
                    self.z_origin = round(self.z_origin + float(m.group(1)), 4)

    # ---- HTTP ------------------------------------------------------------------------------
    def reply(self, method: str, path: str, query: dict, body: dict, headers: dict) -> tuple[int, dict]:
        self.calls.append((method, path))
        if self.api_key and headers.get("x-api-key") != self.api_key:
            return 401, {"error": {"code": 401, "message": "Unauthorized"}}
        if path == "/server/info":
            return 200, {"result": {"klippy_connected": self.klippy != "disconnected", "klippy_state": self.klippy}}
        if self.klippy in ("disconnected", "startup") and path.startswith("/printer/"):
            return 503, {"error": {"code": 503, "message": "Klippy Host not connected"}}
        if path == "/printer/info":
            return 200, {"result": {"state": self.klippy, "hostname": "voron-falsa",
                                    "software_version": "v0.12.0-fake"}}
        if path == "/printer/objects/query":
            objs = self.objects()
            return 200, {"result": {"eventtime": 1.0, "status": {k: v for k, v in objs.items() if k in query}}}
        if path == "/server/files/metadata":
            meta = self.metadata.get(query.get("filename", ""))
            if meta is None:
                return 404, {"error": {"code": 404, "message": "Metadata not available"}}
            return 200, {"result": meta}
        if method == "POST" and path == "/printer/print/pause" and self.state == "printing":
            self.state = "paused"
            return 200, {"result": "ok"}
        if method == "POST" and path == "/printer/print/resume" and self.state == "paused":
            self.state = "printing"
            return 200, {"result": "ok"}
        if method == "POST" and path == "/printer/print/cancel" and self.state in ("printing", "paused"):
            self.state = "cancelled"
            self.nozzle_target = self.bed_target = 0.0
            return 200, {"result": "ok"}
        if method == "POST" and path.startswith("/printer/print/"):
            return 400, {"error": {"code": 400, "message": "Print not in progress"}}
        if method == "POST" and path == "/printer/gcode/script":
            self._gcode(str(body.get("script") or query.get("script") or ""))
            return 200, {"result": "ok"}
        return 404, {"error": {"code": 404, "message": "Not Found"}}

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = (await reader.readline()).decode().split()
            headers, length = {}, 0
            while (line := (await reader.readline()).decode().strip()):
                k, _, v = line.partition(":")
                headers[k.strip().lower()] = v.strip()
            length = int(headers.get("content-length", 0) or 0)
            raw = await reader.readexactly(length) if length else b""
            method, target = (request + ["GET", "/"])[:2] if len(request) >= 2 else ("GET", "/")
            url = urlsplit(target)
            query = {k: (v[0] if v else "") for k, v in parse_qs(url.query, keep_blank_values=True).items()}
            body = json.loads(raw) if raw else {}
            code, data = self.reply(method, unquote(url.path), query, body, headers)
            out = json.dumps(data).encode()
            reason = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found",
                      503: "Service Unavailable"}.get(code, "Error")
            writer.write(f"HTTP/1.1 {code} {reason}\r\nContent-Type: application/json\r\nConnection: close\r\n"
                         f"Content-Length: {len(out)}\r\n\r\n".encode() + out)
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, ValueError):
            pass
        finally:
            writer.close()

    async def start(self, host: str = "127.0.0.1", port: int = 0) -> int:
        self._server = await asyncio.start_server(self._handle, host, port)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    def start_in_thread(self) -> int:
        """Sobe o servidor num laço próprio (para testes síncronos com TestClient)."""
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
    ap.add_argument("--port", type=int, default=7125)
    ap.add_argument("--api-key", default="", help="exige essa chave (X-Api-Key)")
    ap.add_argument("--print", dest="file", help="simula uma impressão desse arquivo")
    ap.add_argument("--seconds", type=float, default=300, help="duração da impressão simulada")
    ap.add_argument("--layers", type=int, default=150)
    ap.add_argument("--sem-camadas", action="store_true", help="fatiador sem SET_PRINT_STATS_INFO")
    args = ap.parse_args()

    async def run():
        fake = FakeMoonraker(args.api_key)
        port = await fake.start(args.host, args.port)
        print(f"Moonraker falso em {args.host}:{port}")
        if args.file:
            fake.start_print(args.file, args.layers, layer_info=not args.sem_camadas,
                             estimated_time=args.seconds)
            step = 1.0
            while True:
                await asyncio.sleep(step)
                if fake.state == "printing":
                    fake.advance(100 * step / args.seconds, step)
                    if fake.progress >= 1:
                        fake.finish()
    asyncio.run(run())


if __name__ == "__main__":
    main()

"""Impressora Flashforge falsa (protocolo TCP 8899 e API HTTP 8898 do modo Somente LAN), para testes e
para desenvolver sem a máquina. Com ``creator5=True`` imita a Creator 5: sem o TCP 8899, com a
descoberta UDP e o /detail das 4 cabeças, a partir das respostas reais em ``tests/captures/``.

Rodar à parte, simulando uma impressão:
    uv run python -m tests.fake_printer --port 8899 --print "Teste.3mf"
    uv run python -m tests.fake_printer --creator5 --print "Teste.3mf"   # API 8898 e descoberta 48899
"""
from __future__ import annotations

import argparse
import asyncio
import json
import copy
import threading
import time
from pathlib import Path

CAPTURES = Path(__file__).with_name("captures")


class _Discovery(asyncio.DatagramProtocol):
    def __init__(self, printer: "FakePrinter"):
        self.printer = printer

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        self.printer.discovery_requests += 1
        self.transport.sendto(self.printer.discovery_packet, addr)


class FakePrinter:
    def __init__(self, creator5: bool = False):
        self.creator5 = creator5
        self.machine_status = "READY"
        self.move_mode = "READY"
        self.file = ""
        self.progress = 0
        self.layer = 0
        self.layers = 0
        self.led = True
        self.nozzle = (25.0, 0.0)
        self.bed = (24.0, 0.0)
        self.commands: list[str] = []
        self.refuse_control = False
        self.port = 0
        # API HTTP (modo Somente LAN)
        self.serial = "SNFAKE0001"
        self.check_code = "12345"
        self.lan_mode = True
        self.http_port = 0
        self.http_calls: list[dict] = []   # corpo de cada POST (com o código)
        self.speed, self.fan, self.z = 100, 100, 0.0
        self.remaining = 0.0
        self.http_status_override = ""     # força um "status" (heating, canceling...)
        # Creator 5: 4 cabeças (temperatura, alvo) e a que está em uso (1 a 4)
        self.heads = [(25.0, 0.0)] * 4
        self.active_head = 1
        self.discovery_port = 0
        self.discovery_requests = 0
        self._discovery = None
        if creator5:
            self.serial = "SNFAKEC500001"
            self.discovery_packet = (CAPTURES / "creator5_discovery.bin").read_bytes()
            self._c5 = json.loads((CAPTURES / "creator5_api.json").read_text("utf-8"))
        self._http_server: asyncio.base_events.Server | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: asyncio.base_events.Server | None = None
        self._thread: threading.Thread | None = None

    # ---- estado ---------------------------------------------------------------------------
    def start_print(self, file: str = "Teste.3mf", layers: int = 100) -> None:
        self.machine_status, self.move_mode = "BUILDING", "MOVING"
        self.file, self.progress, self.layer, self.layers = file, 0, 1, layers
        self.nozzle, self.bed = (220.0, 220.0), (65.0, 65.0)
        self.heads = [(120.0, 120.0)] * 4
        self.heads[self.active_head - 1] = self.nozzle

    def advance(self, pct: int) -> None:
        self.progress = min(100, pct)
        self.layer = max(1, round(self.layers * self.progress / 100))

    def finish(self, completed_state: bool = False) -> None:
        self.progress, self.layer = 100, self.layers
        self.machine_status = "BUILDING_COMPLETED" if completed_state else "READY"
        self.move_mode = "READY"
        self.nozzle, self.bed = (60.0, 0.0), (50.0, 0.0)

    # ---- API HTTP -------------------------------------------------------------------------
    def _http_status(self) -> str:
        if self.http_status_override:
            return self.http_status_override
        ms = self.machine_status
        if ms == "PAUSED":
            return "pause"
        if ms.startswith("BUILDING_COMPLETED"):
            return "completed"
        if ms.startswith("BUILDING"):
            return "printing"
        return "ready"

    def detail(self) -> dict:
        if self.creator5:
            return self._detail_c5()
        active = self._http_status() in ("printing", "pause", "heating", "pausing")
        return {
            "status": self._http_status(), "printFileName": self.file, "printProgress": self.progress / 100,
            "printLayer": self.layer, "targetPrintLayer": self.layers,
            "rightTemp": self.nozzle[0], "rightTargetTemp": self.nozzle[1], "leftTemp": 0, "leftTargetTemp": 0,
            "platTemp": self.bed[0], "platTargetTemp": self.bed[1],
            "lightStatus": "open" if self.led else "close",
            "printSpeedAdjust": self.speed, "coolingFanSpeed": self.fan if active else 0,
            "zAxisCompensation": self.z, "estimatedTime": self.remaining if active else 0.0,
            "printDuration": 600 if active else 0, "name": "AD5X Falsa", "firmwareVersion": "v3.1.8",
        }

    def _detail_c5(self) -> dict:
        """O /detail real da Creator 5, com o estado desta impressora falsa."""
        d = copy.deepcopy(self._c5["detail"]["detail"])
        active = self._http_status() in ("printing", "pause", "heating", "pausing")
        d.update({
            "status": self._http_status(), "printFileName": self.file, "printProgress": self.progress / 100,
            "printLayer": self.layer, "targetPrintLayer": self.layers,
            "nozzleTemps": [t for t, _ in self.heads], "nozzleTargetTemps": [g for _, g in self.heads],
            "leftTemp": self.heads[0][0], "leftTargetTemp": self.heads[0][1],
            "rightTemp": self.heads[0][0], "rightTargetTemp": self.heads[0][1],
            "platTemp": self.bed[0], "platTargetTemp": self.bed[1],
            "lightStatus": "open" if self.led else "close",
            "printSpeedAdjust": self.speed, "coolingFanSpeed": self.fan if active else 0,
            "zAxisCompensation": self.z, "estimatedTime": self.remaining if active else 0.0,
            "printDuration": 600 if active else 0,
        })
        d["matlStationInfo"]["currentSlot"] = self.active_head
        return d

    def _http_reply(self, path: str, body: dict) -> dict:
        self.http_calls.append({"path": path, **body})
        if not self.lan_mode:
            return {"code": -2, "message": "Lan mode error"}
        if not isinstance(body.get("serialNumber"), str) or not isinstance(body.get("checkCode"), str):
            return {"code": -1, "message": "Parameters is error"}
        if body["serialNumber"] != self.serial or body["checkCode"] != self.check_code:
            return {"code": 1, "message": "Access code is different"}
        ok = {"code": 0, "message": "Success"}
        if path == "/checkCode":
            return ok
        if path == "/detail":
            return {**ok, "detail": self.detail()}
        if path == "/product" and self.creator5:
            return self._c5["product"]
        if path == "/control":
            cmd, args = body["payload"]["cmd"], body["payload"].get("args", {})
            if cmd == "jobCtl_cmd":
                self._reply({"pause": "~M25", "continue": "~M24", "cancel": "~M26"}[args["action"]])
            elif cmd == "lightControl_cmd":
                self.led = args["status"] == "open"
            elif cmd == "printerCtl_cmd":
                self.speed = args.get("speed", self.speed)
                self.fan = args.get("coolingFan", self.fan)
                self.z = args.get("zAxisCompensation", self.z)
            else:
                return {"code": 2, "message": "unknown cmd"}
            return ok
        return {"code": -1, "message": "not found"}

    async def _handle_http(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = (await reader.readline()).decode()
            length = 0
            while (line := (await reader.readline()).decode().strip()):
                if line.lower().startswith("content-length:"):
                    length = int(line.split(":", 1)[1])
            raw = await reader.readexactly(length) if length else b"{}"
            path = request.split()[1] if len(request.split()) > 1 else "/"
            out = json.dumps(self._http_reply(path, json.loads(raw or b"{}"))).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
                         + f"Content-Length: {len(out)}\r\n\r\n".encode() + out)
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, ValueError):
            pass
        finally:
            writer.close()

    async def start_http(self, host: str = "127.0.0.1", port: int = 0) -> int:
        self._http_server = await asyncio.start_server(self._handle_http, host, port)
        self.http_port = self._http_server.sockets[0].getsockname()[1]
        return self.http_port

    def _reply(self, cmd: str) -> list[str]:
        code = cmd.split()[0].lstrip("~")
        head = [f"CMD {code} Received."]
        if code == "M601":
            return head + (["Control failed."] if self.refuse_control else ["Control Success V2.1."])
        if code == "M602":
            return head + ["Control Release."]
        if code == "M115":
            return head + ["Machine Type: Flashforge AD5X", "Machine Name: AD5X Falsa", "Firmware: v3.1.7",
                           f"SN: {self.serial}", "X: 220 Y: 220 Z: 220", "Tool Count: 1",
                           "Mac Address:00:11:22:33:44:55 "]
        if code == "M119":
            return head + ["Endstop: X-max: 110 Y-max: 110 Z-min: 0", f"MachineStatus: {self.machine_status}",
                           f"MoveMode: {self.move_mode}", "Status: S:1 L:0 J:0 F:0",
                           f"LED: {1 if self.led else 0}", f"CurrentFile: {self.file}"]
        if code == "M27":
            return head + [f"SD printing byte {self.progress}/100", f"Layer: {self.layer}/{self.layers}"]
        if code == "M105":
            return head + [f"T0:{self.nozzle[0]:.1f}/{self.nozzle[1]:.1f} T1:0.0/0.0 B:{self.bed[0]:.1f}/{self.bed[1]:.1f}"]
        if code == "M25":
            if self.machine_status.startswith("BUILDING"):
                self.machine_status, self.move_mode = "PAUSED", "PAUSED"
            return head
        if code == "M24":
            if self.machine_status == "PAUSED":
                self.machine_status, self.move_mode = "BUILDING", "MOVING"
            return head
        if code == "M26":
            self.machine_status, self.move_mode = "READY", "READY"
            return head
        if code in ("M104", "M140") and " S" in cmd:
            target = float(cmd.split(" S", 1)[1].split()[0])
            if code == "M104":
                self.nozzle = (self.nozzle[0], target)
            else:
                self.bed = (self.bed[0], target)
            return head
        if code == "M146":
            self.led = "r255" in cmd
            return head
        return head + ["Unknown command"]

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                cmd = line.decode().strip()
                if not cmd:
                    continue
                self.commands.append(cmd)
                writer.write(("\r\n".join(self._reply(cmd)) + "\r\nok\r\n").encode())
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    # ---- servidor --------------------------------------------------------------------------
    async def start(self, host: str = "127.0.0.1", port: int = 0, http_port: int = 0,
                    discovery_port: int = 0) -> int:
        if self.creator5:   # sem o TCP 8899: só a API e a descoberta UDP
            loop = asyncio.get_running_loop()
            self._discovery, _ = await loop.create_datagram_endpoint(
                lambda: _Discovery(self), local_addr=(host, discovery_port))
            self.discovery_port = self._discovery.get_extra_info("sockname")[1]
        else:
            self._server = await asyncio.start_server(self._handle, host, port)
            self.port = self._server.sockets[0].getsockname()[1]
        await self.start_http(host, http_port)
        return self.port

    async def stop(self) -> None:
        if self._discovery:
            self._discovery.close()
            self._discovery = None
        for server in (self._server, self._http_server):
            if server:
                server.close()
                await server.wait_closed()

    def start_in_thread(self) -> int:
        """Sobe o servidor num laço próprio (para testes síncronos com TestClient)."""
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            self._loop.run_until_complete(self.start())
            ready.set()
            self._loop.run_forever()

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        ready.wait(5)
        return self.port

    def stop_thread(self) -> None:
        if self._loop:
            fut = asyncio.run_coroutine_threadsafe(self.stop(), self._loop)
            fut.result(5)
            self._loop.call_soon_threadsafe(self._loop.stop)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--http-port", type=int, default=8898, help="API do modo Somente LAN (código 12345)")
    ap.add_argument("--creator5", action="store_true", help="imita a Creator 5 (só API e descoberta UDP 48899)")
    ap.add_argument("--print", dest="file", help="simula uma impressão desse arquivo")
    ap.add_argument("--seconds", type=float, default=300, help="duração da impressão simulada")
    args = ap.parse_args()

    printer = FakePrinter(creator5=args.creator5)

    async def run():
        port = await printer.start(args.host, args.port, args.http_port, 48899 if args.creator5 else 0)
        where = f"descoberta UDP {printer.discovery_port}" if args.creator5 else f"TCP {port}"
        print(f"impressora falsa em {args.host} ({where}, API {printer.http_port}, código {printer.check_code})")
        if args.file:
            printer.start_print(args.file, layers=200)
            t0 = time.monotonic()
            while printer.progress < 100:
                await asyncio.sleep(1)
                if printer.machine_status == "BUILDING":
                    printer.advance(int(100 * (time.monotonic() - t0) / args.seconds))
                elif printer.machine_status == "READY":
                    break
            if printer.machine_status == "BUILDING":
                printer.finish()
        await asyncio.Event().wait()

    asyncio.run(run())


if __name__ == "__main__":
    main()

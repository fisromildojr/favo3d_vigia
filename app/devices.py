"""Dispositivos do computador (webcams e portas seriais) vistos de dentro do container.

No Docker o ``/dev`` do computador fica montado só leitura em ``HOST_DEV_DIR`` (``/hostdev``), para
que webcams e impressoras USB plugadas depois de o container subir também apareçam. A configuração
guarda sempre o caminho do computador (``/dev/video0``, ``/dev/serial/by-id/...``); a tradução
acontece só na hora de abrir.
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

DEV_DIR = (os.environ.get("HOST_DEV_DIR") or os.environ.get("CAMERA_DEV_DIR") or "/dev").rstrip("/")
SYS_TTY = Path("/sys/class/tty")


def host_path(path: str) -> str:
    """``/dev/ttyUSB0`` → ``/hostdev/ttyUSB0`` (no Docker); fora do Docker não muda nada."""
    if path.startswith("/dev/"):
        return DEV_DIR + path[len("/dev"):]
    return path


def _usb_info(tty: str) -> dict[str, str]:
    """Fabricante, produto e VID:PID de uma porta, lidos do sysfs (que o container também enxerga)."""
    dev = SYS_TTY / tty / "device"
    out: dict[str, str] = {}
    try:
        node = dev.resolve()
    except OSError:
        return out
    for parent in [node, *node.parents]:
        if (parent / "idVendor").exists():
            for key, fname in (("vid", "idVendor"), ("pid", "idProduct"),
                               ("manufacturer", "manufacturer"), ("product", "product")):
                f = parent / fname
                if f.exists():
                    out[key] = f.read_text().strip()
            break
    return out


def list_serial_ports() -> list[dict]:
    """Portas seriais USB, com o caminho estável ``/dev/serial/by-id/...`` quando existe."""
    by_id: dict[str, str] = {}
    for link in sorted(glob.glob(f"{DEV_DIR}/serial/by-id/*")):
        target = os.path.basename(os.path.realpath(link))
        by_id.setdefault(target, "/dev/serial/by-id/" + os.path.basename(link))
    ports = []
    for node in sorted(glob.glob(f"{DEV_DIR}/ttyUSB*") + glob.glob(f"{DEV_DIR}/ttyACM*")):
        tty = os.path.basename(node)
        usb = _usb_info(tty)
        label = " ".join(v for v in (usb.get("manufacturer"), usb.get("product")) if v) or tty
        ports.append({
            "path": by_id.get(tty, f"/dev/{tty}"),
            "device": f"/dev/{tty}",
            "name": label,
            "usb_id": f"{usb['vid']}:{usb['pid']}" if "vid" in usb and "pid" in usb else "",
        })
    return ports

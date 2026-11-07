"""Sugestão de ajuste dos parafusos da mesa a partir da malha (como o SCREWS_TILT_CALCULATE do Klipper).

O Klipper mede com o sensor exatamente sobre cada parafuso. Aqui a altura sobre o parafuso vem da malha
salva (interpolação bilinear entre os 4 pontos vizinhos), então é uma estimativa: depois de mexer nos
parafusos, nivele de novo para conferir.

Voltas no formato do Klipper: ``HH:MM`` onde ``01:00`` é uma volta inteira e ``00:15`` um quarto de volta.
"""
from __future__ import annotations

OK_MM = 0.05   # abaixo disso o canto está bom (≈ 4 "minutos" num M4)


def height_at(mesh: list[list[float]], area: tuple[float, float, float, float], x: float, y: float) -> float:
    """Altura em (x, y) por interpolação bilinear; ``mesh[j][i]``, linha 0 = frente (y mínimo)."""
    x0, y0, x1, y1 = area
    nx, ny = len(mesh[0]), len(mesh)
    fx = min(max((x - x0) / (x1 - x0) * (nx - 1), 0.0), nx - 1.0)
    fy = min(max((y - y0) / (y1 - y0) * (ny - 1), 0.0), ny - 1.0)
    i, j = min(int(fx), nx - 2), min(int(fy), ny - 2)
    tx, ty = fx - i, fy - j
    front = mesh[j][i] * (1 - tx) + mesh[j][i + 1] * tx
    back = mesh[j + 1][i] * (1 - tx) + mesh[j + 1][i + 1] * tx
    return front * (1 - ty) + back * ty


def clock(turns: float) -> str:
    """0.57 volta → ``00:34``."""
    minutes = round(abs(turns) * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def tilt(mesh: list[list[float | None]], cfg: dict) -> dict | None:
    """Quanto girar cada parafuso. ``cfg`` vem de ``bed_screws`` no perfil."""
    if not mesh or any(v is None for row in mesh for v in row):
        return None
    area = tuple(cfg["mesh_area"])
    pitch = float(cfg.get("pitch", 0.7))
    screws = [{"name": name, "x": x, "y": y, "z": round(height_at(mesh, area, x, y), 3)}
              for x, y, name in cfg["positions"]]
    # Referência: o parafuso que deixa o menor total para girar (fica parado). O Klipper usa o primeiro;
    # escolher o do meio evita apertar uns e soltar outros além do necessário.
    ref = min(screws, key=lambda s: sum(abs(o["z"] - s["z"]) for o in screws))
    for s in screws:
        delta = round(s["z"] - ref["z"], 3)          # > 0: canto mais alto que a referência → baixar
        s["ref"] = s is ref
        s["delta"] = delta
        s["action"] = "ref" if s is ref else ("ok" if abs(delta) < OK_MM else ("lower" if delta > 0 else "raise"))
        s["turns"] = round(abs(delta) / pitch, 2)
        s["clock"] = clock(delta / pitch)
    needed = any(s["action"] in ("lower", "raise") for s in screws)
    return {"screws": screws, "needed": needed, "thread": cfg.get("thread", ""), "pitch": pitch}

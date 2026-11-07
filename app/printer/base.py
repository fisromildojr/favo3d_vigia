"""Tipos comuns a todos os drivers de impressora.

Cada driver (``flashforge``, ``marlin``) devolve os mesmos ``PrinterInfo`` e ``PrinterStatus`` com o
estado já normalizado, para que monitor, painel, Telegram e (depois) timelapse e IA não precisem
saber como cada impressora conversa.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

# Estados normalizados (o que o resto do sistema usa)
PRINTING = "printing"
PAUSED = "paused"
READY = "ready"
COMPLETED = "completed"
BUSY = "busy"
ERROR = "error"
UNKNOWN = "unknown"

ADJUST_KINDS = ("nozzle", "bed", "speed", "flow", "fan", "z")
CALIBRATION_KINDS = ("leveling", "pid_nozzle", "pid_bed")


class PrinterError(Exception):
    """Falha de conexão ou resposta inesperada da impressora."""


class Refused(PrinterError):
    """Pedido recusado pelo próprio Vigia, antes de chegar à impressora (fora do limite, não imprimindo...)."""


@dataclass
class PrinterInfo:
    machine_type: str = ""
    name: str = ""
    firmware: str = ""
    serial: str = ""
    mac: str = ""
    build_volume: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PrinterStatus:
    state: str = UNKNOWN
    machine_status: str = ""
    move_mode: str = ""
    file: str = ""
    progress: float | None = None
    layer: int | None = None
    layer_total: int | None = None
    nozzle: float | None = None
    nozzle_target: float | None = None
    bed: float | None = None
    bed_target: float | None = None
    led: bool | None = None
    # ajustes durante a impressão (None = o driver não sabe o valor atual)
    speed: int | None = None        # %
    flow: int | None = None         # %
    fan: int | None = None          # % da ventoinha da peça
    z_offset: float | None = None   # mm somados por baby-step nesta impressão
    # tempo informado pela própria impressora (API da Flashforge); None = ela não informa
    remaining: float | None = None  # segundos que faltam
    remaining_frozen: bool = False  # aquecendo/pausada: o valor está parado (sem hora do fim)
    elapsed: float | None = None    # segundos desde o início
    raw: dict[str, list[str]] = field(default_factory=dict)

    @property
    def active(self) -> bool:
        """Há um trabalho em andamento (imprimindo ou pausado)."""
        return self.state in (PRINTING, PAUSED)

    def to_dict(self, with_raw: bool = False) -> dict:
        d = asdict(self)
        if not with_raw:
            d.pop("raw")
        d["active"] = self.active
        return d


class Driver:
    """Interface de um driver. Todos os métodos levantam ``PrinterError`` quando falham."""

    async def info(self) -> PrinterInfo:
        raise NotImplementedError

    async def status(self) -> PrinterStatus:
        raise NotImplementedError

    async def pause(self) -> None:
        raise NotImplementedError

    async def resume(self) -> None:
        raise NotImplementedError

    async def cancel(self) -> None:
        raise NotImplementedError

    async def light(self, on: bool) -> None:
        raise PrinterError("esta impressora não tem luz controlável")

    async def calibrate(self, kind: str, temp: float | None = None,
                        points: list[tuple[int, int, float]] | None = None) -> None:
        """Começa uma calibração (``CALIBRATION_KINDS``); o andamento sai em ``calibration()``."""
        raise PrinterError("esta impressora não calibra pelo Vigia")

    def calibration(self) -> dict | None:
        """Calibração atual ou a última: ``{kind, running, started, finished, ok, error, result, progress}``."""
        return None

    async def stop_calibration(self) -> None:
        raise PrinterError("não há calibração para interromper")

    async def adjust(self, kind: str, value: float) -> None:
        """Ajuste durante a impressão; ``kind`` é uma de ``ADJUST_KINDS``. O ``z`` é o total desejado."""
        raise PrinterError("esta impressora não aceita ajustes")

    async def tick(self) -> None:
        """Leitura rápida entre consultas (só drivers que recebem mensagens sem pedir, como o Marlin)."""

    def layer_mark(self) -> tuple[int, int | None, int | None] | None:
        """Marcações de camada do G-code: ``(contador, camada, total)``; ``None`` = o driver não tem."""
        return None

    async def close(self) -> None:
        """Libera a conexão (porta serial, socket...)."""

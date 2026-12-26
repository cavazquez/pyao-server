"""Menú y operaciones comunes a las bandejas nativas."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum


class Action(IntEnum):
    """Identificadores de las opciones que comparten los menús nativos."""

    LOGS = 1
    STOP = 2
    DETACH = 3


MENU = {
    Action.LOGS: "Ver registros",
    Action.STOP: "Detener servidor",
    Action.DETACH: "Cerrar indicador (servidor continúa)",
}


@dataclass
class Tray:
    """Operaciones de la bandeja y referencia nativa válida hasta su cierre."""

    handle: object
    set_title: Callable[[str], None]
    next_action: Callable[[], Action | None]

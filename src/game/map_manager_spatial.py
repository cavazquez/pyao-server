"""Extensión de MapManager con índice espacial para colisiones."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from src.game.coordinate_mask import Coordinates

logger = logging.getLogger(__name__)


class SpatialIndexMixin:
    """Mixin para agregar índice espacial al MapManager."""

    _tile_occupation: dict[tuple[int, int, int], str]
    _blocked_tiles: dict[int, Coordinates]
    _closed_doors: dict[int, set[tuple[int, int]]]
    _map_sizes: dict[int, tuple[int, int]]
    tile_overrides: dict[tuple[int, int, int], dict[str, Any]]

    def can_move_to(self, map_id: int, x: int, y: int, *, reservation: str = "") -> bool:
        """Verifica si se puede mover a una posición.

        Args:
            reservation: Reserva propia que puede ocupar el destino.
            map_id: ID del mapa.
            x: Coordenada X.
            y: Coordenada Y.

        Returns:
            True si la posición está libre, False si está bloqueada u ocupada.
        """
        map_sizes = self._map_sizes
        width, height = map_sizes.get(map_id, (100, 100))

        # Verificar límites del mapa
        if x < 1 or x > width or y < 1 or y > height:
            return False

        # Verificar tiles bloqueados (paredes, agua, etc.)
        blocked_tiles = self._blocked_tiles
        overlays = self.tile_overrides
        blocked_override = overlays.get((map_id, x, y), {}).get("blocked")
        if blocked_override is True or (
            blocked_override is not False
            and map_id in blocked_tiles
            and (x, y) in blocked_tiles[map_id]
        ):
            return False

        # Verificar puertas cerradas
        closed_doors = self._closed_doors
        if map_id in closed_doors and (x, y) in closed_doors[map_id]:
            return False

        # Verificar si hay un jugador o NPC en esa posición
        tile_occupation = self._tile_occupation
        key = (map_id, x, y)
        return key not in tile_occupation or bool(
            reservation and tile_occupation.get(key) == f"reservation:{reservation}"
        )

    def reserve_positions(
        self, identity: str, map_id: int, positions: list[tuple[int, int]]
    ) -> None:
        """Reserva casillas sin ceder control entre validar y ocupar.

        Raises:
            ValueError: Si cambió la ocupación o el terreno antes de reservar.
        """
        if not positions or not all(
            self.can_move_to(map_id, x, y, reservation=identity) for x, y in positions
        ):
            message = "El lugar de invocación cambió"
            raise ValueError(message)
        for x, y in positions:
            self._tile_occupation[map_id, x, y] = f"reservation:{identity}"

    def release_positions(
        self, identity: str, position: tuple[int, int, int] | None = None
    ) -> None:
        """Libera sólo casillas de la reserva propia, sin borrar jugadores ni NPCs."""
        occupied = self._tile_occupation
        if position is not None:
            if occupied.get(position) == f"reservation:{identity}":
                del occupied[position]
            return
        marker = f"reservation:{identity}"
        for key in [key for key, occupant in occupied.items() if occupant == marker]:
            del occupied[key]

    def reserve_arrival(
        self, identity: str, map_id: int, x: int, y: int, *, water: bool = False
    ) -> bool:
        """Reserva una llegada validada sin awaits ni sobreescribir otro ocupante.

        Returns:
            Si el destino conocido, dentro de límites y sin puerta cerrada se reservó.
        """
        sizes = self._map_sizes
        if map_id not in sizes:
            return False
        width, height = sizes[map_id]
        if not (1 <= x <= width and 1 <= y <= height):
            return False
        blocked = self._blocked_tiles
        doors = self._closed_doors
        value = self.tile_overrides.get((map_id, x, y), {}).get("blocked")
        if (
            value is True
            or (x, y) in doors.get(map_id, ())
            or (not water and value is not False and (x, y) in blocked.get(map_id, ()))
        ):
            return False
        occupied = self._tile_occupation
        key = (map_id, x, y)
        if key in occupied:
            return False
        occupied[key] = f"reservation:{identity}"
        return True

    def is_tile_occupied(self, map_id: int, x: int, y: int) -> bool:
        """Verifica si un tile está ocupado por un jugador o NPC.

        Args:
            map_id: ID del mapa.
            x: Coordenada X.
            y: Coordenada Y.

        Returns:
            True si está ocupado, False si está libre.
        """
        key = (map_id, x, y)
        return key in self._tile_occupation

    def get_tile_occupant(self, map_id: int, x: int, y: int) -> str | None:
        """Obtiene información sobre quién ocupa un tile.

        Args:
            map_id: ID del mapa.
            x: Coordenada X.
            y: Coordenada Y.

        Returns:
            String con formato 'player:user_id' o 'npc:instance_id', o None si está libre.
        """
        tile_occupation = self._tile_occupation
        key = (map_id, x, y)
        return tile_occupation.get(key)

    def get_tile_block_reason(self, map_id: int, x: int, y: int) -> str | None:
        """Retorna la razón por la que un tile está bloqueado.

        Args:
            map_id: ID del mapa.
            x: Coordenada X.
            y: Coordenada Y.

        Returns:
            Cadena describiendo la causa del bloqueo o ``None`` si el tile está libre.
        """
        map_sizes = self._map_sizes
        width, height = map_sizes.get(map_id, (100, 100))
        if x < 1 or x > width or y < 1 or y > height:
            return "fuera de límites del mapa"

        blocked_tiles = self._blocked_tiles
        if map_id in blocked_tiles and (x, y) in blocked_tiles[map_id]:
            return "tile bloqueado del mapa (map_data)"

        tile_occupation = self._tile_occupation
        occupant = tile_occupation.get((map_id, x, y))
        if occupant:
            if occupant.startswith("player:"):
                return f"ocupado por jugador {occupant.split(':', 1)[1]}"
            if occupant.startswith("npc:"):
                return f"ocupado por NPC {occupant.split(':', 1)[1]}"
            return f"ocupado ({occupant})"

        return None

    def update_player_tile(
        self, user_id: int, map_id: int, old_x: int, old_y: int, new_x: int, new_y: int
    ) -> None:
        """Actualiza la posición de un jugador en el índice espacial.

        Args:
            user_id: ID del jugador.
            map_id: ID del mapa.
            old_x: Coordenada X anterior.
            old_y: Coordenada Y anterior.
            new_x: Nueva coordenada X.
            new_y: Nueva coordenada Y.
        """
        # Limpiar posición anterior
        old_key = (map_id, old_x, old_y)
        if self._tile_occupation.get(old_key) == f"player:{user_id}":
            del self._tile_occupation[old_key]

        # Marcar nueva posición
        new_key = (map_id, new_x, new_y)
        self._tile_occupation[new_key] = f"player:{user_id}"

    def update_npc_tile(
        self, instance_id: str, map_id: int, old_x: int, old_y: int, new_x: int, new_y: int
    ) -> None:
        """Actualiza la posición de un NPC en el índice espacial.

        Args:
            instance_id: ID de instancia del NPC.
            map_id: ID del mapa.
            old_x: Coordenada X anterior.
            old_y: Coordenada Y anterior.
            new_x: Nueva coordenada X.
            new_y: Nueva coordenada Y.
        """
        # Limpiar posición anterior
        old_key = (map_id, old_x, old_y)
        if self._tile_occupation.get(old_key) == f"npc:{instance_id}":
            del self._tile_occupation[old_key]

        # Marcar nueva posición
        new_key = (map_id, new_x, new_y)
        self._tile_occupation[new_key] = f"npc:{instance_id}"

    def load_map_data(self, map_id: int, map_file_path: str | Path) -> None:
        """Carga datos de un mapa desde archivo JSON.

        Args:
            map_id: ID del mapa.
            map_file_path: Ruta al archivo JSON del mapa.
        """
        try:
            with Path(map_file_path).open(encoding="utf-8") as f:
                data = json.load(f)

            # Cargar tiles bloqueados
            blocked: set[tuple[int, int]] = set()
            blocked.update((tile["x"], tile["y"]) for tile in data.get("blocked_tiles", []))

            self._blocked_tiles[map_id] = blocked
            logger.info("Mapa %d cargado: %d tiles bloqueados", map_id, len(blocked))

        except FileNotFoundError:
            logger.warning("Archivo de mapa no encontrado: %s", map_file_path)
        except json.JSONDecodeError:
            logger.exception("Error parseando archivo de mapa: %s", map_file_path)

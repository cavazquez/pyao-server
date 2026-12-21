"""Pasos modulares para la secuencia de transición de mapa."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

if TYPE_CHECKING:
    from src.game.map_manager import MapManager
    from src.messaging.message_sender import MessageSender
    from src.repositories.player_repository import PlayerRepository
    from src.services.multiplayer_broadcast_service import MultiplayerBroadcastService

logger = logging.getLogger(__name__)


@dataclass
class MapTransitionContext:
    """Contexto para la transición de mapa."""

    user_id: int
    username: str
    char_body: int
    char_head: int
    current_map: int
    current_x: int
    current_y: int
    new_map: int
    new_x: int
    new_y: int
    heading: int
    message_sender: MessageSender
    weapon: int = 0
    shield: int = 0
    helmet: int = 0
    boots: int = 0
    position_committed: bool = False
    navigation_changed: bool = False
    show_name: bool = True


class MapTransitionStep(ABC):
    """Paso abstracto en la secuencia de transición de mapa."""

    @abstractmethod
    async def execute(self, context: MapTransitionContext) -> None:
        """Ejecuta el paso de transición."""


class SendChangeMapStep(MapTransitionStep):
    """Paso 1: Enviar CHANGE_MAP al cliente."""

    async def execute(self, context: MapTransitionContext) -> None:
        """Envía el paquete CHANGE_MAP para que el cliente cargue el nuevo mapa."""
        logger.debug("Paso 1: Enviando CHANGE_MAP al mapa %d", context.new_map)
        await context.message_sender.send_change_map(context.new_map)


class ClientLoadDelayStep(MapTransitionStep):
    """Paso 2: Delay para que el cliente cargue el mapa."""

    def __init__(self, delay: float = 0.1) -> None:
        """Inicializa el paso con el delay especificado."""
        self.delay = delay

    @override
    async def execute(self, context: MapTransitionContext) -> None:
        """Espera a que el cliente cargue el mapa."""
        logger.debug("Paso 2: Esperando %f segundos para carga del cliente", self.delay)
        await asyncio.sleep(self.delay)


class UpdatePositionStep(MapTransitionStep):
    """Paso 3: Actualizar posición en Redis."""

    def __init__(self, player_repo: PlayerRepository) -> None:
        """Inicializa el paso con el repositorio de jugadores."""
        self.player_repo = player_repo

    async def execute(self, context: MapTransitionContext) -> None:
        """Actualiza la posición del jugador en Redis."""
        logger.debug("Paso 3: Actualizando posición en Redis")
        if context.position_committed:
            return
        await self.player_repo.set_position(
            context.user_id, context.new_x, context.new_y, context.new_map, context.heading
        )


class SendPositionUpdateStep(MapTransitionStep):
    """Paso 4: Enviar POS_UPDATE al cliente."""

    async def execute(self, context: MapTransitionContext) -> None:
        """Envía la actualización de posición al cliente."""
        logger.debug("Paso 4: Enviando POS_UPDATE a (%d, %d)", context.new_x, context.new_y)
        await context.message_sender.send_pos_update(context.new_x, context.new_y)


class SendPortalTilesStep(MapTransitionStep):
    """Sincroniza portales antes de crear al actor y aceptar su siguiente input."""

    def __init__(self, send_portals: Callable[[int, MessageSender], Awaitable[int]]) -> None:
        """Recibe la política compartida con el login."""
        self.send_portals = send_portals

    async def execute(self, context: MapTransitionContext) -> None:
        """Aplica las excepciones del mapa recién cargado y su estado de navegación."""
        await self.send_portals(context.new_map, context.message_sender)
        if context.navigation_changed:
            await context.message_sender.send_navigate_toggle()


class RemoveFromOldMapStep(MapTransitionStep):
    """Paso 5: Remover jugador del mapa anterior en MapManager."""

    def __init__(self, map_manager: MapManager) -> None:
        """Inicializa el paso con el gestor de mapas."""
        self.map_manager = map_manager

    async def execute(self, context: MapTransitionContext) -> None:
        """Remueve al jugador del mapa anterior."""
        logger.debug("Paso 5: Removiendo jugador del mapa %d", context.current_map)
        self.map_manager.remove_player(
            context.current_map, context.user_id, expected_sender=context.message_sender
        )


class BroadcastRemoveFromOldMapStep(MapTransitionStep):
    """Paso 6: Broadcast CHARACTER_REMOVE en mapa anterior."""

    def __init__(self, broadcast_service: MultiplayerBroadcastService) -> None:
        """Inicializa el paso con el servicio de broadcast."""
        self.broadcast_service = broadcast_service

    async def execute(self, context: MapTransitionContext) -> None:
        """Envía broadcast de eliminación del jugador en el mapa anterior."""
        logger.debug("Paso 6: Broadcast CHARACTER_REMOVE en mapa %d", context.current_map)
        await self.broadcast_service.broadcast_character_remove(
            context.current_map, context.user_id
        )


class AddToNewMapStep(MapTransitionStep):
    """Paso 7: Agregar jugador al nuevo mapa en MapManager."""

    def __init__(self, map_manager: MapManager) -> None:
        """Inicializa el paso con el gestor de mapas."""
        self.map_manager = map_manager

    async def execute(self, context: MapTransitionContext) -> None:
        """Agrega al jugador al nuevo mapa."""
        logger.debug("Paso 7: Agregando jugador al mapa %d", context.new_map)
        self.map_manager.add_player(
            context.new_map, context.user_id, context.message_sender, context.username
        )


class UpdateTileInNewMapStep(MapTransitionStep):
    """Paso 7b: Marcar tile ocupado en el nuevo mapa en el índice espacial."""

    def __init__(self, map_manager: MapManager) -> None:
        """Inicializa el paso con el gestor de mapas."""
        self.map_manager = map_manager

    async def execute(self, context: MapTransitionContext) -> None:
        """Actualiza la ocupación de tile del jugador en el nuevo mapa.

        Usa old_x/old_y iguales a new_x/new_y para centralizar la lógica
        en update_player_tile incluso en el caso de primer registro.
        """
        logger.debug(
            "Paso 7b: Actualizando tile ocupado en mapa %d pos (%d,%d)",
            context.new_map,
            context.new_x,
            context.new_y,
        )
        self.map_manager.update_player_tile(
            context.user_id,
            context.new_map,
            context.new_x,
            context.new_y,
            context.new_x,
            context.new_y,
        )


class SendSelfCharacterCreateStep(MapTransitionStep):
    """Paso 8: Enviar CHARACTER_CREATE del propio jugador."""

    async def execute(self, context: MapTransitionContext) -> None:
        """Envía el CHARACTER_CREATE del propio jugador."""
        logger.debug("Paso 8: Enviando CHARACTER_CREATE propio")
        await context.message_sender.send_character_create(
            char_index=context.user_id,
            body=context.char_body,
            head=context.char_head,
            weapon=context.weapon,
            shield=context.shield,
            helmet=context.helmet,
            boots=context.boots,
            heading=context.heading,
            x=context.new_x,
            y=context.new_y,
            name=context.username,
            show_name=context.show_name,
        )


class SendExistingPlayersStep(MapTransitionStep):
    """Paso 9: Enviar todos los jugadores existentes en el nuevo mapa."""

    def __init__(
        self,
        send_players_in_map: Callable[[int, MessageSender, int | None], Awaitable[int]],
    ) -> None:
        """Inicializa el paso con la rutina de envío de jugadores."""
        self.send_players_in_map = send_players_in_map

    async def execute(self, context: MapTransitionContext) -> None:
        """Envía los jugadores existentes en el nuevo mapa."""
        logger.debug("Paso 9: Enviando jugadores existentes del mapa %d", context.new_map)
        await self.send_players_in_map(
            context.new_map,
            context.message_sender,
            context.user_id,
        )


class SendNPCsStep(MapTransitionStep):
    """Paso 10: Enviar todos los NPCs del nuevo mapa."""

    def __init__(
        self,
        send_npcs_in_map: Callable[[int, MessageSender], Awaitable[int]],
    ) -> None:
        """Inicializa el paso con la rutina de envío de NPCs."""
        self.send_npcs_in_map = send_npcs_in_map

    async def execute(self, context: MapTransitionContext) -> None:
        """Envía los NPCs del nuevo mapa."""
        logger.debug("Paso 10: Enviando NPCs del mapa %d", context.new_map)
        await self.send_npcs_in_map(context.new_map, context.message_sender)


class SendGroundItemsStep(MapTransitionStep):
    """Paso 11: Enviar todos los objetos del suelo en el nuevo mapa."""

    def __init__(
        self,
        send_ground_items_in_map: Callable[[int, MessageSender], Awaitable[int]],
    ) -> None:
        """Inicializa el paso con la rutina de envío de objetos."""
        self.send_ground_items_in_map = send_ground_items_in_map

    async def execute(self, context: MapTransitionContext) -> None:
        """Envía los objetos del suelo del nuevo mapa."""
        logger.debug("Paso 11: Enviando objetos del suelo del mapa %d", context.new_map)
        await self.send_ground_items_in_map(context.new_map, context.message_sender)


class BroadcastCreateInNewMapStep(MapTransitionStep):
    """Paso 12: Broadcast CHARACTER_CREATE del jugador a otros en el nuevo mapa."""

    def __init__(self, broadcast_service: MultiplayerBroadcastService) -> None:
        """Inicializa el paso con el servicio de broadcast."""
        self.broadcast_service = broadcast_service

    async def execute(self, context: MapTransitionContext) -> None:
        """Envía broadcast de creación del jugador en el nuevo mapa."""
        logger.debug("Paso 12: Broadcast CHARACTER_CREATE en mapa %d", context.new_map)
        await self.broadcast_service.broadcast_character_create(
            map_id=context.new_map,
            char_index=context.user_id,
            body=context.char_body,
            head=context.char_head,
            weapon=context.weapon,
            shield=context.shield,
            helmet=context.helmet,
            boots=context.boots,
            heading=context.heading,
            x=context.new_x,
            y=context.new_y,
            name=context.username,
        )


class MapTransitionOrchestrator:
    """Orquestador que ejecuta la secuencia de transición de mapa."""

    def __init__(self, steps: list[MapTransitionStep]) -> None:
        """Inicializa el orquestador con la lista de pasos."""
        self.steps = steps

    async def execute_transition(self, context: MapTransitionContext) -> None:
        """Ejecuta todos los pasos de la transición de mapa."""
        logger.info(
            "Iniciando transición de mapa para %s (ID:%d): %d -> %d",
            context.username,
            context.user_id,
            context.current_map,
            context.new_map,
        )

        for i, step in enumerate(self.steps, 1):
            try:
                await step.execute(context)
                logger.debug("Paso %d completado: %s", i, step.__class__.__name__)
            except Exception:
                logger.exception("Error en paso %d (%s)", i, step.__class__.__name__)
                raise

        logger.info(
            "Transición completada para %s (ID:%d): (%d,%d) -> (%d,%d)",
            context.username,
            context.user_id,
            context.current_x,
            context.current_y,
            context.new_x,
            context.new_y,
        )

    @classmethod
    def create_default_orchestrator(
        cls,
        player_repo: PlayerRepository,
        map_manager: MapManager,
        broadcast_service: MultiplayerBroadcastService,
        send_players_in_map: Callable[[int, MessageSender, int | None], Awaitable[int]],
        send_npcs_in_map: Callable[[int, MessageSender], Awaitable[int]],
        send_ground_items_in_map: Callable[[int, MessageSender], Awaitable[int]],
        send_portals: Callable[[int, MessageSender], Awaitable[int]] | None = None,
    ) -> MapTransitionOrchestrator:
        """Crea un orquestador con la secuencia predeterminada de 12 pasos.

        Returns:
            MapTransitionOrchestrator configurado con la secuencia estándar.
        """
        steps: list[MapTransitionStep] = [
            UpdatePositionStep(player_repo),
            RemoveFromOldMapStep(map_manager),
            AddToNewMapStep(map_manager),
            UpdateTileInNewMapStep(map_manager),
            SendChangeMapStep(),
        ]
        if send_portals is not None:
            steps.append(SendPortalTilesStep(send_portals))
        steps.extend(
            [
                SendPositionUpdateStep(),
                BroadcastRemoveFromOldMapStep(broadcast_service),
                SendSelfCharacterCreateStep(),
                SendExistingPlayersStep(send_players_in_map),
                SendNPCsStep(send_npcs_in_map),
                SendGroundItemsStep(send_ground_items_in_map),
                BroadcastCreateInNewMapStep(broadcast_service),
            ]
        )
        return cls(steps)

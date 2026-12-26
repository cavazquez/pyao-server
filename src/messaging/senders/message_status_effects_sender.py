"""Componente para enviar mensajes de efectos de estado al cliente."""

import asyncio
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.constants.effects import MEDITATION_FX_ID
from src.messaging.senders.message_inventory_sender import InventoryMessageSender
from src.network.msg_status_effects import (
    build_blind_no_more_response,
    build_blind_response,
    build_dumb_no_more_response,
    build_dumb_response,
    build_paralize_ok_response,
    build_rest_ok_response,
    build_set_invisible_response,
    build_update_tag_and_status_response,
)
from src.network.msg_visual_effects import build_create_fx_response
from src.network.packet_builder import PacketBuilder
from src.network.packet_id import ServerPacketID
from src.repositories.campfire_repository import CampfireRepository
from src.utils.redis_config import RedisKeys

if TYPE_CHECKING:
    from collections.abc import Generator

    from src.game.map_manager import MapManager
    from src.network.client_connection import ClientConnection
    from src.repositories.player_repository import PlayerRepository

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _VisibleActor:
    """Estado publicado para una aparición concreta del actor en esta conexión."""

    invisible: bool | None = None
    meditation_fx: bool = False


class StatusEffectsMessageSender:
    """Maneja el envío de mensajes de efectos de estado al cliente."""

    def __init__(
        self, connection: ClientConnection, inventory: InventoryMessageSender | None = None
    ) -> None:
        """Inicializa el sender de efectos de estado.

        Args:
            connection: Conexión con el cliente.
            inventory: Emisor del paquete MEDITATE_TOGGLE de esta misma conexión.
        """
        self.connection = connection
        self._inventory = inventory or InventoryMessageSender(connection)
        self._status_lock = asyncio.Lock()
        self._paralyzed = False
        self._blind = False
        self._dumb = False
        self._actors: dict[int, _VisibleActor] = {}
        self._visibility_lock = asyncio.Lock()
        self._meditating = False
        self._resting = False
        self._campfire_map = 0
        self._campfires: set[tuple[int, int]] = set()
        self._campfire_lock = asyncio.Lock()

    async def send_meditate_toggle(self) -> None:
        """Emite un paquete explícito. Las acciones del juego usan sync_meditation."""
        async with self._status_lock:
            await self._set_meditation(not self._meditating)

    async def _set_meditation(self, active: bool) -> None:
        # 0x44 invierte el estado del cliente. La comparación y el envío ocurren
        # con _status_lock tomado, y sólo recordamos un envío que terminó bien.
        if active != self._meditating:
            await self._inventory.send_meditate_toggle()
            self._meditating = active

    async def _set_meditation_fx(self, user_id: int, active: bool) -> None:
        actor = self._actor(user_id)
        if active != actor.meditation_fx:
            fx, loops = (MEDITATION_FX_ID, -1) if active else (0, 0)
            await self.connection.send(build_create_fx_response(user_id, fx, loops))
            actor.meditation_fx = active

    async def sync_meditation(self, user_id: int, repository: PlayerRepository) -> bool | None:
        """Confirma al dueño el estado y el aura sin depender de un mapa cargado.

        Returns:
            Estado confirmado en Redis, o None si la conexión pertenece a otro jugador.
        """
        # El tick puede adelantarse a la acción tras la escritura en Redis.
        # Leer bajo ambos locks impide repetir su toggle o reiniciar el aura.
        async with self._visibility_lock, self._status_lock:
            if self.connection.session_user_id not in {None, user_id}:
                return None
            hp, fallback, state = await repository.redis.hmget(
                RedisKeys.player_user_stats(user_id), ["min_hp", "hp", "meditating"]
            )
            active = int(hp if hp is not None else fallback or 0) > 0 and state == "1"
            await self._set_meditation(active)
            await self._set_meditation_fx(user_id, active)
            return active

    async def sync_campfires(self, user_id: int, repository: PlayerRepository) -> None:
        """Restaura fogatas visibles y retira las que vencieron aunque cambie la conexión."""
        async with self._campfire_lock:
            await self._sync_campfires(user_id, repository)

    async def _sync_campfires(self, user_id: int, repository: PlayerRepository) -> None:
        position = await repository.get_position(user_id)
        if position is None:
            return
        map_id = position["map"]
        if self._campfire_map != map_id:
            self._campfire_map, self._campfires = map_id, set()
        fires = await CampfireRepository(repository.redis).positions(map_id, time.time())
        for x, y in fires - self._campfires:
            await self.connection.send(
                PacketBuilder()
                .add_byte(ServerPacketID.OBJECT_CREATE)
                .add_byte(x)
                .add_byte(y)
                .add_int16(1521)
                .to_bytes()
            )
        for x, y in self._campfires - fires:
            await self.connection.send(
                PacketBuilder()
                .add_byte(ServerPacketID.OBJECT_DELETE)
                .add_byte(x)
                .add_byte(y)
                .to_bytes()
            )
        self._campfires = fires

    def _actor(self, char_index: int) -> _VisibleActor:
        if char_index not in self._actors:
            self._actors[char_index] = _VisibleActor()
        return self._actors[char_index]

    def invalidate_character(self, char_index: int) -> None:
        """Desvincula el actor anterior sin esperar al tick ni a sus lecturas de Redis."""
        # Los envíos en curso conservan una referencia al actor anterior. Al terminar
        # nunca deben marcar el aura o la invisibilidad del actor recién creado.
        self._actors.pop(char_index, None)

    @contextmanager
    def record_visual_effect(self, char_index: int, fx: int, loops: int) -> Generator[None]:
        """Registra sólo los efectos persistentes cuyo envío terminó correctamente."""
        active = fx == MEDITATION_FX_ID and loops == -1
        actor = self._actor(char_index) if active or fx == 0 else None
        yield
        if actor is not None:
            actor.meditation_fx = active

    async def sync_visibility(
        self, user_id: int, repository: PlayerRepository, maps: MapManager
    ) -> None:
        """Sincroniza invisibilidad y meditación sin duplicar lecturas ni reiniciar FX."""
        async with self._visibility_lock:
            await self._sync_visible_states(user_id, repository, maps)

    async def _sync_visible_states(
        self, user_id: int, repository: PlayerRepository, maps: MapManager
    ) -> None:
        position = await repository.get_position(user_id)
        if position is None:
            return
        users = set(maps.get_players_in_map(position["map"])) | {user_id}
        self._actors = {uid: actor for uid, actor in self._actors.items() if uid in users}
        now = time.time()
        for uid in users:
            stats = await repository.redis.hgetall(RedisKeys.player_user_stats(uid))
            hidden = (
                int(stats.get("min_hp", 0)) > 0
                and max(float(stats.get("invisible_until", 0)), float(stats.get("hidden_until", 0)))
                > now
            )
            if self._actor(uid).invisible != hidden:
                await self.send_set_invisible(uid, hidden)
            alive = int(stats.get("min_hp", stats.get("hp", 0))) > 0
            await self._set_meditation_fx(uid, alive and stats.get("meditating") == "1")

    async def send_blind(self) -> None:
        """Envía paquete BLIND para activar efecto de ceguera."""
        response = build_blind_response()
        logger.info("[%s] Enviando BLIND", self.connection.address)
        await self.connection.send(response)
        self._blind = True

    async def send_blind_no_more(self) -> None:
        """Envía paquete BLIND_NO_MORE para desactivar efecto de ceguera."""
        response = build_blind_no_more_response()
        logger.info("[%s] Enviando BLIND_NO_MORE", self.connection.address)
        await self.connection.send(response)
        self._blind = False

    async def send_dumb(self) -> None:
        """Envía paquete DUMB para activar efecto de estupidez."""
        response = build_dumb_response()
        logger.info("[%s] Enviando DUMB", self.connection.address)
        await self.connection.send(response)
        self._dumb = True

    async def send_dumb_no_more(self) -> None:
        """Envía paquete DUMB_NO_MORE para desactivar efecto de estupidez."""
        response = build_dumb_no_more_response()
        logger.info("[%s] Enviando DUMB_NO_MORE", self.connection.address)
        await self.connection.send(response)
        self._dumb = False

    async def send_paralize_ok(self) -> None:
        """Envía paquete PARALIZE_OK para confirmar parálisis/inmovilización."""
        async with self._status_lock:
            response = build_paralize_ok_response()
            await self.connection.send(response)
            self._paralyzed = not self._paralyzed

    async def sync_status(self, user_id: int, repository: PlayerRepository) -> None:
        """Lee dentro del lock y emite sólo transiciones, incluso con publicaciones concurrentes."""
        async with self._status_lock:
            stats = await repository.redis.hgetall(RedisKeys.player_user_stats(user_id))
            alive = int(stats.get("min_hp", stats.get("hp", 0))) > 0
            now = time.time()
            paralyzed = alive and float(stats.get("immobilized_until", 0)) > now
            blind = alive and float(stats.get("blinded_until", 0)) > now
            dumb = alive and float(stats.get("dumb_until", 0)) > now
            meditating = alive and stats.get("meditating") == "1"
            resting = alive and stats.get("resting") == "1"
            if resting != self._resting:
                await self.connection.send(build_rest_ok_response())
                self._resting = resting
            if self.connection.session_user_id in {None, user_id}:
                await self._set_meditation(meditating)
            if paralyzed != self._paralyzed:
                await self.connection.send(build_paralize_ok_response())
                self._paralyzed = paralyzed
            if blind != self._blind:
                await self.connection.send(
                    build_blind_response() if blind else build_blind_no_more_response()
                )
                self._blind = blind
            if dumb != self._dumb:
                await self.connection.send(
                    build_dumb_response() if dumb else build_dumb_no_more_response()
                )
                self._dumb = dumb

    async def send_rest_ok(self) -> None:
        """Envía paquete REST_OK para confirmar descanso."""
        response = build_rest_ok_response()
        logger.info("[%s] Enviando REST_OK", self.connection.address)
        await self.connection.send(response)

    async def send_set_invisible(self, char_index: int, invisible: bool) -> None:
        """Envía paquete SET_INVISIBLE para marcar personaje como invisible/visible.

        Args:
            char_index: Índice del personaje.
            invisible: True para ocultar el personaje, False para mostrarlo.
        """
        actor = self._actor(char_index)
        response = build_set_invisible_response(char_index, invisible)
        logger.info(
            "[%s] Enviando SET_INVISIBLE: charIndex=%d, invisible=%s",
            self.connection.address,
            char_index,
            invisible,
        )
        await self.connection.send(response)
        actor.invisible = invisible

    async def send_update_tag_and_status(
        self, char_index: int, nick_color: int, user_tag: str
    ) -> None:
        """Envía paquete UPDATE_TAG_AND_STATUS para actualizar nick color y tag.

        Args:
            char_index: Índice del personaje.
            nick_color: Color del nick (0=Ciudadano, 1=Criminal, 2=Newbie, etc.).
            user_tag: Nombre/tag del personaje.
        """
        response = build_update_tag_and_status_response(char_index, nick_color, user_tag)
        logger.info(
            "[%s] Enviando UPDATE_TAG_AND_STATUS: charIndex=%d, nickColor=%d, tag=%s",
            self.connection.address,
            char_index,
            nick_color,
            user_tag,
        )
        await self.connection.send(response)

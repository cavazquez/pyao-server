"""Shared type declarations for clan service mixins."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.game.map_manager import MapManager
    from src.messaging.message_sender import MessageSender
    from src.repositories.clan_repository import ClanRepository
    from src.repositories.player_repository import PlayerRepository
    from src.services.multiplayer_broadcast_service import MultiplayerBroadcastService


class ClanServiceMixinBase:
    """Dependencies injected by ClanService.__init__."""

    clan_repo: ClanRepository
    player_repo: PlayerRepository
    message_sender: MessageSender | None
    broadcast_service: MultiplayerBroadcastService | None
    map_manager: MapManager | None

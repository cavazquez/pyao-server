"""Los contratos del servidor deben mantenerse con conexiones reales o ausentes."""

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fakeredis.aioredis import FakeRedis

from src.network.session_manager import SessionManager
from src.repositories.equipment_repository import EquipmentRepository
from src.repositories.spellbook_repository import SpellbookRepository
from src.services.clan_service import ClanService
from src.services.classic_chat.admin_operations import load_runtime_settings
from src.services.party_service import PartyService
from src.tasks.player.task_walk import TaskWalk
from src.tasks.spells.task_cast_spell import TaskCastSpell
from src.utils.equipment_slot import EquipmentSlot
from src.utils.redis_config import RedisConfig

if TYPE_CHECKING:
    from src.network.session_manager import SessionState
    from src.utils.redis_client import RedisClient


@pytest.mark.asyncio
@pytest.mark.parametrize("decode", [True, False])
async def test_text_commands_preserve_utf8_and_missing_fields(
    redis_client: RedisClient, decode: bool
) -> None:
    """La API del repositorio conserva texto incluso con respuestas binarias."""
    await redis_client.disconnect()
    async with FakeRedis(decode_responses=decode) as raw:
        with patch("src.utils.redis_client.redis.Redis.from_pool", return_value=raw):
            await redis_client.connect(RedisConfig(decode_responses=decode), seed_defaults=False)
        assert await redis_client.get("ausente") is None
        assert await redis_client.set("lugar", "Cañón")
        assert await redis_client.get("lugar") == "Cañón"
        assert await redis_client.hset("datos", mapping={"país": "Perú"}) == 1
        assert await redis_client.hset("datos", {"oro": "50"}) == 1
        assert await redis_client.hget("datos", "país") == "Perú"
        assert await redis_client.hgetall("datos") == {"país": "Perú", "oro": "50"}
        assert await redis_client.hmget("datos", ["país", "falta"]) == ["Perú", None]
        await redis_client.sadd("oficios", "leñador")
        assert await redis_client.smembers("oficios") == {"leñador"}
        assert await redis_client.keys("ofic*") == ["oficios"]
        await raw.hset("config:runtime", "game.combat.pvp_enabled", "false")
        with patch("src.services.classic_chat.admin_operations.config_manager.set") as apply:
            await load_runtime_settings(raw)
            apply.assert_called_once_with("game.combat.pvp_enabled", False)
        await redis_client.disconnect()


@pytest.mark.asyncio
async def test_disconnect_never_shares_player_fallbacks(redis_client: RedisClient) -> None:
    """Dos jugadores desconectados reciben diccionarios vacíos independientes."""
    await redis_client.disconnect()
    with pytest.raises(RuntimeError, match="Redis no está conectado"):
        await redis_client.get("jugador")
    with pytest.raises(RuntimeError, match="Redis no está conectado"):
        redis_client.pipeline()
    equipment = EquipmentRepository(redis_client)
    book = SpellbookRepository(redis_client)
    first = await equipment.get_all_equipment(1)
    first[EquipmentSlot.WEAPON] = 4
    spells = await book.get_all_spells(1)
    spells[1] = 9
    assert await equipment.get_all_equipment(2) == {}
    assert await book.get_all_spells(2) == {}
    assert await book.add_spell(2, 3, 9) is False
    assert await equipment.get_equipped_slot(2, EquipmentSlot.WEAPON) is None


def test_social_services_look_up_the_current_connection() -> None:
    """Grupo y clan resuelven el emisor actual sin construir una conexión incompleta."""
    world = MagicMock()
    party = PartyService(MagicMock(), MagicMock(), map_manager=world)
    clan = ClanService(MagicMock(), MagicMock(), map_manager=world)
    assert party.message_sender is None
    assert clan.message_sender is None
    for connection in (MagicMock(), None, MagicMock()):
        world.get_player_message_sender.return_value = connection
        assert party.get_player_message_sender(1) is connection
        assert clan._get_player_message_sender(1) is connection


@pytest.mark.asyncio
async def test_missing_party_cannot_be_saved() -> None:
    """Una invitación sin grupo vigente no modifica la membresía."""
    groups = AsyncMock()
    party = PartyService(groups, MagicMock())
    with patch.object(party, "can_accept_invitation", return_value=(True, "", None)):
        assert await party.accept_invitation(2, 1) == "La party ya no existe"
    groups.save_party.assert_not_awaited()


def test_empty_session_tracks_login_and_logout_across_tasks() -> None:
    """Caminar y lanzar hechizos comparten la sesión incluso antes de iniciar sesión."""
    session: SessionState = {}
    sender = MagicMock()
    walk = TaskWalk(b"", sender, session_data=session)
    spell = TaskCastSpell(b"", sender, session_data=session)
    other = TaskWalk(b"", MagicMock(), session_data={})
    assert walk.session_data is spell.session_data is session
    assert other.session_data is not session
    SessionManager.set_user_session(session, 42, "Luz")
    assert SessionManager.get_user_id(walk.session_data) == 42
    assert SessionManager.get_username(spell.session_data) == "Luz"
    assert not SessionManager.is_logged_in(other.session_data)
    SessionManager.clear_session(session)
    assert not SessionManager.is_logged_in(walk.session_data)
    assert spell.session_data == {}

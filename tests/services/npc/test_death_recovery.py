"""Recuperación indexada de bajas, progreso y prestigio a través de reinicios."""

import json
import time
from unittest.mock import AsyncMock

import pytest

from src.services.npc.rewards.poison import poison_tick
from src.utils.ground_storage import read_ground
from src.utils.npc_death_index import DEATHS, MIGRATED
from src.utils.redis_config import RedisKeys

QUEST = "senderos-seguros"
STATS = RedisKeys.player_user_stats(1)


async def _accept(world, *, when=0):
    await world.client.hset(
        "quests:1", QUEST, json.dumps({"status": "active", "progress": [0], "accepted_at": when})
    )
    await world.client.hset(STATS, mapping={"faction_id": "royal", "faction_prestige": 24})


async def _progress(world):
    return json.loads(await world.client.hget("quests:1", QUEST))["progress"]


async def _poison(world, *, x=50):
    npc = await world.spawn(npc_id=500, hp=5, x=x)
    now = time.time()
    npc.poisoned_until, npc.poisoned_by_user_id = now + 60, 1
    await world.npcs.update_npc_poisoned_until(npc.instance_id, npc.poisoned_until, 1)
    result = await poison_tick(world.client.redis, npc, now, 2)
    assert result["died"]
    assert await world.client.redis.zscore(DEATHS, npc.instance_id) is not None
    return npc


@pytest.mark.asyncio
async def test_interrupted_experience_notice_keeps_entire_reward(rewards, monkeypatch):
    """La notificación se interrumpe después del commit y antes de retirar la instancia."""
    await _accept(rewards)
    npc = await _poison(rewards)
    publish = AsyncMock(side_effect=ConnectionError("falló el aviso de XP"))
    monkeypatch.setattr(rewards.service._experience, "publish", publish)
    with pytest.raises(ConnectionError, match="aviso de XP"):
        await rewards.service.handle_npc_death(npc, 2, 50, None)
    assert await _progress(rewards) == [1]
    assert await rewards.client.hget(STATS, "faction_prestige") == "25"
    assert await rewards.client.hget(STATS, "faction_rank") == "1"
    assert (await rewards.player.get_experience(1))[0] == 150
    before = (await read_ground(rewards.client.redis, 2)).encode()
    assert await rewards.client.redis.zscore(DEATHS, npc.instance_id) is not None
    await rewards.service.recover_pending(all_records=True, bootstrap=True)
    await rewards.service.recover_pending()
    assert await _progress(rewards) == [1]
    assert await rewards.client.hget(STATS, "faction_prestige") == "25"
    assert (await rewards.player.get_experience(1))[0] == 150
    assert (await read_ground(rewards.client.redis, 2)).encode() == before
    assert not await rewards.client.redis.zcard(DEATHS)
    publish.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["move", "late", "different_faction", "rejoin", "off_map"])
async def test_delayed_reward_uses_original_map_quest_and_affiliation(rewards, change):
    """Un cambio de mapa, alta nueva o cambio de facción no reasigna una baja antigua."""
    await _accept(rewards)
    if change == "off_map":
        await rewards.player.set_position(1, 41, 50, 3, 3)
    await _poison(rewards)
    if change == "move":
        await rewards.player.set_position(1, 41, 50, 3, 3)
    elif change == "off_map":
        await rewards.player.set_position(1, 41, 50, 2, 3)
    elif change == "late":
        await _accept(rewards, when=time.time() + 1)
    elif change == "different_faction":
        await rewards.client.hset(STATS, "faction_id", "chaos")
    else:
        await rewards.client.hset(STATS, "faction_change_after", "42")
    await rewards.service.recover_pending()
    assert await _progress(rewards) == ([0] if change in {"late", "off_map"} else [1])
    assert await rewards.client.hget(STATS, "faction_prestige") == (
        "25" if change in {"move", "late"} else "24"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", ["pending", "complete", "credited", "expired", "recent_receipt"])
async def test_bootstrap_migrates_old_corpse_once(rewards, monkeypatch, legacy):
    """El arranque migra bajas previas al índice y respeta los recibos de misión anteriores."""
    await _accept(rewards)
    npc = await rewards.spawn(npc_id=500)
    redis = rewards.client.redis
    if legacy != "pending":
        await rewards.client.hset(
            RedisKeys.npc_instance(npc.instance_id), "death_state", "complete"
        )
    if legacy == "credited":
        await rewards.client.hset(f"quest-event:{npc.instance_id}", "credited", "1")
    if legacy in {"expired", "recent_receipt"}:
        await rewards.client.hset(
            RedisKeys.npc_instance(npc.instance_id), "death_at", str(time.time() - 8 * 86400)
        )
    if legacy in {"recent_receipt", "credited"}:
        await redis.set(f"npc:death:{npc.instance_id}", '{"version":2}', ex=86400)
    assert not await redis.zcard(DEATHS)
    await rewards.service.recover_pending(all_records=True, bootstrap=True)
    assert await redis.exists(MIGRATED)
    monkeypatch.setattr(redis, "scan", AsyncMock(side_effect=AssertionError("segunda migración")))
    await rewards.service.recover_pending(all_records=True, bootstrap=True)
    assert (await rewards.player.get_experience(1))[0] == (200 if legacy == "pending" else 100)
    assert await _progress(rewards) == ([0] if legacy in {"credited", "expired"} else [1])
    assert await rewards.client.hget(STATS, "faction_prestige") == (
        "24" if legacy in {"credited", "expired"} else "25"
    )
    assert not await redis.zcard(DEATHS)
    rewards.respawn.schedule_respawn.assert_not_awaited()


@pytest.mark.asyncio
async def test_index_rotates_blocked_deaths_without_global_scan(rewards, monkeypatch):
    """Aunque el primer suelo siga lleno, la baja siguiente cobra en el próximo lote."""
    await _accept(rewards)
    first, second = await _poison(rewards), await _poison(rewards, x=60)
    redis = rewards.client.redis
    await redis.mset({f"unrelated:{i}": "x" for i in range(1000)})
    monkeypatch.setattr(redis, "scan", AsyncMock(side_effect=AssertionError("barrido global")))
    monkeypatch.setattr("src.services.npc.npc_death_service.RECOVERY_BATCH", 1)
    positions = rewards.service._drop_positions
    monkeypatch.setattr(
        rewards.service,
        "_drop_positions",
        lambda npc: () if npc.instance_id == first.instance_id else positions(npc),
    )
    await rewards.service.recover_pending()
    assert await _progress(rewards) == [0]
    assert await rewards.client.hget(STATS, "faction_prestige") == "24"
    assert await redis.zcard(DEATHS) == 2
    await rewards.service.recover_pending()
    assert await _progress(rewards) == [1]
    assert await rewards.npcs.get_npc(second.instance_id) is None
    assert await redis.zrange(DEATHS, 0, -1) == [first.instance_id]
    monkeypatch.setattr(rewards.service, "_drop_positions", positions)
    await rewards.service.recover_pending()
    assert await _progress(rewards) == [2]
    assert await rewards.client.hget(STATS, "faction_prestige") == "26"
    assert not await redis.zcard(DEATHS)


@pytest.mark.asyncio
async def test_index_rejects_orphaned_and_live_instances(rewards):
    """Un índice desfasado no autoriza gastar experiencia ni retirar un NPC vivo."""
    npc = await rewards.spawn(hp=100)
    await rewards.client.redis.zadd(DEATHS, {npc.instance_id: 1, "missing": 2})
    await rewards.service.recover_pending()
    assert not await rewards.client.redis.zcard(DEATHS)
    assert await rewards.npcs.get_npc(npc.instance_id) is not None
    assert (await rewards.player.get_experience(1))[0] == 100


@pytest.mark.asyncio
async def test_notification_failure_does_not_block_rest_of_batch(rewards, monkeypatch):
    """Un fallo de publicación no bloquea las demás bajas ni duplica el siguiente pago."""
    await _accept(rewards)
    first, second = await _poison(rewards), await _poison(rewards, x=60)
    publish = AsyncMock(side_effect=[ConnectionError("aviso interrumpido"), None])
    monkeypatch.setattr(rewards.service._experience, "publish", publish)
    await rewards.service.recover_pending()
    assert await rewards.client.redis.zrange(DEATHS, 0, -1) == [first.instance_id]
    assert await rewards.npcs.get_npc(second.instance_id) is None
    await rewards.service.recover_pending()
    assert not await rewards.client.redis.zcard(DEATHS)
    assert await _progress(rewards) == [2]
    assert await rewards.client.hget(STATS, "faction_prestige") == "26"

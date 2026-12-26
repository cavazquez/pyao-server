"""Cola durable de instancias con recompensas o retiro pendientes."""

import time
from typing import TYPE_CHECKING, cast

from redis.exceptions import WatchError

from src.utils.redis_config import RedisKeys

if TYPE_CHECKING:
    from collections.abc import Mapping

    from redis.asyncio import Redis
    from redis.asyncio.client import Pipeline

DEATHS = "npc:deaths:pending"
MIGRATED = "npc:deaths:index:v1"
STATES = frozenset({"pending", "complete"})


def enqueue_death_index(
    pipe: Pipeline, instance: str, before: Mapping[str, str], after: Mapping[str, str]
) -> None:
    """Mantiene el índice dentro del EXEC de daño, recompensa, reanimación o retiro."""
    if after.get("death_state") in STATES and int(after.get("hp", 1)) <= 0:
        pipe.zadd(DEATHS, {instance: time.time()}, nx=True)
    elif before.get("death_state") in STATES:
        pipe.zrem(DEATHS, instance)


async def migrate_deaths(redis: Redis, batch: int) -> None:
    """Incorpora cadáveres antiguos al arrancar, sin perder el orden al repetir una migración."""
    if await redis.exists(MIGRATED):
        return
    cursor = 0
    while True:
        cursor, keys = await redis.scan(cursor, match="npc:instance:*", count=batch)
        if keys:
            async with redis.pipeline(transaction=False) as pipe:
                for key in keys:
                    pipe.hmget(key, ["death_state", "hp"])
                states = await pipe.execute()
            pending: dict[str, float] = {
                cast("str", key).removeprefix("npc:instance:"): 0.0
                for key, (status, hp) in zip(keys, states, strict=True)
                if status in STATES and hp is not None and int(hp) <= 0
            }
            if pending:
                await redis.zadd(DEATHS, pending, nx=True)
        if not cursor:
            break
    await redis.set(MIGRATED, "1")


async def recovery_batch(redis: Redis, limit: int | None) -> list[str]:
    """Obtiene candidatos sin retirarlos ni desplazar los que ya desaparecieron.

    Returns:
        Al arrancar devuelve la foto completa de pendientes. En marcha rota cada
        lote detrás de los demás para que el suelo lleno no bloquee otra baja.
    """
    if limit is None:
        return cast("list[str]", await redis.zrange(DEATHS, 0, -1))
    async with redis.pipeline(transaction=False) as pipe:
        pipe.zrange(DEATHS, 0, limit - 1)
        pipe.zrange(DEATHS, -1, -1, withscores=True)
        candidates, last = await pipe.execute()
    if candidates and last:
        tail = max(time.time(), last[0][1])
        scores: dict[str, float] = {
            instance: tail + (i + 1) / 1_000_000 for i, instance in enumerate(candidates)
        }
        await redis.zadd(DEATHS, scores, xx=True)
    return cast("list[str]", candidates)


async def recovery_state(redis: Redis, instance: str, *, bootstrap: bool) -> dict[str, str]:
    """Limpia referencias obsoletas y evita recrear una instancia retirada al marcarla.

    Returns:
        Estado del cadáver o vacío si la instancia desapareció o cambió.
    """
    key = RedisKeys.npc_instance(instance)
    if not bootstrap:
        state = cast("dict[str, str]", await redis.hgetall(key))
        if state.get("death_state") in STATES and int(state.get("hp", 1)) <= 0:
            return state
    async with redis.pipeline() as pipe:
        try:
            await pipe.watch(key)
            state = cast("dict[str, str]", await pipe.hgetall(key))
            valid = state.get("death_state") in STATES and int(state.get("hp", 1)) <= 0
            if not valid or bootstrap:
                pipe.multi()
                if valid:
                    state["skip_respawn"] = "1"
                    pipe.hset(key, "skip_respawn", "1")
                else:
                    pipe.zrem(DEATHS, instance)
                await pipe.execute()
        except WatchError:
            return {}
        else:
            return state if valid else {}

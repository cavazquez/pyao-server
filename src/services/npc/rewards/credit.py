"""Progreso del autor del golpe final en el mismo commit que el botín."""

import json
import time
from typing import TYPE_CHECKING, cast

from src.services.expansion.catalog import expansion_catalog
from src.services.expansion.factions import prestige
from src.utils.redis_config import RedisKeys
from src.utils.resource_transaction import Resource, Snapshot

if TYPE_CHECKING:
    from src.models.npc import NPC


LEGACY_EVENT_TTL = 604800


def credit_resources(npc: NPC, killer: int, *, legacy: bool) -> tuple[Resource, ...]:
    """El contexto de experiencia ya observa las estadísticas y posición del autor.

    Returns:
        Diario del autor y, sólo al migrar, antiguo recibo de progreso.
    """
    if killer <= 0 or npc.is_tamed or npc.summoned_by_user_id:
        return ()
    journal = Resource(f"quests:{killer}", "hash")
    if legacy:
        return journal, Resource(f"quest-event:{npc.instance_id}", "hash")
    return (journal,)


def _progress(journal: dict[str, str], npc_id: int, death_at: float) -> dict[str, str]:
    catalog = expansion_catalog()
    changes = {}
    if not catalog.enabled:
        return changes
    for key, saved in journal.items():
        quest = catalog.quests.get(key)
        if not quest:
            continue
        current = json.loads(saved)
        if current["status"] != "active" or float(current.get("accepted_at", 0)) > death_at:
            continue
        progress = list(current["progress"])
        for index, objective in enumerate(quest.objectives):
            if objective.kind == "kill" and objective.target == npc_id:
                progress[index] = min(objective.quantity, int(progress[index]) + 1)
        if progress != current["progress"]:
            if all(progress[i] >= obj.quantity for i, obj in enumerate(quest.objectives)):
                current["status"] = "completed"
            changes[key] = json.dumps({**current, "progress": progress}, separators=(",", ":"))
    return changes


def credit_kill(
    snapshot: Snapshot,
    npc: NPC,
    killer: int,
    writes: dict[str, str | dict[str, str] | set[str]],
) -> None:
    """Suma al diario y combina el prestigio con los cambios de experiencia del mismo jugador."""
    journal_key = f"quests:{killer}"
    if journal_key not in snapshot:
        return
    state = cast("dict[str, str]", snapshot[RedisKeys.npc_instance(npc.instance_id)])
    previous = cast("dict[str, str]", snapshot.get(f"quest-event:{npc.instance_id}") or {})
    stats_key = RedisKeys.player_user_stats(killer)
    stats = cast("dict[str, str]", snapshot[stats_key])
    position = cast("dict[str, str]", snapshot[RedisKeys.player_position(killer)])
    # Tras siete días el recibo anterior pudo caducar aun habiendo pagado.
    # Un recibo de recompensa aún vigente prueba que el pago tiene menos de un día.
    if (
        state.get("death_state") == "complete"
        and not snapshot.get(f"npc:death:{npc.instance_id}")
        and float(state.get("death_at", 0)) <= time.time() - LEGACY_EVENT_TTL
    ):
        return
    if (
        not stats
        or previous.get("credited")
        or int(state.get("death_player_map", position.get("map", 0))) != npc.map_id
    ):
        return
    journal = cast("dict[str, str]", snapshot[journal_key])
    if changes := _progress(journal, npc.npc_id, float(state.get("death_at", "inf"))):
        writes[journal_key] = changes
    if (
        npc.is_hostile
        and state.get("death_faction", stats.get("faction_id")) == stats.get("faction_id")
        and state.get("death_affiliation", stats.get("faction_change_after", "0"))
        == stats.get("faction_change_after", "0")
    ):
        updates = prestige(expansion_catalog(), stats, "npc_kill")
        if updates:
            cast("dict[str, str]", writes.setdefault(stats_key, {})).update(updates)

"""Run the ordinary server with bounded latency diagnostics, without payloads.

python -m tools.profile_runtime --output /tmp/runtime.json -- --host 127.0.0.1 ...
Only command names, packet classes, elapsed times and counters are retained.
The ordinary server entry point does not import or enable this diagnostic.
"""

import argparse
import asyncio
import atexit
from collections import Counter, deque
import math
from contextvars import ContextVar
from functools import wraps
import json
from pathlib import Path
import sys
import time

_packet = ContextVar("profile_packet", default="background")
COMMANDS = {
    "GET",
    "SET",
    "HGET",
    "HGETALL",
    "HSET",
    "HMGET",
    "EXISTS",
    "WATCH",
    "UNWATCH",
    "EXEC",
    "MULTI",
    "EVAL",
    "EVALSHA",
    "SCAN",
    "KEYS",
    "SMEMBERS",
    "SADD",
    "SREM",
    "WAITAOF",
    "DEL",
    "EXPIRE",
    "PING",
    "INCR",
    "DECR",
}


class RuntimeProfile:
    def __init__(self, limit=4096, threshold_ms=5.0):
        self.events = deque(maxlen=limit)
        self.counts = Counter()
        self.errors = Counter()
        self.maximum_ms = {}
        self.samples = {}
        self.threshold_ms = threshold_ms
        self.event_count = 0
        self.started_monotonic = time.monotonic()

    def record(self, stage, started, elapsed_ms=None, *, error=None, process_cpu_ms=None):
        elapsed = (time.monotonic() - started) * 1000 if elapsed_ms is None else elapsed_ms
        self.counts[stage] += 1
        self.samples.setdefault(stage, deque(maxlen=4096)).append(elapsed)
        self.maximum_ms[stage] = max(elapsed, self.maximum_ms.get(stage, 0))
        if error is not None:
            self.errors[stage + ":" + error] += 1
        if error is not None or elapsed >= self.threshold_ms:
            self.event_count += 1
            self.events.append(
                {
                    "stage": stage,
                    "packet": _packet.get(),
                    "started_monotonic": started,
                    "elapsed_ms": elapsed,
                    "error": error,
                    **({"process_cpu_ms": process_cpu_ms} if process_cpu_ms is not None else {}),
                }
            )

    def wrap(self, method, stage, *, command=False):
        @wraps(method)
        async def measured(*args, **kwargs):
            label = stage
            if command:
                # A strict allowlist prevents arguments/keys becoming labels.
                name = args[1] if len(args) > 1 else "other"
                label += ":" + (name if isinstance(name, str) and name in COMMANDS else "other")
            started = time.monotonic()
            error = None
            try:
                return await method(*args, **kwargs)
            except Exception as failure:
                error = type(failure).__name__
                raise
            finally:
                self.record(label, started, error=error)

        return measured

    def report(self):
        summaries = {}
        for stage, samples in self.samples.items():
            ordered = sorted(samples)
            summaries[stage] = {
                "samples": len(ordered),
                **{
                    key: ordered[
                        min(len(ordered) - 1, max(0, math.ceil(len(ordered) * fraction) - 1))
                    ]
                    for key, fraction in (("p50", 0.5), ("p95", 0.95), ("p99", 0.99))
                },
            }
        return {
            "latency_ms": summaries,
            "counts": dict(self.counts),
            "errors": dict(self.errors),
            "maximum_ms": self.maximum_ms,
            "events": list(self.events),
            "event_limit": self.events.maxlen,
            "dropped_events": self.event_count - len(self.events),
            "threshold_ms": self.threshold_ms,
            "started_monotonic": self.started_monotonic,
            "completed_monotonic": time.monotonic(),
            "contains_payloads": False,
        }


def install(profile):
    from redis.asyncio.client import Redis, Pipeline
    from redis.asyncio.connection import AbstractConnection, BlockingConnectionPool, ConnectionPool
    from src.server import ArgentumServer
    from src.utils import durability
    from src.security.password_executor import PasswordExecutor
    from src.services.map.player_map_service import PlayerMapService
    from src.services.map.map_transition_steps import ClientLoadDelayStep
    from src.command_handlers.login_spawn_handler import LoginSpawnHandler

    Redis.execute_command = profile.wrap(Redis.execute_command, "redis", command=True)
    ConnectionPool.get_connection = profile.wrap(ConnectionPool.get_connection, "redis-pool")
    BlockingConnectionPool.get_connection = profile.wrap(
        BlockingConnectionPool.get_connection, "redis-blocking-pool"
    )
    AbstractConnection.read_response = profile.wrap(
        AbstractConnection.read_response, "redis-read-response"
    )
    Pipeline.immediate_execute_command = profile.wrap(
        Pipeline.immediate_execute_command, "redis-watch", command=True
    )
    Pipeline.execute = profile.wrap(Pipeline.execute, "redis-pipeline")
    PasswordExecutor.run = profile.wrap(PasswordExecutor.run, "password-executor")
    for cls, names in (
        (
            PlayerMapService,
            (
                "_send_players_in_map",
                "_send_npcs_in_map",
                "_send_ground_items_in_map",
                "_unblock_exit_tiles",
            ),
        ),
        (ClientLoadDelayStep, ("execute",)),
        (LoginSpawnHandler, ("spawn_player", "send_map_data")),
    ):
        for name in names:
            setattr(cls, name, profile.wrap(getattr(cls, name), cls.__name__ + "." + name))
    from src.services.skill_action_service import SkillActionService
    from src.services.action_cadence import ActionCadence
    from src.services.combat import physical_plan
    from src.utils import resource_transaction
    from src.services import inventory_notifications, player_progression
    from src.game.game_tick import GameTick

    GameTick._persist_metrics = profile.wrap(GameTick._persist_metrics, "tick-metrics-file")
    apply_effect = GameTick._apply_effect_safe_with_metrics

    @wraps(apply_effect)
    async def traced_effect(self, effect, *args):
        label = "effect:" + effect.get_name()
        token = _packet.set(label)
        started = time.monotonic()
        try:
            return await apply_effect(self, effect, *args)
        finally:
            profile.record(label, started)
            _packet.reset(token)

    GameTick._apply_effect_safe_with_metrics = traced_effect

    claim = ActionCadence.claim

    @wraps(claim)
    def timed_claim(*args, **kwargs):
        started = time.monotonic()
        accepted = claim(*args, **kwargs)
        profile.record("cadence-accepted" if accepted else "cadence-rejected", started)
        return accepted

    ActionCadence.claim = timed_claim

    for module, name, stage in (
        (durability, "ensure_aof", "combat-preflight"),
        (physical_plan, "commit_physical", "physical-commit"),
        (resource_transaction, "transact", "resource-transaction"),
        (inventory_notifications, "notify_inventory", "inventory-publish"),
        (player_progression, "publish_progress", "progress-publish"),
    ):
        original_function = getattr(module, name)
        replacement = profile.wrap(original_function, stage)
        for module_name, loaded in tuple(sys.modules.items()):
            if module_name.startswith("src.") and getattr(loaded, name, None) is original_function:
                setattr(loaded, name, replacement)
    SkillActionService._physical = profile.wrap(
        SkillActionService._physical, "physical-with-publication"
    )
    original = durability.require_durable
    measured = profile.wrap(original, "aof-barrier")
    # Some service modules have already imported the function during Server import.
    for name, module in tuple(sys.modules.items()):
        if name.startswith("src.") and getattr(module, "require_durable", None) is original:
            module.require_durable = measured
    asyncio.StreamWriter.drain = profile.wrap(asyncio.StreamWriter.drain, "writer-drain")
    create_task = ArgentumServer.create_task

    def traced_task(*args, **kwargs):
        task = create_task(*args, **kwargs)
        execute = task.execute
        label = type(task).__name__

        async def traced_execute():
            token = _packet.set(label)
            started = time.monotonic()
            try:
                return await execute()
            finally:
                profile.record("packet:" + label, started)
                _packet.reset(token)

        task.execute = traced_execute
        return task

    ArgentumServer.create_task = traced_task
    run = asyncio.run

    async def monitor():
        while True:
            started = time.monotonic()
            cpu_started = time.process_time()
            await asyncio.sleep(0.02)
            profile.record(
                "event-loop-lag", started + 0.02,
                process_cpu_ms=(time.process_time() - cpu_started) * 1000,
            )

    async def instrumented(coroutine):
        observer = asyncio.create_task(monitor(), name="runtime-profile-loop-lag")
        try:
            return await coroutine
        finally:
            observer.cancel()
            await asyncio.gather(observer, return_exceptions=True)

    asyncio.run = lambda coroutine, **kwargs: run(instrumented(coroutine), **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--event-limit", type=int, default=4096,
                        help="Maximum slow/error events retained in the diagnostic")
    parser.add_argument("server_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not 1 <= args.event_limit <= 262144:
        parser.error("--event-limit must be between 1 and 262144")
    profile = RuntimeProfile(limit=args.event_limit)
    atexit.register(lambda: args.output.write_text(json.dumps(profile.report(), indent=2) + "\n"))
    install(profile)
    from src.run_server import main as server_main

    sys.argv = (
        ["pyao-server", *args.server_args[1:]]
        if args.server_args[:1] == ["--"]
        else ["pyao-server", *args.server_args]
    )
    server_main()


if __name__ == "__main__":
    main()

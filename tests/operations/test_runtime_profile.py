"""El diagnóstico opcional conserva tiempos y nombres públicos, nunca argumentos."""

import json

import pytest

from tools.profile_runtime import RuntimeProfile


@pytest.mark.asyncio
async def test_profile_is_bounded_and_never_retains_command_arguments() -> None:
    """Aunque el comando sea desconocido, ni claves ni credenciales llegan al reporte."""
    profile = RuntimeProfile(limit=2, threshold_ms=0)

    async def command(*_args: object) -> bool:
        return True

    measured = profile.wrap(command, "redis", command=True)
    for _ in range(5):
        assert await measured(object(), "PRIVATE_CANARY", "password-canary", "account-canary")
    assert await measured(object(), "GET", "account-canary")
    report = profile.report()
    assert len(report["events"]) == 2
    assert report["dropped_events"] == 4
    assert report["counts"] == {"redis:other": 5, "redis:GET": 1}
    encoded = json.dumps(report)
    assert "PRIVATE_CANARY" not in encoded
    assert "password-canary" not in encoded
    assert "account-canary" not in encoded


@pytest.mark.asyncio
async def test_profile_retains_fast_failures_without_their_messages() -> None:
    """Una excepción corta también debe poder distinguir el pool de la lectura."""
    profile = RuntimeProfile(threshold_ms=60000)

    async def failed_read() -> None:
        message = "private-canary"
        raise TimeoutError(message)

    with pytest.raises(TimeoutError):
        await profile.wrap(failed_read, "redis-read-response")()
    report = profile.report()
    assert report["errors"] == {"redis-read-response:TimeoutError": 1}
    assert report["events"][0]["error"] == "TimeoutError"
    assert "private-canary" not in json.dumps(report)


def test_native_capacity_preserves_snapshot_after_later_activity() -> None:
    """El registro ampliado conserva los eventos de la copia al completar las sondas."""
    profile = RuntimeProfile(limit=65536, threshold_ms=5)
    profile.record("redis", 100.0, 15.0)
    profile.record("event-loop-lag", 101.0, 300.0, process_cpu_ms=15.0)
    for i in range(20000):
        profile.record("redis", 102.0 + i / 1000, 6.0)
    report = profile.report()
    assert report["event_limit"] == 65536
    assert report["dropped_events"] == 0
    assert report["events"][0]["started_monotonic"] == 100
    assert report["events"][1]["started_monotonic"] == 101
    assert report["events"][1]["elapsed_ms"] == 300
    assert report["events"][1]["process_cpu_ms"] == 15

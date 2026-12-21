"""Conserva la firma del método y devuelve una respuesta aislada si falta Redis."""

import logging
from collections.abc import Awaitable, Callable
from copy import copy
from functools import wraps
from typing import Protocol, overload

logger = logging.getLogger(__name__)


class _RedisGuard[Fallback](Protocol):
    def __call__[T, **P](
        self, func: Callable[P, Awaitable[T]], /
    ) -> Callable[P, Awaitable[T | Fallback]]: ...


@overload
def require_redis() -> _RedisGuard[None]: ...


@overload
def require_redis[Fallback](*, default_return: Fallback) -> _RedisGuard[Fallback]: ...


def require_redis[Fallback](
    *, default_return: Fallback | None = None
) -> _RedisGuard[Fallback | None]:
    """Valida la conexión de un repositorio antes de llamar al método.

    Returns:
        Decorador que conserva los argumentos y suma la alternativa de desconexión.
    """

    def decorator[T, **P](
        func: Callable[P, Awaitable[T]],
    ) -> Callable[P, Awaitable[T | Fallback | None]]:
        @wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T | Fallback | None:
            owner = args[0] if args else None
            client = getattr(owner, "redis", None)
            if client is None or not getattr(client, "is_connected", True):
                logger.error(
                    "Cliente Redis no disponible en %s.%s",
                    type(owner).__name__,
                    getattr(func, "__name__", type(func).__name__),
                )
                # Los diccionarios vacíos de equipo y hechizos no se comparten entre jugadores.
                return copy(default_return)
            return await func(*args, **kwargs)

        return wrapper

    return decorator

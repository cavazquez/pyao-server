"""Cliente Redis singleton para el servidor."""

import builtins
import logging
import time
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast

import redis.asyncio as redis

from src.config.config_manager import ConfigManager, config_manager
from src.utils.redis_config import (
    DEFAULT_EFFECTS_CONFIG,
    DEFAULT_SERVER_CONFIG,
    RedisConfig,
    RedisKeys,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from redis.asyncio import Redis
    from redis.asyncio.client import Pipeline
    from redis.typing import FieldT

logger = logging.getLogger(__name__)


def _ensure_ping_success(result: bool) -> None:
    if not result:
        error_msg = "Redis ping failed"
        raise redis.ConnectionError(error_msg)


def _text(value: str | bytes) -> str:
    return value.decode() if isinstance(value, bytes) else value


def _optional_text(value: str | bytes | None) -> str | None:
    return None if value is None else _text(value)


class RedisClient:
    """Cliente Redis singleton con soporte async."""

    _instance: ClassVar[Self | None] = None
    _redis: Redis | None = None
    _decode_responses: bool = True

    def __new__(cls) -> Self:
        """Implementa el patrón singleton."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    async def connect(
        self, config: RedisConfig | None = None, *, seed_defaults: bool = True
    ) -> None:
        """Conecta al servidor Redis.

        Args:
            config: Configuración validada. Si es None, usa la configuración central.
            seed_defaults: Inicializa defaults; el arranque valida el esquema antes de hacerlo.

        Raises:
            ConnectionError: Si no se puede conectar a Redis (puerto cerrado, host inaccesible).
            RedisError: Si hay otro error al conectar a Redis.
        """
        if self._redis is not None:
            logger.warning("Redis ya está conectado")
            return

        if config is None:
            config = RedisConfig.model_validate(config_manager.get_section("redis"))

        try:
            pool = redis.BlockingConnectionPool(
                host=config.host,
                password=config.read_password(),
                port=config.port,
                db=config.db,
                max_connections=config.max_connections,
                timeout=config.pool_timeout,
                decode_responses=config.decode_responses,
                socket_timeout=config.socket_timeout,
                socket_connect_timeout=config.socket_connect_timeout,
            )
            self._redis = redis.Redis.from_pool(pool)
            self._decode_responses = config.decode_responses
            ping_response = self._redis.ping()
            if isinstance(ping_response, bool):
                _ensure_ping_success(ping_response)
            else:
                awaited_result = await ping_response
                _ensure_ping_success(awaited_result)
            logger.info("Conectado a Redis en %s:%d", config.host, config.port)

            if seed_defaults:
                await self._initialize_default_config()

        except redis.ConnectionError as e:
            logger.warning(
                "Redis/Redis Insight: --redis-guide (Snap: pyao.pyao-server --redis-guide)"
            )
            logger.warning("No se pudo conectar a Redis en %s:%d - %s", config.host, config.port, e)
            await self.disconnect()
            raise
        except redis.RedisError:
            logger.exception("Error al conectar a Redis")
            await self.disconnect()
            raise

    async def initialize_defaults(self) -> None:
        """Inicializa los defaults después de validar el esquema persistido."""
        await self._initialize_default_config()

    async def _initialize_default_config(self) -> None:
        """Inicializa la configuración por defecto en Redis si no existe."""
        if self._redis is None:
            return

        for key, value in DEFAULT_SERVER_CONFIG.items():
            await self._redis.set(key, value, nx=True)
        effects = dict(DEFAULT_EFFECTS_CONFIG)
        config = config_manager
        effects[RedisKeys.CONFIG_HUNGER_THIRST_INTERVAL_SED] = str(
            ConfigManager.as_int(config.get("game.hunger_thirst.interval_sed", 180))
        )
        effects[RedisKeys.CONFIG_HUNGER_THIRST_INTERVAL_HAMBRE] = str(
            ConfigManager.as_int(config.get("game.hunger_thirst.interval_hambre", 180))
        )
        for key, value in effects.items():
            await self._redis.set(key, value, nx=True)

    async def disconnect(self) -> None:
        """Desconecta del servidor Redis."""
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None
            logger.info("Desconectado de Redis")

    @property
    def is_connected(self) -> bool:
        """True si Redis está conectado."""
        return self._redis is not None

    @property
    def redis(self) -> Redis:
        """Conexión activa. Impide usar los comandos antes de conectar o tras el cierre."""
        if self._redis is None:
            msg = "Redis no está conectado. Llama a connect() primero."
            raise RuntimeError(msg)
        return self._redis

    # ── Core Redis wrappers ────────────────────────────────────────────

    async def hget(self, key: str, field: str) -> str | None:
        """Lee un campo de un hash."""
        return _optional_text(await self.redis.hget(key, field))

    async def hset(
        self,
        key: str,
        field: str | dict[str, str] | None = None,
        value: str | None = None,
        *,
        mapping: dict[str, str] | None = None,
    ) -> int:
        """Escribe campos en un hash.

        Usa hset_field(key, field, value) para campo único.
        Usa hset(key, mapping={...}) para múltiples campos.
        También acepta hset(key, dict) como shortcut para mapping.
        """
        entries = mapping if mapping is not None else field
        if isinstance(entries, dict):
            # Redis admite campos no textuales; aquí sólo se envían pares str/str.
            return await self.redis.hset(key, mapping=cast("Mapping[FieldT, str]", entries))
        if isinstance(field, str) and value is not None:
            return await self.redis.hset(key, field, value)
        return 0

    async def hset_field(self, key: str, field: str, value: str) -> int:
        """Escribe un solo campo en un hash."""
        return await self.redis.hset(key, field, value)

    def text_hash(self, values: dict[str | bytes, str | bytes]) -> dict[str, str]:
        """Normaliza un hash recibido por comando directo o por transacción.

        Returns:
            El hash original si Redis ya decodificó el texto, o una copia UTF-8.
        """
        if self._decode_responses:
            return cast("dict[str, str]", values)
        return {_text(k): _text(v) for k, v in values.items()}

    async def hgetall(self, key: str) -> dict[str, str]:
        """Lee todos los campos de un hash."""
        return self.text_hash(await self.redis.hgetall(key))

    async def hdel(self, key: str, *fields: str) -> int:
        """Elimina campos de un hash."""
        return await self.redis.hdel(key, *fields)

    async def hmget(self, key: str, fields: list[str]) -> list[str | None]:
        """Lee múltiples campos de un hash."""
        values = await self.redis.hmget(key, fields)
        if self._decode_responses:
            return cast("list[str | None]", values)
        return [_optional_text(v) for v in values]

    async def exists(self, key: str) -> int:
        """Verifica si una key existe."""
        return await self.redis.exists(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        """Establece el valor de una key.

        Args:
            key: Clave.
            value: Valor.
            ex: TTL en segundos (opcional).
        """
        return bool(await self.redis.set(key, value, ex=ex))

    async def get(self, key: str) -> str | None:
        """Obtiene el valor de una key."""
        return _optional_text(await self.redis.get(key))

    async def delete(self, *keys: str) -> int:
        """Elimina una o más keys."""
        return await self.redis.delete(*keys)

    async def sadd(self, key: str, *members: str) -> int:
        """Agrega miembros a un set."""
        return await self.redis.sadd(key, *members)

    async def smembers(self, key: str) -> builtins.set[str]:
        """Obtiene todos los miembros de un set."""
        values = await self.redis.smembers(key)
        if self._decode_responses:
            return cast("builtins.set[str]", values)
        return {_text(v) for v in values}

    async def srem(self, key: str, *members: str) -> int:
        """Remueve miembros de un set."""
        return await self.redis.srem(key, *members)

    async def keys(self, pattern: str) -> list[str]:
        """Busca keys por patrón."""
        values = await self.redis.keys(pattern)
        if self._decode_responses:
            return cast("list[str]", values)
        return [_text(v) for v in values]

    async def incr(self, key: str) -> int:
        """Incrementa una key en 1."""
        return await self.redis.incr(key)

    async def incrby(self, key: str, amount: int) -> int:
        """Incrementa una key por amount."""
        return await self.redis.incrby(key, amount)

    async def decr(self, key: str) -> int:
        """Decrementa una key en 1."""
        return await self.redis.decr(key)

    async def decrby(self, key: str, amount: int) -> int:
        """Decrementa una key por amount."""
        return await self.redis.decrby(key, amount)

    async def setex(self, key: str, seconds: int, value: str) -> bool:
        """Establece una key con TTL."""
        return await self.redis.setex(key, seconds, value)

    async def scard(self, key: str) -> int:
        """Tamaño de un set."""
        return await self.redis.scard(key)

    def pipeline(self, transaction: bool = True) -> Pipeline:
        """Crea un pipeline Redis para operaciones atómicas."""
        return self.redis.pipeline(transaction=transaction)

    async def flushdb(self) -> bool:
        """Limpia toda la base de datos (solo para tests)."""
        return await self.redis.flushdb()

    # ── Server config ──────────────────────────────────────────────────

    async def get_server_host(self) -> str:
        """Obtiene el host del servidor desde Redis."""
        value = await self.get(RedisKeys.CONFIG_SERVER_HOST)
        return value if value is not None else "0.0.0.0"

    async def get_server_port(self) -> int:
        """Obtiene el puerto del servidor desde Redis."""
        value = await self.get(RedisKeys.CONFIG_SERVER_PORT)
        return int(value) if value is not None else 7666

    async def set_server_host(self, host: str) -> None:
        """Establece el host del servidor en Redis."""
        await self.set(RedisKeys.CONFIG_SERVER_HOST, host)
        logger.info("Host del servidor actualizado: %s", host)

    async def set_server_port(self, port: int) -> None:
        """Establece el puerto del servidor en Redis."""
        await self.set(RedisKeys.CONFIG_SERVER_PORT, str(port))
        logger.info("Puerto del servidor actualizado: %d", port)

    # ── Connection counters ────────────────────────────────────────────

    async def increment_connections(self) -> int:
        """Incrementa el contador de conexiones activas."""
        count = await self.incr(RedisKeys.SERVER_CONNECTIONS_COUNT)
        return int(count) if isinstance(count, (int, str)) else 0

    async def decrement_connections(self) -> int:
        """Decrementa el contador de conexiones activas."""
        count = await self.decr(RedisKeys.SERVER_CONNECTIONS_COUNT)
        return int(count) if isinstance(count, (int, str)) else 0

    async def get_connections_count(self) -> int:
        """Obtiene el número de conexiones activas."""
        value = await self.get(RedisKeys.SERVER_CONNECTIONS_COUNT)
        return int(value) if value is not None else 0

    # ── Player sessions ────────────────────────────────────────────────

    async def set_player_session(self, user_id: int, data: dict[str, Any]) -> None:
        """Establece la sesión de un jugador."""
        key = RedisKeys.session_active(user_id)
        await self.hset(key, {k: str(v) for k, v in data.items()})
        logger.info("Sesión establecida para jugador %d", user_id)

    async def get_player_session(self, user_id: int) -> dict[str, str]:
        """Obtiene la sesión de un jugador."""
        key = RedisKeys.session_active(user_id)
        return await self.hgetall(key)

    async def delete_player_session(self, user_id: int) -> None:
        """Elimina la sesión de un jugador."""
        key = RedisKeys.session_active(user_id)
        await self.delete(key)
        logger.info("Sesión eliminada para jugador %d", user_id)

    async def update_player_last_seen(self, user_id: int) -> None:
        """Actualiza el timestamp de último acceso de un jugador."""
        key = RedisKeys.session_last_seen(user_id)
        await self.set(key, str(int(time.time())))

    # ── Active merchant sessions ───────────────────────────────────────

    async def get_active_merchant(self, user_id: int) -> int | None:
        """Obtiene el NPC ID del mercader activo para un jugador."""
        value = await self.get(RedisKeys.session_active_merchant(user_id))
        if value is None:
            return None
        try:
            return int(value)
        except ValueError, TypeError:
            return None

    async def set_active_merchant(self, user_id: int, npc_id: int) -> None:
        """Establece el mercader activo para un jugador."""
        key = RedisKeys.session_active_merchant(user_id)
        await self.set(key, str(npc_id))

    async def delete_active_merchant(self, user_id: int) -> None:
        """Elimina el mercader activo para un jugador."""
        key = RedisKeys.session_active_merchant(user_id)
        await self.delete(key)

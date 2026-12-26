"""Compra concurrente y venta impar en Redis nativo con replay tras SIGKILL."""

import asyncio
import json
from typing import TYPE_CHECKING

from src.config.game_config import RedisConfig
from src.economy.merchant_rules import merchant_rules
from src.models.item import Item, ItemType
from src.models.items_catalog import ITEMS_CATALOG
from src.operations.redis_persistence import require
from src.operations.redis_sandbox import RedisSandbox, docker
from src.repositories.inventory_repository import InventoryRepository
from src.repositories.merchant_repository import MerchantRepository
from src.repositories.player_repository import PlayerRepository
from src.services.commerce_service import CommerceService
from src.services.npc_trade_plan import OFFER_CHANGED, commerce_price
from src.utils.gold_atomic import operation_id
from src.utils.redis_client import RedisClient
from src.utils.redis_config import RedisKeys

if TYPE_CHECKING:
    from typing import Any

NPC_ID = 123
PRICE = 11
STARTING_GOLD = 100
EXPECTED_TOTAL_GOLD = 204  # Dos saldos iniciales - compra 11 + venta 15.
EXPECTED_ITEMS = 16  # Diez ganancias concurrentes además de las seis unidades iniciales.
LAST_SLOT = 30
LILITH = 14
BLUE, YELLOW = 37, 36
BUYER, OTHER = 3, 4
WALLET = 500


def settings(sandbox: RedisSandbox) -> RedisConfig:
    """Devuelve configuración únicamente del Redis descartable propio.

    Returns:
        Endpoint autenticado del ensayo, sin datos productivos.
    """
    return RedisConfig(host="127.0.0.1", port=sandbox.port, password_file=sandbox.password_file)


async def scenario(
    config: RedisConfig, identities: tuple[str, str, str], *, seed: bool
) -> dict[str, Any]:
    """Ejecuta acciones identificadas y devuelve una instantánea para comparar tras la caída.

    Returns:
        Recursos y resultados sintéticos, sin credenciales ni rutas de secretos.
    """
    client = RedisClient()
    await client.connect(config, seed_defaults=False)
    try:
        inventory, player = InventoryRepository(client), PlayerRepository(client)
        merchant = MerchantRepository(client)
        catalog = {
            1: Item(
                item_id=1,
                name="Poción",
                item_type=ItemType.POTION,
                graphic_id=100,
                value=PRICE,
                stackable=True,
            )
        }
        service = CommerceService(inventory, merchant, catalog, player)
        if seed:
            for user_id in [1, 2]:
                await player.update_gold(user_id, STARTING_GOLD)
            await inventory.set_slot(1, LAST_SLOT, 1, 5)
            await client.hset(RedisKeys.merchant_inventory(NPC_ID), mapping={"slot_1": "1:1"})
        purchases = asyncio.gather(
            *(
                service.buy_item(
                    user_id,
                    NPC_ID,
                    1,
                    1,
                    item_id=1,
                    unit_price=PRICE,
                    operation_id=identities[user_id - 1],
                )
                for user_id in [1, 2]
            )
        )
        if seed:
            await asyncio.gather(
                purchases,
                *(inventory.add_item(1, 1, 1) for _ in range(10)),
                inventory.swap_slots(1, 30, 1),
                inventory.swap_slots(1, 1, 30),
            )
        results = await purchases
        require(
            sum(success for success, _message in results) == 1, "Una compra por la última unidad"
        )
        success, message = await service.sell_item(
            1, NPC_ID, LAST_SLOT, 3, operation_id=identities[2]
        )
        require(success and "15 oro" in message, "Venta con fórmula impar exacta")
        balances = [await player.get_gold(user_id) for user_id in [1, 2]]
        require(sum(balances) == EXPECTED_TOTAL_GOLD, "Sin doble débito ni pago repetido")
        inventories = await asyncio.gather(
            *(inventory.get_inventory_slots(user_id) for user_id in [1, 2])
        )
        stock = await merchant.get_all_items(NPC_ID)
        total_items = sum(stack.quantity for values in inventories for stack in values.values())
        require(
            total_items + sum(item.quantity for item in stock) == EXPECTED_ITEMS,
            "Objetos conservados",
        )
        return {
            "balances": balances,
            "inventories": [await inventory.get_inventory(user_id) for user_id in [1, 2]],
            "stock": await merchant.get_inventory(NPC_ID),
            "results": results,
        }
    finally:
        await client.disconnect()


async def replaced_offer(config: RedisConfig) -> None:
    """La última poción cambia de dueño, de artículo y luego de precio antes de confirmar."""
    client = RedisClient()
    await client.connect(config, seed_defaults=False)
    try:
        inventory, player = InventoryRepository(client), PlayerRepository(client)
        merchant = MerchantRepository(client)
        service = CommerceService(
            inventory, merchant, ITEMS_CATALOG, player, accepted_types=merchant_rules()
        )
        stock, skills = RedisKeys.merchant_inventory(LILITH), RedisKeys.player_skills(BUYER)
        for user_id in (BUYER, OTHER):
            await player.update_gold(user_id, WALLET)
        await inventory.set_slot(OTHER, LAST_SLOT, YELLOW, 1)
        await client.hset(stock, mapping={"slot_1": f"{BLUE}:1"})
        blue_price = ITEMS_CATALOG[BLUE].value
        yellow_price = ITEMS_CATALOG[YELLOW].value
        bought, _ = await service.buy_item(OTHER, LILITH, 1, 1, item_id=BLUE, unit_price=blue_price)
        sold, _ = await service.sell_item(OTHER, LILITH, LAST_SLOT, 1)
        require(bought and sold, "El segundo jugador sustituyó la última poción")

        async def reject(item_id: int, price: int) -> None:
            before = await client.hgetall(skills)
            result = await service.buy_item(BUYER, LILITH, 1, 1, item_id=item_id, unit_price=price)
            require(result == (False, OFFER_CHANGED), "Oferta obsoleta rechazada")
            require(await player.get_gold(BUYER) == WALLET, "Sin débito de oro")
            require(not await inventory.get_inventory_slots(BUYER), "Sin entrega de objetos")
            require(await client.hgetall(skills) == before, "Sin experiencia de comercio")
            require(await client.hget(stock, "slot_1") == f"{YELLOW}:1", "Stock intacto")

        await reject(BLUE, blue_price)
        await client.hset(skills, "level:comerciar", "50")
        await reject(YELLOW, yellow_price)
        new_price = commerce_price(yellow_price, 50, "buy")
        confirmed, _ = await service.buy_item(
            BUYER, LILITH, 1, 1, item_id=YELLOW, unit_price=new_price
        )
        require(confirmed, "Se puede aceptar la nueva oferta")
        require(await player.get_gold(BUYER) == WALLET - new_price, "Un único cobro actualizado")
        require(await inventory.get_slot(BUYER, 1) == (YELLOW, 1), "Objeto confirmado y entregado")
        require(not await client.hget(stock, "slot_1"), "Se agotó la única unidad")
    finally:
        await client.disconnect()


def main() -> None:
    """Reinicia únicamente su Redis propio y compara todos los recursos después del replay."""
    identities = operation_id(), operation_id(), operation_id()
    with RedisSandbox() as sandbox:
        asyncio.run(asyncio.wait_for(replaced_offer(settings(sandbox)), 30))
        before = asyncio.run(
            asyncio.wait_for(scenario(settings(sandbox), identities, seed=True), 60)
        )
        docker("kill", "--signal", "KILL", sandbox.name)
        docker("start", sandbox.name)
        with sandbox.client():
            pass
        after = asyncio.run(
            asyncio.wait_for(scenario(settings(sandbox), identities, seed=False), 45)
        )
        require(
            after == before, "Reintentos tras caída conservan exactamente stock, oro e inventarios"
        )
    print(
        json.dumps(
            {
                "last_unit_race": True,
                "replaced_item_rejected": True,
                "changed_price_reconfirmed": True,
                "odd_sale_price": True,
                "atomic_stock_gold_inventory": True,
                "sigkill_recovery": True,
                "identified_retry_once": True,
                "production_data_used": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

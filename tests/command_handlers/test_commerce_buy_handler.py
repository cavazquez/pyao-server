"""Tests para CommerceBuyCommandHandler."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.command_handlers.commerce_buy_handler import CommerceBuyCommandHandler
from src.commands.commerce_buy_command import CommerceBuyCommand
from src.commands.walk_command import WalkCommand


@pytest.fixture
def mock_commerce_service() -> MagicMock:
    """Mock de CommerceService."""
    service = MagicMock()
    service.notify_merchant = AsyncMock()
    service.buy_item = AsyncMock(return_value=(True, "Compra exitosa"))
    return service


@pytest.fixture
def mock_player_repo() -> MagicMock:
    """Mock de PlayerRepository."""
    repo = MagicMock()
    repo.get_gold = AsyncMock(return_value=1000)
    return repo


@pytest.fixture
def mock_inventory_repo() -> MagicMock:
    """Mock de InventoryRepository."""
    repo = MagicMock()
    repo.MAX_SLOTS = 30
    repo.get_slot = AsyncMock(return_value=None)
    repo.get_inventory = AsyncMock(return_value={})
    repo.redis_client = MagicMock()
    repo.redis_client.hgetall = AsyncMock(return_value={})
    return repo


@pytest.fixture
def mock_redis_client() -> MagicMock:
    """Mock de RedisClient."""
    client = MagicMock()
    client.get_active_merchant = AsyncMock(return_value=123)
    return client


@pytest.fixture
def mock_message_sender() -> MagicMock:
    """Mock de MessageSender."""
    sender = MagicMock()
    sender.connection.capabilities.enabled = 0
    sender.send_update_user_stats_from_repo = AsyncMock()
    sender.send_console_msg = AsyncMock()
    sender.send_update_gold = AsyncMock()
    sender.send_change_inventory_slot = AsyncMock()
    return sender


@pytest.mark.asyncio
async def test_handle_buy_success(
    mock_commerce_service: MagicMock,
    mock_player_repo: MagicMock,
    mock_inventory_repo: MagicMock,
    mock_redis_client: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Test compra exitosa."""
    handler = CommerceBuyCommandHandler(
        commerce_service=mock_commerce_service,
        player_repo=mock_player_repo,
        inventory_repo=mock_inventory_repo,
        redis_client=mock_redis_client,
        message_sender=mock_message_sender,
    )

    command = CommerceBuyCommand(user_id=1, slot=1, quantity=1, item_id=37, unit_price=25)
    result = await handler.handle(command)

    assert result.success is True
    assert result.data is not None
    assert result.data["npc_id"] == 123
    mock_commerce_service.buy_item.assert_called_once_with(
        1, 123, 1, 1, item_id=37, unit_price=25, operation_id=command.operation_id
    )


@pytest.mark.asyncio
async def test_handle_buy_no_merchant(
    mock_commerce_service: MagicMock,
    mock_player_repo: MagicMock,
    mock_inventory_repo: MagicMock,
    mock_redis_client: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Test compra sin mercader activo."""
    mock_redis_client.get_active_merchant = AsyncMock(return_value=None)

    handler = CommerceBuyCommandHandler(
        commerce_service=mock_commerce_service,
        player_repo=mock_player_repo,
        inventory_repo=mock_inventory_repo,
        redis_client=mock_redis_client,
        message_sender=mock_message_sender,
    )

    command = CommerceBuyCommand(user_id=1, slot=1, quantity=1, item_id=37, unit_price=25)
    result = await handler.handle(command)

    assert result.success is False
    assert result.error_message is not None
    assert "comercio" in result.error_message.lower()
    mock_commerce_service.buy_item.assert_not_called()


@pytest.mark.asyncio
async def test_handle_buy_failure(
    mock_commerce_service: MagicMock,
    mock_player_repo: MagicMock,
    mock_inventory_repo: MagicMock,
    mock_redis_client: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Test compra fallida."""
    mock_commerce_service.buy_item = AsyncMock(return_value=(False, "Oro insuficiente"))

    handler = CommerceBuyCommandHandler(
        commerce_service=mock_commerce_service,
        player_repo=mock_player_repo,
        inventory_repo=mock_inventory_repo,
        redis_client=mock_redis_client,
        message_sender=mock_message_sender,
    )

    command = CommerceBuyCommand(user_id=1, slot=1, quantity=1, item_id=37, unit_price=25)
    result = await handler.handle(command)

    assert result.success is False
    assert result.error_message is not None
    assert "insuficiente" in result.error_message
    mock_commerce_service.notify_merchant.assert_awaited_once_with(mock_message_sender, 123, 1)
    mock_message_sender.send_update_gold.assert_not_awaited()


@pytest.mark.asyncio
async def test_handle_invalid_command(
    mock_commerce_service: MagicMock,
    mock_player_repo: MagicMock,
    mock_inventory_repo: MagicMock,
    mock_redis_client: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Test con comando inválido."""
    handler = CommerceBuyCommandHandler(
        commerce_service=mock_commerce_service,
        player_repo=mock_player_repo,
        inventory_repo=mock_inventory_repo,
        redis_client=mock_redis_client,
        message_sender=mock_message_sender,
    )

    invalid_command = WalkCommand(user_id=1, heading=2)
    result = await handler.handle(invalid_command)

    assert result.success is False

"""Tests para MeditateCommandHandler."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.command_handlers.meditate_handler import MeditateCommandHandler
from src.commands.meditate_command import MeditateCommand
from src.commands.walk_command import WalkCommand


@pytest.fixture
def mock_player_repo() -> MagicMock:
    """Mock de PlayerRepository."""
    repo = MagicMock()
    repo.get_stats = AsyncMock(return_value={"min_hp": 100})
    repo.is_meditating = AsyncMock(return_value=False)
    repo.set_meditating = AsyncMock()
    return repo


@pytest.fixture
def mock_message_sender() -> MagicMock:
    """Mock de MessageSender."""
    sender = MagicMock()
    sender.send_console_msg = AsyncMock()
    sender.sync_meditation = AsyncMock(return_value=True)
    return sender


@pytest.mark.asyncio
async def test_handle_start_meditation(
    mock_player_repo: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Test iniciar meditación."""
    handler = MeditateCommandHandler(
        player_repo=mock_player_repo,
        message_sender=mock_message_sender,
    )

    command = MeditateCommand(user_id=1)
    result = await handler.handle(command)

    assert result.success is True
    assert result.data is not None
    assert result.data["is_meditating"] is True
    mock_player_repo.set_meditating.assert_called_once_with(1, True)
    mock_message_sender.sync_meditation.assert_awaited_once_with(1, mock_player_repo)


@pytest.mark.asyncio
async def test_handle_stop_meditation(
    mock_player_repo: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Test detener meditación."""
    mock_player_repo.is_meditating = AsyncMock(return_value=True)
    mock_message_sender.sync_meditation.return_value = False

    handler = MeditateCommandHandler(
        player_repo=mock_player_repo,
        message_sender=mock_message_sender,
    )

    command = MeditateCommand(user_id=1)
    result = await handler.handle(command)

    assert result.success is True
    assert result.data is not None
    assert result.data["is_meditating"] is False
    mock_player_repo.set_meditating.assert_called_once_with(1, False)
    mock_message_sender.sync_meditation.assert_awaited_once_with(1, mock_player_repo)


@pytest.mark.asyncio
async def test_handle_session_changed(
    mock_player_repo: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Una sesión ajena no recibe el anuncio del personaje anterior."""
    mock_message_sender.sync_meditation.return_value = None
    handler = MeditateCommandHandler(mock_player_repo, mock_message_sender)
    result = await handler.handle(MeditateCommand(user_id=1))
    assert not result.success
    mock_message_sender.send_console_msg.assert_not_awaited()


@pytest.mark.asyncio
async def test_handle_invalid_command(
    mock_player_repo: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Test con comando inválido."""
    handler = MeditateCommandHandler(
        player_repo=mock_player_repo,
        message_sender=mock_message_sender,
    )

    invalid_command = WalkCommand(user_id=1, heading=2)
    result = await handler.handle(invalid_command)

    assert result.success is False


@pytest.mark.asyncio
async def test_handle_error_handling(
    mock_player_repo: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """Test manejo de errores."""
    mock_player_repo.is_meditating = AsyncMock(side_effect=Exception("Error"))

    handler = MeditateCommandHandler(
        player_repo=mock_player_repo,
        message_sender=mock_message_sender,
    )

    command = MeditateCommand(user_id=1)
    result = await handler.handle(command)

    assert result.success is False
    assert result.error_message is not None
    assert "error" in result.error_message.lower()


@pytest.mark.asyncio
async def test_no_meditation_packets_when_redis_write_fails(
    mock_player_repo: MagicMock,
    mock_message_sender: MagicMock,
) -> None:
    """No se anuncia una transición que Redis no confirmó."""
    mock_player_repo.set_meditating.side_effect = ConnectionError("sin conexión")
    handler = MeditateCommandHandler(mock_player_repo, mock_message_sender)
    result = await handler.handle(MeditateCommand(user_id=1))
    assert not result.success
    mock_message_sender.sync_meditation.assert_not_awaited()
    mock_message_sender.send_console_msg.assert_not_awaited()

"""Tests for ClanService operations."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.game.map_manager import MapManager
from src.models.clan import MIN_LEVEL_TO_CREATE, Clan, ClanMember, ClanRank
from src.repositories.clan_repository import ClanRepository
from src.services.clan_service import ClanService


def _map_manager(mock_senders: dict[int, MagicMock] | None = None) -> MagicMock:
    """Simula sólo los jugadores del mapa utilizados en cada prueba."""
    manager = MagicMock(spec=MapManager)
    manager.get_player_message_sender.side_effect = (mock_senders or {}).get
    usernames = {"Member": 2, "Target": 3, "Officer": 4, "ViceLeader": 5}
    manager.find_player_by_username.side_effect = usernames.get
    return manager


@pytest.mark.asyncio
async def test_leader_survives_membership_changes(redis_client):
    """Recargar y modificar la lista de miembros conserva la ficha entera del líder."""
    repo = ClanRepository(redis_client)
    clan = Clan(clan_id=7, name="Prueba", leader_id=3, leader_username="Lider")
    leader = clan.members[3]
    leader.level, leader.contribution, leader.is_online = 50, 345, False
    await repo.save_clan(clan)
    current = await repo.get_clan(7)
    assert current
    assert current.members[3] == leader
    current.members[4] = ClanMember(user_id=4, username="Otro", level=10)
    await repo.save_clan(current)
    saved = await repo.get_clan(7)
    assert saved
    assert saved.members == current.members
    assert saved.members[3] == leader


@pytest.mark.asyncio
async def test_leave_clan_clears_redis_entries(redis_client):
    """Ensure leaving a clan removes membership data from Redis."""
    clan_repo = ClanRepository(redis_client)
    await clan_repo.initialize()

    clan = Clan(clan_id=1, name="TestClan", leader_id=1, leader_username="Leader")
    clan.members[1].level = 20
    clan.add_member(ClanMember(user_id=2, username="Member", level=15, rank=ClanRank.MEMBER))

    await clan_repo.save_clan(clan)

    clan_service = ClanService(
        clan_repository=clan_repo,
        player_repository=MagicMock(),
        message_sender=MagicMock(),
        broadcast_service=None,
        map_manager=_map_manager(),
    )

    success, _ = await clan_service.leave_clan(user_id=2)
    assert success

    assert await redis_client.redis.get("user:2:clan") is None
    assert await redis_client.redis.hget("clan:1:members", "2") is None


@pytest.mark.asyncio
async def test_kick_member_clears_redis_entries(redis_client):
    """Ensure kicking a clan member removes their data from Redis."""
    clan_repo = ClanRepository(redis_client)
    await clan_repo.initialize()

    clan = Clan(clan_id=2, name="KickClan", leader_id=1, leader_username="Leader")
    clan.members[1].level = 25
    clan.add_member(ClanMember(user_id=3, username="Target", level=18, rank=ClanRank.MEMBER))

    await clan_repo.save_clan(clan)

    clan_service = ClanService(
        clan_repository=clan_repo,
        player_repository=MagicMock(),
        message_sender=MagicMock(),
        broadcast_service=None,
        map_manager=_map_manager(),
    )

    success, _ = await clan_service.kick_member(kicker_id=1, target_username="Target")
    assert success

    assert await redis_client.redis.get("user:3:clan") is None
    assert await redis_client.redis.hget("clan:2:members", "3") is None


@pytest.fixture
def mock_player_repo() -> MagicMock:
    """Create a mock PlayerRepository."""
    repo = MagicMock()
    repo.redis.get = AsyncMock(return_value=None)
    repo.redis.hgetall = AsyncMock(return_value={"level:liderazgo": "90"})
    repo.get_level = AsyncMock(return_value=20)
    repo.get_stats = AsyncMock(return_value={"level": 20})
    repo.is_alive = AsyncMock(return_value=True)
    repo.get_position = AsyncMock(return_value={"map": 1, "x": 50, "y": 50})
    return repo


@pytest.fixture
def mock_message_sender() -> MagicMock:
    """Create a mock MessageSender."""
    sender = MagicMock()
    sender.send_console_msg = AsyncMock()
    return sender


@pytest.fixture
def clan_service(redis_client, mock_player_repo, mock_message_sender) -> ClanService:
    """Create a ClanService with mocked dependencies."""
    clan_repo = ClanRepository(redis_client)
    return ClanService(
        clan_repository=clan_repo,
        player_repository=mock_player_repo,
        message_sender=mock_message_sender,
        broadcast_service=None,
        map_manager=_map_manager(),
    )


@pytest.mark.asyncio
async def test_create_clan_success(clan_service: ClanService):
    """Test successful clan creation."""
    await clan_service.clan_repo.initialize()

    clan, message = await clan_service.create_clan(
        user_id=1, clan_name="TestClan", description="Test description", username="Leader"
    )

    assert clan is not None
    assert clan.name == "TestClan"
    assert clan.leader_id == 1
    assert "creado" in message.lower()

    # Verify clan is saved in Redis
    saved_clan = await clan_service.clan_repo.get_clan(clan.clan_id)
    assert saved_clan is not None
    assert saved_clan.name == "TestClan"


@pytest.mark.asyncio
async def test_create_clan_duplicate_name(clan_service: ClanService):
    """Test that duplicate clan names are rejected."""
    await clan_service.clan_repo.initialize()

    # Create first clan
    await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader1")

    # Try to create another with same name
    clan, message = await clan_service.create_clan(
        user_id=2, clan_name="TestClan", username="Leader2"
    )

    assert clan is None
    assert "ya existe" in message.lower()


@pytest.mark.asyncio
async def test_create_clan_insufficient_level(clan_service: ClanService):
    """Test that users below minimum level cannot create clans."""
    await clan_service.clan_repo.initialize()

    # Mock low level
    clan_service.player_repo.get_level = AsyncMock(return_value=MIN_LEVEL_TO_CREATE - 1)

    can_create, error_msg = await clan_service.can_create_clan(user_id=1, clan_name="TestClan")

    assert not can_create
    assert "nivel" in error_msg.lower()


@pytest.mark.asyncio
async def test_invite_to_clan_success(clan_service: ClanService):
    """Test successful clan invitation."""
    await clan_service.clan_repo.initialize()

    # Create clan
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None

    # Invite member
    message = await clan_service.invite_to_clan(inviter_id=1, target_username="Member")

    assert "invitado" in message.lower()

    # Verify invitation exists
    invitation = await clan_service.clan_repo.get_invitation(2)  # Member user_id
    assert invitation is not None
    assert invitation.clan_id == clan.clan_id


@pytest.mark.asyncio
async def test_accept_invitation_success(clan_service: ClanService):
    """Test successful invitation acceptance."""
    await clan_service.clan_repo.initialize()

    # Create clan and invite
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    await clan_service.invite_to_clan(inviter_id=1, target_username="Member")

    # Accept invitation
    accepted_clan, message = await clan_service.accept_invitation(user_id=2)

    assert accepted_clan is not None
    assert accepted_clan.clan_id == clan.clan_id
    assert "unido" in message.lower()

    # Verify member is in clan
    member = accepted_clan.get_member(2)
    assert member is not None
    assert member.rank == ClanRank.MEMBER


@pytest.mark.asyncio
async def test_reject_invitation_success(clan_service: ClanService):
    """Test successful invitation rejection."""
    await clan_service.clan_repo.initialize()

    # Create clan and invite
    await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    await clan_service.invite_to_clan(inviter_id=1, target_username="Member")

    # Reject invitation
    message = await clan_service.reject_invitation(user_id=2)

    assert "rechazado" in message.lower()

    # Verify invitation is deleted
    invitation = await clan_service.clan_repo.get_invitation(2)
    assert invitation is None


@pytest.mark.asyncio
async def test_promote_member_success(clan_service: ClanService):
    """Test successful member promotion."""
    await clan_service.clan_repo.initialize()

    # Create clan with members
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(ClanMember(user_id=2, username="Member", level=15, rank=ClanRank.MEMBER))
    clan.add_member(
        ClanMember(user_id=4, username="ViceLeader", level=20, rank=ClanRank.VICE_LEADER)
    )
    await clan_service.clan_repo.save_clan(clan)

    # Promote member (by vice leader)
    success, message = await clan_service.promote_member(promoter_id=4, target_username="Member")

    assert success
    assert "promovido" in message.lower()

    # Verify rank was updated
    updated_clan = await clan_service.clan_repo.get_clan(clan.clan_id)
    assert updated_clan is not None
    member = updated_clan.get_member(2)
    assert member is not None
    assert member.rank == ClanRank.OFFICER


@pytest.mark.asyncio
async def test_demote_member_success(clan_service: ClanService):
    """Test successful member demotion."""
    await clan_service.clan_repo.initialize()

    # Create clan with officer
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(ClanMember(user_id=2, username="Officer", level=15, rank=ClanRank.OFFICER))
    clan.add_member(
        ClanMember(user_id=4, username="ViceLeader", level=20, rank=ClanRank.VICE_LEADER)
    )
    await clan_service.clan_repo.save_clan(clan)

    # Demote officer (by vice leader)
    success, message = await clan_service.demote_member(demoter_id=4, target_username="Officer")

    assert success
    assert "degradado" in message.lower()

    # Verify rank was updated
    updated_clan = await clan_service.clan_repo.get_clan(clan.clan_id)
    assert updated_clan is not None
    member = updated_clan.get_member(2)
    assert member is not None
    assert member.rank == ClanRank.MEMBER


@pytest.mark.asyncio
async def test_transfer_leadership_success(clan_service: ClanService):
    """Test successful leadership transfer."""
    await clan_service.clan_repo.initialize()

    # Create clan with member
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(ClanMember(user_id=2, username="Member", level=15, rank=ClanRank.MEMBER))
    await clan_service.clan_repo.save_clan(clan)

    # Transfer leadership
    success, message = await clan_service.transfer_leadership(
        leader_id=1, new_leader_username="Member"
    )

    assert success
    assert "transferido" in message.lower()

    # Verify leadership was transferred
    updated_clan = await clan_service.clan_repo.get_clan(clan.clan_id)
    assert updated_clan is not None
    assert updated_clan.leader_id == 2
    leader, deputy = updated_clan.get_member(2), updated_clan.get_member(1)
    assert leader is not None
    assert leader.rank == ClanRank.LEADER
    assert deputy is not None
    assert deputy.rank == ClanRank.VICE_LEADER


# ========== Tests de Error y Validaciones ==========


@pytest.mark.asyncio
async def test_create_clan_empty_name(clan_service: ClanService):
    """Test that empty clan names are rejected."""
    await clan_service.clan_repo.initialize()

    can_create, error_msg = await clan_service.can_create_clan(user_id=1, clan_name="")

    assert not can_create
    assert "vacío" in error_msg.lower()


@pytest.mark.asyncio
async def test_create_clan_already_in_clan(clan_service: ClanService):
    """Test that users already in a clan cannot create another."""
    await clan_service.clan_repo.initialize()

    # Create first clan
    await clan_service.create_clan(user_id=1, clan_name="FirstClan", username="Leader")

    # Try to create another clan while still in first
    can_create, error_msg = await clan_service.can_create_clan(user_id=1, clan_name="SecondClan")

    assert not can_create
    assert "ya perteneces" in error_msg.lower()


@pytest.mark.asyncio
async def test_accept_invitation_no_pending(clan_service: ClanService):
    """Test accepting invitation when none exists."""
    await clan_service.clan_repo.initialize()

    clan, message = await clan_service.accept_invitation(user_id=2)

    assert clan is None
    assert "invitaciones" in message.lower()


@pytest.mark.asyncio
async def test_leave_clan_as_leader(clan_service: ClanService):
    """Test that leaders cannot leave without transferring leadership."""
    await clan_service.clan_repo.initialize()

    # Create clan
    await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")

    # Try to leave as leader
    success, message = await clan_service.leave_clan(user_id=1)

    assert not success
    assert "líder" in message.lower()
    assert "transfiere" in message.lower()


@pytest.mark.asyncio
async def test_kick_member_no_permission(clan_service: ClanService):
    """Test that members without permission cannot kick."""
    await clan_service.clan_repo.initialize()

    # Create clan with members
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(ClanMember(user_id=2, username="Member1", level=15, rank=ClanRank.MEMBER))
    clan.add_member(ClanMember(user_id=3, username="Member2", level=15, rank=ClanRank.MEMBER))
    await clan_service.clan_repo.save_clan(clan)

    # Try to kick as regular member
    success, message = await clan_service.kick_member(kicker_id=2, target_username="Member2")

    assert not success
    assert "permiso" in message.lower()


@pytest.mark.asyncio
async def test_kick_leader(clan_service: ClanService):
    """Test that leader cannot be kicked."""
    await clan_service.clan_repo.initialize()

    # Create clan with vice leader
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(
        ClanMember(user_id=2, username="ViceLeader", level=20, rank=ClanRank.VICE_LEADER)
    )
    await clan_service.clan_repo.save_clan(clan)

    # Try to kick leader
    success, message = await clan_service.kick_member(kicker_id=2, target_username="Leader")

    assert not success
    assert "líder" in message.lower()


@pytest.mark.asyncio
async def test_promote_member_no_permission(clan_service: ClanService):
    """Test that members without permission cannot promote."""
    await clan_service.clan_repo.initialize()

    # Create clan with members
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(ClanMember(user_id=2, username="Member1", level=15, rank=ClanRank.MEMBER))
    clan.add_member(ClanMember(user_id=3, username="Member2", level=15, rank=ClanRank.MEMBER))
    await clan_service.clan_repo.save_clan(clan)

    # Try to promote as regular member
    success, message = await clan_service.promote_member(promoter_id=2, target_username="Member2")

    assert not success
    assert "permiso" in message.lower()


@pytest.mark.asyncio
async def test_transfer_leadership_not_leader(clan_service: ClanService):
    """Test that only leader can transfer leadership."""
    await clan_service.clan_repo.initialize()

    # Create clan with members
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(
        ClanMember(user_id=2, username="ViceLeader", level=20, rank=ClanRank.VICE_LEADER)
    )
    await clan_service.clan_repo.save_clan(clan)

    # Try to transfer as vice leader
    success, message = await clan_service.transfer_leadership(
        leader_id=2, new_leader_username="Leader"
    )

    assert not success
    assert "líder" in message.lower()


# ========== Tests de Notificaciones ==========


@pytest.mark.asyncio
async def test_accept_invitation_notifies_members(redis_client, mock_player_repo):
    """Test that accepting invitation notifies all clan members."""
    # Create mock message senders
    leader_sender = MagicMock()
    leader_sender.send_console_msg = AsyncMock()
    new_member_sender = MagicMock()
    new_member_sender.send_console_msg = AsyncMock()

    mock_map_manager = _map_manager(mock_senders={1: leader_sender, 2: new_member_sender})

    clan_service = ClanService(
        clan_repository=ClanRepository(redis_client),
        player_repository=mock_player_repo,
        message_sender=MagicMock(),
        broadcast_service=None,
        map_manager=mock_map_manager,
    )

    await clan_service.clan_repo.initialize()

    # Create clan and invite
    await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    await clan_service.invite_to_clan(inviter_id=1, target_username="Member")

    # Accept invitation
    accepted_clan, _ = await clan_service.accept_invitation(user_id=2)

    assert accepted_clan is not None

    # Verify new member was notified (may receive multiple calls - invitation and acceptance)
    assert new_member_sender.send_console_msg.call_count >= 1
    # Find the "unido" message
    calls = new_member_sender.send_console_msg.call_args_list
    unido_call = next((c for c in calls if "unido" in c[0][0].lower()), None)
    assert unido_call is not None
    assert unido_call[1]["font_color"] == 7

    # Verify leader was notified
    leader_sender.send_console_msg.assert_called_once()
    call_args = leader_sender.send_console_msg.call_args
    assert "se ha unido" in call_args[0][0].lower()
    assert call_args[1]["font_color"] == 7


@pytest.mark.asyncio
async def test_promote_member_notifies_all(redis_client, mock_player_repo):
    """Test that promoting a member notifies all clan members."""
    # Create mock message senders
    promoter_sender = MagicMock()
    promoter_sender.send_console_msg = AsyncMock()
    promoted_sender = MagicMock()
    promoted_sender.send_console_msg = AsyncMock()
    other_member_sender = MagicMock()
    other_member_sender.send_console_msg = AsyncMock()

    mock_map_manager = _map_manager(
        mock_senders={1: promoter_sender, 2: promoted_sender, 3: other_member_sender}
    )

    clan_service = ClanService(
        clan_repository=ClanRepository(redis_client),
        player_repository=mock_player_repo,
        message_sender=MagicMock(),
        broadcast_service=None,
        map_manager=mock_map_manager,
    )

    await clan_service.clan_repo.initialize()

    # Create clan with members
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(ClanMember(user_id=2, username="Member", level=15, rank=ClanRank.MEMBER))
    clan.add_member(ClanMember(user_id=3, username="Other", level=15, rank=ClanRank.MEMBER))
    await clan_service.clan_repo.save_clan(clan)

    # Promote member
    success, _ = await clan_service.promote_member(promoter_id=1, target_username="Member")

    assert success

    # Verify promoted member was notified
    promoted_sender.send_console_msg.assert_called_once()
    call_args = promoted_sender.send_console_msg.call_args
    assert "promovido" in call_args[0][0].lower()
    assert call_args[1]["font_color"] == 7

    # Verify promoter was notified
    promoter_sender.send_console_msg.assert_called_once()
    call_args = promoter_sender.send_console_msg.call_args
    assert "promovido" in call_args[0][0].lower()
    assert call_args[1]["font_color"] == 7

    # Verify other member was notified
    other_member_sender.send_console_msg.assert_called_once()
    call_args = other_member_sender.send_console_msg.call_args
    assert "promovido" in call_args[0][0].lower()
    assert call_args[1]["font_color"] == 7


@pytest.mark.asyncio
async def test_transfer_leadership_notifies_all(redis_client, mock_player_repo):
    """Test that transferring leadership notifies all clan members."""
    # Create mock message senders
    old_leader_sender = MagicMock()
    old_leader_sender.send_console_msg = AsyncMock()
    new_leader_sender = MagicMock()
    new_leader_sender.send_console_msg = AsyncMock()
    other_member_sender = MagicMock()
    other_member_sender.send_console_msg = AsyncMock()

    mock_map_manager = _map_manager(
        mock_senders={1: old_leader_sender, 2: new_leader_sender, 3: other_member_sender}
    )

    clan_service = ClanService(
        clan_repository=ClanRepository(redis_client),
        player_repository=mock_player_repo,
        message_sender=MagicMock(),
        broadcast_service=None,
        map_manager=mock_map_manager,
    )

    await clan_service.clan_repo.initialize()

    # Create clan with members
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Leader")
    assert clan is not None
    clan.add_member(ClanMember(user_id=2, username="Member", level=15, rank=ClanRank.MEMBER))
    clan.add_member(ClanMember(user_id=3, username="Other", level=15, rank=ClanRank.MEMBER))
    await clan_service.clan_repo.save_clan(clan)

    # Transfer leadership
    success, _ = await clan_service.transfer_leadership(leader_id=1, new_leader_username="Member")

    assert success

    # Verify old leader was notified
    old_leader_sender.send_console_msg.assert_called_once()
    call_args = old_leader_sender.send_console_msg.call_args
    assert "transferido" in call_args[0][0].lower()
    assert call_args[1]["font_color"] == 7

    # Verify new leader was notified
    new_leader_sender.send_console_msg.assert_called_once()
    call_args = new_leader_sender.send_console_msg.call_args
    assert "nombrado líder" in call_args[0][0].lower()
    assert call_args[1]["font_color"] == 7

    # Verify other member was notified
    other_member_sender.send_console_msg.assert_called_once()
    call_args = other_member_sender.send_console_msg.call_args
    assert "transferido" in call_args[0][0].lower()
    assert call_args[1]["font_color"] == 7


@pytest.mark.asyncio
async def test_send_clan_message(redis_client, mock_player_repo):
    """Test sending a message to all clan members."""
    # Create mock message senders
    sender_sender = MagicMock()
    sender_sender.send_console_msg = AsyncMock()
    member1_sender = MagicMock()
    member1_sender.send_console_msg = AsyncMock()
    member2_sender = MagicMock()
    member2_sender.send_console_msg = AsyncMock()

    mock_map_manager = _map_manager(
        mock_senders={1: sender_sender, 2: member1_sender, 3: member2_sender}
    )

    clan_service = ClanService(
        clan_repository=ClanRepository(redis_client),
        player_repository=mock_player_repo,
        message_sender=MagicMock(),
        broadcast_service=None,
        map_manager=mock_map_manager,
    )

    await clan_service.clan_repo.initialize()

    # Create clan with members
    clan, _ = await clan_service.create_clan(user_id=1, clan_name="TestClan", username="Sender")
    assert clan is not None
    clan.add_member(ClanMember(user_id=2, username="Member1", level=15, rank=ClanRank.MEMBER))
    clan.add_member(ClanMember(user_id=3, username="Member2", level=15, rank=ClanRank.MEMBER))
    await clan_service.clan_repo.save_clan(clan)

    # Send message
    error_msg = await clan_service.send_clan_message(sender_id=1, message="Hello clan!")

    assert not error_msg

    # Verify all members received the message (including sender)
    assert sender_sender.send_console_msg.call_count == 1
    assert member1_sender.send_console_msg.call_count == 1
    assert member2_sender.send_console_msg.call_count == 1

    # Verify message format
    call_args = member1_sender.send_console_msg.call_args
    assert "[Clan]" in call_args[0][0]
    assert "Sender" in call_args[0][0]
    assert "Hello clan!" in call_args[0][0]
    assert call_args[1]["font_color"] == 7


@pytest.mark.asyncio
async def test_send_clan_message_not_in_clan(clan_service: ClanService):
    """Test sending clan message when not in a clan."""
    await clan_service.clan_repo.initialize()

    error_msg = await clan_service.send_clan_message(sender_id=1, message="Hello!")

    assert error_msg
    assert "perteneces" in error_msg.lower()

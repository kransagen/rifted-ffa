from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.minecraft import MinecraftProfile, offline_uuid
from rifted.services.linking import LinkError, LinkingService

UUID = "069a79f4-44e9-4726-a5be-fca90e38aaf5"
FUTURE = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
PAST = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()


def make_service() -> LinkingService:
    config = SimpleNamespace(link_code_ttl_seconds=900, mc_online_mode=True)
    db = AsyncMock()
    db.select.return_value = []
    minecraft = AsyncMock()
    minecraft.lookup_player.return_value = MinecraftProfile(uuid=UUID, name="Notch")
    return LinkingService(config, db, minecraft)


@pytest.mark.asyncio
async def test_start_creates_code_and_removes_old_codes():
    service = make_service()
    service.db.select_one.return_value = None
    service.db.delete.return_value = []
    service.db.insert.return_value = [{"code": "ABCDEF"}]

    pending = await service.start(123, "Notch")

    assert pending.profile.uuid == UUID
    assert pending.code
    assert len(pending.code) == 6
    service.minecraft.lookup_player.assert_awaited_once_with("Notch")
    service.db.delete.assert_awaited_once_with("link_codes", {"discord_id": "eq.123"})
    inserted = service.db.insert.await_args.args[1]
    assert inserted["discord_id"] == "123"
    assert inserted["minecraft_uuid"] == UUID


@pytest.mark.asyncio
async def test_confirm_links_account_and_consumes_code():
    service = make_service()
    code_row = {
        "code": "ABC123",
        "discord_id": "42",
        "minecraft_uuid": UUID,
        "minecraft_name": "Notch",
        "expires_at": FUTURE,
        "consumed": False,
    }
    service.db.select_one.side_effect = [code_row, None, None]
    link_row = {
        "id": "link-id",
        "discord_id": "42",
        "minecraft_uuid": UUID,
        "minecraft_name": "Notch",
    }
    service.db.insert.return_value = [link_row]

    linked = await service.confirm("abc123", UUID, "Notch")

    assert linked == link_row
    service.db.delete.assert_awaited_with("link_codes", {"code": "eq.ABC123"})


@pytest.mark.asyncio
async def test_confirm_rejects_expired_code():
    service = make_service()
    service.db.select_one.return_value = {
        "code": "ABC123",
        "discord_id": "42",
        "minecraft_uuid": UUID,
        "minecraft_name": "Notch",
        "expires_at": PAST,
        "consumed": False,
    }
    with pytest.raises(LinkError):
        await service.confirm("ABC123", UUID, "Notch")
    service.db.delete.assert_awaited()


@pytest.mark.asyncio
async def test_confirm_rejects_code_for_another_uuid():
    service = make_service()
    service.db.select_one.return_value = {
        "code": "ABC123",
        "discord_id": "42",
        "minecraft_uuid": "11111111-1111-1111-1111-111111111111",
        "minecraft_name": "Someone",
        "expires_at": FUTURE,
        "consumed": False,
    }
    with pytest.raises(LinkError):
        await service.confirm("ABC123", UUID, "Notch")
    service.db.insert.assert_not_awaited()


@pytest.mark.asyncio
async def test_start_refuses_when_already_linked():
    service = make_service()
    service.db.select_one.return_value = {"minecraft_name": "Notch"}
    with pytest.raises(LinkError):
        await service.start(123, "Notch")
    service.minecraft.lookup_player.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirm_offline_mode_accepts_case_insensitive_name():
    service = make_service()
    service.config.mc_online_mode = False
    code_row = {
        "code": "ABC123",
        "discord_id": "42",
        "minecraft_uuid": offline_uuid("Notch"),
        "minecraft_name": "Notch",
        "expires_at": FUTURE,
        "consumed": False,
    }
    service.db.select_one.side_effect = [code_row, None, None]
    link_row = {
        "id": "link-id",
        "discord_id": "42",
        "minecraft_uuid": offline_uuid("notch"),
        "minecraft_name": "notch",
    }
    service.db.insert.return_value = [link_row]

    linked = await service.confirm("abc123", offline_uuid("notch"), "notch")

    assert linked == link_row
    inserted = service.db.insert.await_args.args[1]
    assert inserted["minecraft_uuid"] == offline_uuid("notch")
    assert inserted["minecraft_name"] == "notch"


@pytest.mark.asyncio
async def test_confirm_offline_mode_rejects_another_name():
    service = make_service()
    service.config.mc_online_mode = False
    service.db.select_one.return_value = {
        "code": "ABC123",
        "discord_id": "42",
        "minecraft_uuid": offline_uuid("Notch"),
        "minecraft_name": "Notch",
        "expires_at": FUTURE,
        "consumed": False,
    }
    with pytest.raises(LinkError) as excinfo:
        await service.confirm("ABC123", offline_uuid("Other"), "Other")
    assert "Notch" in str(excinfo.value)
    assert "Other" in str(excinfo.value)
    service.db.insert.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirm_offline_mode_trusts_server_uuid_for_floodgate_or_proxy():
    service = make_service()
    service.config.mc_online_mode = False
    floodgate_uuid = "00000000-0000-3000-8000-000000000001"
    code_row = {
        "code": "ABC123",
        "discord_id": "42",
        "minecraft_uuid": offline_uuid("Notch"),
        "minecraft_name": "Notch",
        "expires_at": FUTURE,
        "consumed": False,
    }
    service.db.select_one.side_effect = [code_row, None, None]
    link_row = {
        "id": "link-id",
        "discord_id": "42",
        "minecraft_uuid": floodgate_uuid,
        "minecraft_name": "Notch",
    }
    service.db.insert.return_value = [link_row]

    linked = await service.confirm("ABC123", floodgate_uuid, "Notch")

    assert linked == link_row
    inserted = service.db.insert.await_args.args[1]
    assert inserted["minecraft_uuid"] == floodgate_uuid
    assert inserted["minecraft_name"] == "Notch"


@pytest.mark.asyncio
async def test_confirm_online_mode_explains_offline_server_uuid():
    service = make_service()
    service.db.select_one.return_value = {
        "code": "ABC123",
        "discord_id": "42",
        "minecraft_uuid": UUID,
        "minecraft_name": "Notch",
        "expires_at": FUTURE,
        "consumed": False,
    }
    with pytest.raises(LinkError) as excinfo:
        await service.confirm("ABC123", offline_uuid("Notch"), "Notch")
    assert "MC_ONLINE_MODE=false" in str(excinfo.value)
    service.db.insert.assert_not_awaited()

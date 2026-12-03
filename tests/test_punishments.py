from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.services.punishments import (
    PunishmentError,
    PunishmentService,
    format_duration,
    parse_duration,
)


def make_service() -> PunishmentService:
    config = SimpleNamespace(
        rcon_enabled=False,
        rcon_password="",
        ban_role_id=None,
        default_ban_seconds=0,
        default_mute_seconds=3600,
        punishment_check_seconds=60,
        bot_name="RIFTED FFA",
    )
    db = AsyncMock()
    bot = SimpleNamespace()
    bot.linking = SimpleNamespace(
        get_link=AsyncMock(return_value=None),
        get_link_by_name=AsyncMock(return_value=None),
    )
    bot.guild = None
    bot.get_user = lambda _id: None
    bot.fetch_user = AsyncMock()
    return PunishmentService(config, db, bot, AsyncMock())


def test_parse_duration_units_and_permanent():
    assert parse_duration("30m") == 1800
    assert parse_duration("12h") == 43200
    assert parse_duration("7d") == 604800
    assert parse_duration("2w") == 1209600
    assert parse_duration("permanent") is None
    assert parse_duration("") is None
    assert parse_duration(None, default=3600) == 3600


def test_parse_duration_rejects_invalid_values():
    with pytest.raises(PunishmentError):
        parse_duration("soon")
    with pytest.raises(PunishmentError):
        parse_duration("-5m")


def test_format_duration():
    assert format_duration(None) == "Permanent"
    assert format_duration(3600) == "1h"
    assert format_duration(90000) == "1d 1h"


@pytest.mark.asyncio
async def test_create_mute_stores_expiry_and_links_account():
    service = make_service()
    service.bot.linking.get_link_by_name.return_value = {
        "discord_id": "42",
        "minecraft_uuid": "069a79f4-44e9-4726-a5be-fca90e38aaf5",
        "minecraft_name": "Notch",
    }
    service.db.select_one.return_value = None
    service.db.insert.return_value = [
        {
            "id": "punish-id",
            "type": "mute",
            "target_discord_id": "42",
            "target_mc_uuid": "069a79f4-44e9-4726-a5be-fca90e38aaf5",
            "target_mc_name": "Notch",
            "reason": "Spam",
            "active": True,
        }
    ]

    punishment = await service.create(
        type="mute",
        target_name="notch",
        reason="Spam",
        duration_seconds=3600,
        issued_by="Staff",
        issued_by_discord_id=1,
    )

    assert punishment["type"] == "mute"
    row = service.db.insert.await_args.args[1]
    assert row["target_mc_name"] == "Notch"
    assert row["target_discord_id"] == "42"
    expires = datetime.fromisoformat(row["expires_at"])
    assert expires > datetime.now(UTC) + timedelta(minutes=59)


@pytest.mark.asyncio
async def test_create_rejects_a_second_active_punishment():
    service = make_service()
    service.bot.linking.get_link_by_name.return_value = None
    service.db.select_one.return_value = {"id": "existing", "active": True}

    with pytest.raises(PunishmentError):
        await service.create(
            type="ban",
            target_name="Griefer",
            reason="Cheating",
            duration_seconds=None,
            issued_by="Staff",
        )
    service.db.insert.assert_not_awaited()


@pytest.mark.asyncio
async def test_expire_due_lifts_and_deactivates():
    service = make_service()
    service.db.select.return_value = [
        {
            "id": "punish-id",
            "type": "mute",
            "target_discord_id": None,
            "target_mc_name": "Notch",
            "expires_at": "2020-01-01T00:00:00+00:00",
            "active": True,
        }
    ]
    service.db.update.return_value = [
        {
            "id": "punish-id",
            "type": "mute",
            "target_discord_id": None,
            "target_mc_name": "Notch",
            "active": False,
        }
    ]

    expired = await service.expire_due()

    assert expired == 1
    params, patch = service.db.update.await_args.args[1], service.db.update.await_args.args[2]
    assert params["active"] == "eq.true"
    assert patch["lifted_by"] == "expiry"
    assert patch["active"] is False


@pytest.mark.asyncio
async def test_create_ban_uses_plugin_ban_command_with_expiry():
    service = make_service()
    service.config.rcon_enabled = True
    service.config.rcon_password = "secret"
    service.rcon.command.return_value = "ok"
    service.db.select_one.return_value = None
    expires = datetime.now(UTC) + timedelta(days=1)
    service.db.insert.return_value = [
        {
            "id": "ban-id",
            "type": "ban",
            "target_discord_id": None,
            "target_mc_name": "Notch",
            "reason": "Cheating",
            "expires_at": expires.isoformat(),
            "active": True,
        }
    ]

    await service.create(
        type="ban",
        target_name="Notch",
        reason="Cheating",
        duration_seconds=86400,
        issued_by="Staff",
    )

    commands = [call.args[0] for call in service.rcon.command.await_args_list]
    ban_command = next(command for command in commands if command.startswith("riftedban Notch "))
    expiry_millis, reason = ban_command.split(" ")[2:]
    assert int(expiry_millis) > 0
    assert reason == "Cheating"


@pytest.mark.asyncio
async def test_lift_ban_clears_plugin_cache_and_vanilla_ban():
    service = make_service()
    service.config.rcon_enabled = True
    service.config.rcon_password = "secret"
    service.rcon.command.return_value = "ok"
    service.db.select_one.return_value = {
        "id": "ban-id",
        "active": True,
        "type": "ban",
        "target_mc_name": "Notch",
    }
    service.db.update.return_value = [
        {
            "id": "ban-id",
            "active": False,
            "type": "ban",
            "target_mc_name": "Notch",
        }
    ]

    await service.lift(type="ban", target_name="Notch", lifted_by="Staff")

    commands = [call.args[0] for call in service.rcon.command.await_args_list]
    assert "riftedunban Notch" in commands
    assert "pardon Notch" in commands


@pytest.mark.asyncio
async def test_create_mute_uses_plugin_mute_command_with_expiry():
    service = make_service()
    service.config.rcon_enabled = True
    service.config.rcon_password = "secret"
    service.rcon.command.return_value = "ok"
    service.db.select_one.return_value = None
    expires = datetime.now(UTC) + timedelta(hours=1)
    service.db.insert.return_value = [
        {
            "id": "mute-id",
            "type": "mute",
            "target_discord_id": None,
            "target_mc_name": "Notch",
            "reason": "Spam",
            "expires_at": expires.isoformat(),
            "active": True,
        }
    ]

    await service.create(
        type="mute",
        target_name="Notch",
        reason="Spam",
        duration_seconds=3600,
        issued_by="Staff",
    )

    commands = [call.args[0] for call in service.rcon.command.await_args_list]
    mute_command = next(command for command in commands if command.startswith("riftedmute Notch "))
    expiry_millis, reason = mute_command.split(" ")[2:]
    assert int(expiry_millis) > 0
    assert reason == "Spam"


@pytest.mark.asyncio
async def test_lift_mute_clears_plugin_cache():
    service = make_service()
    service.config.rcon_enabled = True
    service.config.rcon_password = "secret"
    service.rcon.command.return_value = "ok"
    service.db.select_one.return_value = {
        "id": "mute-id",
        "active": True,
        "type": "mute",
        "target_mc_name": "Notch",
    }
    service.db.update.return_value = [
        {
            "id": "mute-id",
            "active": False,
            "type": "mute",
            "target_mc_name": "Notch",
        }
    ]

    await service.lift(type="mute", target_name="Notch", lifted_by="Staff")

    commands = [call.args[0] for call in service.rcon.command.await_args_list]
    assert "riftedunmute Notch" in commands


@pytest.mark.asyncio
async def test_create_rejects_invalid_username_before_database_and_rcon():
    service = make_service()
    service.config.rcon_enabled = True
    service.config.rcon_password = "secret"
    service.bot.linking.get_link_by_name.return_value = None

    with pytest.raises(PunishmentError, match="valid Minecraft username"):
        await service.create(
            type="ban",
            target_name="Evil Player",
            reason="Cheating",
            duration_seconds=None,
            issued_by="Staff",
        )

    service.db.insert.assert_not_awaited()
    service.rcon.command.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_accepts_valid_name_from_a_linked_account():
    service = make_service()
    service.config.rcon_enabled = True
    service.config.rcon_password = "secret"
    service.rcon.command.return_value = "ok"
    service.bot.linking.get_link_by_name.return_value = {
        "discord_id": "42",
        "minecraft_uuid": "069a79f4-44e9-4726-a5be-fca90e38aaf5",
        "minecraft_name": "Notch",
    }
    service.db.select_one.return_value = None
    service.db.insert.return_value = [
        {
            "id": "mute-id",
            "type": "mute",
            "target_discord_id": "42",
            "target_mc_uuid": "069a79f4-44e9-4726-a5be-fca90e38aaf5",
            "target_mc_name": "Notch",
            "reason": "Spam",
            "active": True,
        }
    ]

    await service.create(
        type="mute",
        target_name="Evil Player",
        reason="Spam",
        duration_seconds=3600,
        issued_by="Staff",
    )

    commands = [call.args[0] for call in service.rcon.command.await_args_list]
    assert any(command.startswith("riftedmute Notch ") for command in commands)
    assert all("Evil" not in command for command in commands)


@pytest.mark.parametrize(
    "bad_name",
    [
        "Evil Player",
        "Evil;op",
        "bad\nname",
        "../../etc/passwd",
        "a",
        "name!",
        "x" * 17,
    ],
)
@pytest.mark.asyncio
async def test_invalid_usernames_are_never_sent_to_rcon(bad_name):
    service = make_service()
    service.config.rcon_enabled = True
    service.config.rcon_password = "secret"

    await service._apply_mc_ban({"target_mc_name": bad_name}, "Cheating")
    await service._lift_mc_ban(bad_name)
    await service._apply_mc_mute({"target_mc_name": bad_name}, "Spam")
    await service._lift_mc_mute(bad_name)

    service.rcon.command.assert_not_awaited()


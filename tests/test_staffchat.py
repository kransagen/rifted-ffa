from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.services.staffchat import StaffChatService


def make_service(*, rcon_enabled: bool = True) -> StaffChatService:
    config = SimpleNamespace(
        rcon_enabled=rcon_enabled,
        mc_address="play.example.com",
        bot_name="RIFTED FFA",
    )
    bot = SimpleNamespace(rcon=SimpleNamespace(command=AsyncMock(return_value="ok")))
    return StaffChatService(config, bot)


@pytest.mark.asyncio
async def test_relay_to_game_strips_control_characters_and_newlines():
    service = make_service()

    sent = await service.relay_to_game(author="Bad\nName ", content="hello\x00\nworld\x07")

    assert sent is True
    command = service.bot.rcon.command.await_args.args[0]
    assert command.startswith("scmsg Bad_Name_ ")
    assert "hello" in command
    assert "world" in command
    assert "\x00" not in command
    assert "\n" not in command
    assert "\x07" not in command


@pytest.mark.asyncio
async def test_relay_to_game_truncates_long_messages():
    service = make_service()

    await service.relay_to_game(author="Staff", content="a" * 1000)

    command = service.bot.rcon.command.await_args.args[0]
    assert command == "scmsg Staff " + "a" * 400


@pytest.mark.asyncio
async def test_relay_to_game_sanitizes_the_author():
    service = make_service()

    await service.relay_to_game(author="", content="hi")

    command = service.bot.rcon.command.await_args.args[0]
    assert command == "scmsg Discord hi"


@pytest.mark.asyncio
async def test_relay_to_game_rejects_empty_content():
    service = make_service()

    sent = await service.relay_to_game(author="Staff", content="  \n\x00 ")

    assert sent is False
    service.bot.rcon.command.assert_not_awaited()


@pytest.mark.asyncio
async def test_relay_to_game_returns_false_when_rcon_is_disabled():
    service = make_service(rcon_enabled=False)

    sent = await service.relay_to_game(author="Staff", content="hello")

    assert sent is False
    service.bot.rcon.command.assert_not_awaited()

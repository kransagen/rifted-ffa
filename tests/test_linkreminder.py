from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.cogs import linkreminder
from rifted.cogs.linkreminder import LinkReminderCog


def make_cog():
    bot = SimpleNamespace(
        config=SimpleNamespace(
            bot_name="RIFTED FFA",
            mc_address="play.example.com",
            discord_invite="https://discord.gg/example",
            link_reminder_enabled=True,
            link_reminder_channel_id=123,
            link_reminder_seconds=3600,
            link_reminder_text="",
        ),
        stats=SimpleNamespace(get_state=AsyncMock(), set_state=AsyncMock()),
        get_channel=lambda _id: None,
        fetch_channel=AsyncMock(),
        wait_until_ready=AsyncMock(),
    )
    return LinkReminderCog(bot), bot


def test_build_embed_uses_plain_default_text():
    cog, _bot = make_cog()

    embed = cog.build_embed()

    assert embed.title == "Link your Minecraft account"
    assert "/link" in embed.description
    assert "/discord link <code>" in embed.description
    assert "reward" in embed.description
    assert "🔗" not in embed.description


def test_build_embed_supports_custom_text_and_invite_placeholder():
    cog, bot = make_cog()
    bot.config.link_reminder_text = "Join %invite%\\nSecond line"

    embed = cog.build_embed()

    assert embed.description == "Join https://discord.gg/example\nSecond line"


class FakeMessage:
    def __init__(self, message_id):
        self.id = message_id
        self.deleted = False

    async def delete(self):
        self.deleted = True


class FakeChannel:
    def __init__(self, previous=None):
        self.previous = previous
        self.sent = []

    async def send(self, embed):
        self.sent.append(embed)
        return SimpleNamespace(id=999)

    async def fetch_message(self, message_id):
        if self.previous is not None and int(message_id) == self.previous.id:
            return self.previous
        raise ValueError("unknown message")


@pytest.mark.asyncio
async def test_send_reminder_replaces_the_previous_message(monkeypatch):
    cog, bot = make_cog()
    monkeypatch.setattr(linkreminder.discord, "TextChannel", FakeChannel)
    previous = FakeMessage(111)
    channel = FakeChannel(previous=previous)
    bot.get_channel = lambda _id: channel
    bot.stats.get_state.return_value = {"message_id": "111"}

    await cog.send_reminder()

    assert previous.deleted is True
    assert len(channel.sent) == 1
    bot.stats.set_state.assert_awaited_once()
    assert bot.stats.set_state.await_args.args[0] == "link_reminder_message_id"
    assert bot.stats.set_state.await_args.args[1] == {"message_id": "999"}


@pytest.mark.asyncio
async def test_send_reminder_is_skipped_when_disabled(monkeypatch):
    cog, bot = make_cog()
    bot.config.link_reminder_enabled = False
    channel = FakeChannel()
    monkeypatch.setattr(linkreminder.discord, "TextChannel", FakeChannel)
    bot.get_channel = lambda _id: channel

    await cog.send_reminder()

    assert channel.sent == []
    bot.stats.set_state.assert_not_awaited()

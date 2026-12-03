from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.cogs.leaderboard import LeaderboardCog


def make_cog():
    bot = SimpleNamespace(
        config=SimpleNamespace(
            bot_name="RIFTED FFA",
            mc_address="play.example.com",
            leaderboard_update_seconds=600,
        ),
        stats=SimpleNamespace(top=AsyncMock()),
    )
    return LeaderboardCog(bot), bot


@pytest.mark.asyncio
async def test_build_embed_contains_weekly_kills_and_playtime():
    cog, bot = make_cog()

    async def fake_top(**kwargs):
        if kwargs["sort"] == "playtime":
            return [
                {
                    "player_name": "Alex",
                    "kills": 1,
                    "deaths": 2,
                    "playtime_minutes": 125,
                }
            ]
        return [
            {"player_name": "Notch", "kills": 10, "deaths": 2, "playtime_minutes": 60}
        ]

    bot.stats.top.side_effect = fake_top

    embed = await cog.build_embed()

    assert embed.title == "Weekly leaderboard"
    assert "#1 **Notch** — 10 kills" in embed.fields[0].value
    assert "#1 **Alex** — 2h 5m" in embed.fields[1].value
    assert embed.fields[0].name == "Kills"
    assert embed.fields[1].name == "Playtime"
    assert "updates every 10 min" in embed.footer.text


@pytest.mark.asyncio
async def test_build_embed_handles_an_empty_week():
    cog, bot = make_cog()
    bot.stats.top.return_value = []

    embed = await cog.build_embed()

    assert embed.fields[0].value == "No statistics recorded yet this week."
    assert embed.fields[1].value == "No statistics recorded yet this week."

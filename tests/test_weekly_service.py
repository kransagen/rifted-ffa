from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.services.weekly import WeeklyService


def make_service(*, commands=None):
    config = SimpleNamespace(
        weekly_reward_commands=commands or {},
        rcon_enabled=True,
        rcon_password="secret",
        weekly_reward_channel_id=None,
        leaderboard_channel_id=None,
        bot_name="RIFTED FFA",
        mc_address="play.example.com",
    )
    db = AsyncMock()
    bot = SimpleNamespace(
        stats=AsyncMock(),
        rcon=SimpleNamespace(command=AsyncMock(return_value="ok")),
        get_channel=lambda _id: None,
        is_ready=lambda: False,
        wait_until_ready=AsyncMock(),
    )
    return WeeklyService(config, db, bot), db, bot


@pytest.mark.asyncio
async def test_finalize_queues_rendered_rewards_and_marks_the_week():
    commands = {
        "kills": {1: "give %player% diamond %value%"},
        "playtime": {1: "give %player% emerald %hours%"},
    }
    service, db, bot = make_service(commands=commands)

    async def fake_top(**kwargs):
        if kwargs["sort"] == "kills":
            return [
                {
                    "player_uuid": "u1",
                    "player_name": "Notch",
                    "kills": 10,
                    "deaths": 2,
                }
            ]
        return [
            {
                "player_uuid": "u2",
                "player_name": "Alex",
                "kills": 0,
                "deaths": 0,
                "playtime_minutes": 125,
            }
        ]

    bot.stats.top.side_effect = fake_top

    summary = await service.finalize(date(2026, 11, 23))

    rewards = [
        call.args[1]
        for call in db.insert.await_args_list
        if call.args[0] == "weekly_rewards"
    ]
    assert {row["command"] for row in rewards} == {
        "give Notch diamond 10",
        "give Alex emerald 2",
    }
    assert summary["kills"][0]["value"] == "10 kills"
    assert summary["playtime"][0]["value"] == "2h 5m"
    periods = [
        call.args[1]
        for call in db.insert.await_args_list
        if call.args[0] == "weekly_periods"
    ]
    assert periods[0]["week_start"] == "2026-11-23"


@pytest.mark.asyncio
async def test_finalize_skips_rewards_for_invalid_player_names():
    service, db, bot = make_service(commands={"kills": {1: "give %player% diamond 1"}})

    async def fake_top(**kwargs):
        if kwargs["sort"] == "kills":
            return [
                {
                    "player_uuid": "u1",
                    "player_name": "Bad Name",
                    "kills": 10,
                    "deaths": 2,
                }
            ]
        return []

    bot.stats.top.side_effect = fake_top

    await service.finalize(date(2026, 11, 23))

    rewards = [
        call.args[1]
        for call in db.insert.await_args_list
        if call.args[0] == "weekly_rewards"
    ]
    assert rewards == []


@pytest.mark.asyncio
async def test_tick_does_not_finalize_a_finished_week_twice():
    service, db, _bot = make_service()
    db.select_one.return_value = {"week_start": "2026-11-23"}
    db.select.return_value = []

    await service.tick(datetime(2026, 12, 3, 12, 0, tzinfo=UTC))

    service.stats.top.assert_not_awaited()


@pytest.mark.asyncio
async def test_deliver_pending_runs_only_for_online_players():
    service, db, bot = make_service()
    db.select.return_value = [
        {"id": 1, "player_name": "Notch", "command": "give Notch diamond 1"},
        {"id": 2, "player_name": "Alex", "command": "give Alex diamond 1"},
    ]

    async def fake_command(command):
        if command == "list":
            return "There are 1 of a max of 20 players online: Notch"
        return "Gave 1 item"

    bot.rcon.command.side_effect = fake_command

    delivered = await service.deliver_pending()

    assert delivered == 1
    commands = [call.args[0] for call in bot.rcon.command.await_args_list]
    assert "give Notch diamond 1" in commands
    assert "give Alex diamond 1" not in commands
    db.update.assert_awaited_once()
    assert db.update.await_args.args[0] == "weekly_rewards"
    assert db.update.await_args.args[1] == {"id": "eq.1"}


@pytest.mark.asyncio
async def test_deliver_pending_does_nothing_without_rcon():
    service, db, bot = make_service()
    service.config.rcon_enabled = False

    delivered = await service.deliver_pending()

    assert delivered == 0
    db.select.assert_not_awaited()
    bot.rcon.command.assert_not_awaited()

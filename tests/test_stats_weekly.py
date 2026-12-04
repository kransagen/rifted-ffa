from __future__ import annotations

from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

import pytest

from rifted.services.stats import (
    StatsService,
    current_week_start,
    previous_week_start,
)


def test_current_week_start_is_monday_utc():
    # Thursday 3 December 2026 -> Monday 30 November 2026.
    now = datetime(2026, 12, 3, 18, 30, tzinfo=UTC)
    assert current_week_start(now) == date(2026, 11, 30)
    assert previous_week_start(now) == date(2026, 11, 23)


def test_current_week_start_on_monday_stays_on_monday():
    now = datetime(2026, 11, 30, 0, 0, tzinfo=UTC)
    assert current_week_start(now) == date(2026, 11, 30)


@pytest.mark.asyncio
async def test_get_weekly_uses_the_weekly_table_and_week():
    db = AsyncMock()
    db.select_one.return_value = {"player_name": "Notch"}
    service = StatsService(db)

    row = await service.get(uuid="uuid", weekly=True, week_of=date(2026, 11, 30))

    assert row == {"player_name": "Notch"}
    table = db.select_one.await_args.args[0]
    params = db.select_one.await_args.kwargs["params"]
    assert table == "player_stats_weekly"
    assert params == {
        "week_start": "eq.2026-11-30",
        "player_uuid": "eq.uuid",
    }


@pytest.mark.asyncio
async def test_top_weekly_supports_playtime_column():
    db = AsyncMock()
    db.select.return_value = []
    service = StatsService(db)

    await service.top(
        sort="playtime", limit=10, weekly=True, week_of=date(2026, 11, 30)
    )

    kwargs = db.select.await_args.kwargs
    assert db.select.await_args.args[0] == "player_stats_weekly"
    assert kwargs["order"] == "playtime_minutes.desc"
    assert kwargs["params"] == {
        "playtime_minutes": "gt.0",
        "week_start": "eq.2026-11-30",
    }


@pytest.mark.asyncio
async def test_record_playtime_calls_database_function():
    db = AsyncMock()
    db.rpc.return_value = 12
    service = StatsService(db)

    delta = await service.record_playtime(
        uuid="uuid", name="Notch", total_minutes=120
    )

    assert delta == 12
    db.rpc.assert_awaited_once_with(
        "record_player_playtime",
        {"p_uuid": "uuid", "p_name": "Notch", "p_total_minutes": 120},
    )


@pytest.mark.asyncio
async def test_playtime_top_maps_total_minutes_to_the_weekly_column():
    db = AsyncMock()
    db.select.return_value = [{"player_name": "Notch", "total_minutes": 90}]
    service = StatsService(db)

    rows = await service.playtime_top(limit=5)

    assert rows[0]["playtime_minutes"] == 90
    assert db.select.await_args.kwargs["order"] == "total_minutes.desc"


@pytest.mark.asyncio
async def test_state_is_stored_and_read():
    db = AsyncMock()
    db.select_one.return_value = {"value": {"message_id": "123"}}
    service = StatsService(db)

    state = await service.get_state("leaderboard_message_id")
    await service.set_state("leaderboard_message_id", {"message_id": "456"})

    assert state == {"message_id": "123"}
    db.insert.assert_awaited_once_with(
        "bot_state",
        {"key": "leaderboard_message_id", "value": {"message_id": "456"}},
        upsert=True,
        on_conflict="key",
    )

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from rifted.services.stats import StatsService


@pytest.mark.asyncio
async def test_record_calls_database_function():
    db = AsyncMock()
    service = StatsService(db)

    await service.record(
        victim_uuid="victim-uuid",
        victim_name="Victim",
        killer_uuid="killer-uuid",
        killer_name="Killer",
    )

    db.rpc.assert_awaited_once_with(
        "record_player_stats",
        {
            "p_killer_uuid": "killer-uuid",
            "p_killer_name": "Killer",
            "p_victim_uuid": "victim-uuid",
            "p_victim_name": "Victim",
        },
    )


@pytest.mark.asyncio
async def test_record_without_killer_only_counts_a_death():
    db = AsyncMock()
    service = StatsService(db)

    await service.record(victim_uuid="victim-uuid", victim_name="Victim")

    args = db.rpc.await_args.args[1]
    assert args["p_killer_uuid"] is None
    assert args["p_killer_name"] is None


@pytest.mark.asyncio
async def test_get_prefers_uuid_then_name():
    db = AsyncMock()
    db.select_one.side_effect = [None, {"player_name": "Notch"}]
    service = StatsService(db)

    row = await service.get(uuid="uuid", name="Notch")

    assert row == {"player_name": "Notch"}
    assert db.select_one.await_count == 2


@pytest.mark.asyncio
async def test_top_uses_selected_column_and_caps_limit():
    db = AsyncMock()
    db.select.return_value = []
    service = StatsService(db)

    await service.top(sort="kd", limit=999)

    kwargs = db.select.await_args.kwargs
    assert kwargs["order"] == "kd.desc"
    assert kwargs["limit"] == 25


@pytest.mark.asyncio
async def test_top_falls_back_to_kills_for_unknown_sort():
    db = AsyncMock()
    db.select.return_value = []
    service = StatsService(db)

    await service.top(sort="unknown", limit=5)

    assert db.select.await_args.kwargs["order"] == "kills.desc"

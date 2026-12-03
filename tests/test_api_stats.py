from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.api import ApiServer


def make_server(*, stats=None, weekly=None) -> ApiServer:
    bot = SimpleNamespace(
        config=SimpleNamespace(api_key="test-key"),
        stats=stats
        or SimpleNamespace(
            get=AsyncMock(return_value=None),
            top=AsyncMock(return_value=[]),
            get_playtime=AsyncMock(return_value=None),
            record_playtime=AsyncMock(return_value=0),
            playtime_top=AsyncMock(return_value=[]),
        ),
        weekly=weekly,
    )
    return ApiServer(bot)  # type: ignore[arg-type]


def request_with_query(**query):
    return SimpleNamespace(query=query)


@pytest.mark.asyncio
async def test_stats_get_returns_all_time_weekly_and_playtime():
    stats = SimpleNamespace(
        get=AsyncMock(
            side_effect=[
                {"player_uuid": "u", "player_name": "Notch", "kills": 10, "deaths": 2},
                {
                    "player_uuid": "u",
                    "player_name": "Notch",
                    "kills": 3,
                    "deaths": 1,
                    "playtime_minutes": 90,
                },
            ]
        ),
        get_playtime=AsyncMock(
            return_value={"player_name": "Notch", "total_minutes": 300}
        ),
        top=AsyncMock(),
        record_playtime=AsyncMock(),
        playtime_top=AsyncMock(),
    )
    server = make_server(stats=stats)

    response = await server.plugin_stats_get(
        request_with_query(uuid="069a79f4-44e9-4726-a5be-fca90e38aaf5")
    )

    payload = json.loads(response.text)
    assert payload["found"] is True
    assert payload["stats"]["kills"] == 10
    assert payload["weekly"]["kills"] == 3
    assert payload["weekly"]["playtime_minutes"] == 90
    assert payload["playtime"]["total_minutes"] == 300
    assert stats.get.await_args_list[1].kwargs["weekly"] is True


@pytest.mark.asyncio
async def test_stats_top_uses_the_weekly_table_for_period_week():
    stats = SimpleNamespace(
        get=AsyncMock(),
        top=AsyncMock(return_value=[]),
        get_playtime=AsyncMock(),
        record_playtime=AsyncMock(),
        playtime_top=AsyncMock(),
    )
    server = make_server(stats=stats)

    response = await server.plugin_stats_top(
        request_with_query(sort="playtime", period="week", limit="5")
    )

    payload = json.loads(response.text)
    assert payload["period"] == "week"
    assert stats.top.await_args.kwargs["weekly"] is True
    assert stats.top.await_args.kwargs["sort"] == "playtime"


@pytest.mark.asyncio
async def test_stats_top_uses_total_playtime_for_all_time():
    stats = SimpleNamespace(
        get=AsyncMock(),
        top=AsyncMock(),
        get_playtime=AsyncMock(),
        record_playtime=AsyncMock(),
        playtime_top=AsyncMock(return_value=[]),
    )
    server = make_server(stats=stats)

    await server.plugin_stats_top(request_with_query(sort="playtime", period="all"))

    stats.playtime_top.assert_awaited_once()
    stats.top.assert_not_awaited()


@pytest.mark.asyncio
async def test_playtime_endpoint_records_and_delivers_pending_rewards():
    stats = SimpleNamespace(
        get=AsyncMock(),
        top=AsyncMock(),
        get_playtime=AsyncMock(),
        record_playtime=AsyncMock(return_value=15),
        playtime_top=AsyncMock(),
    )
    weekly = SimpleNamespace(deliver_for=AsyncMock())
    server = make_server(stats=stats, weekly=weekly)
    request = SimpleNamespace(
        json=AsyncMock(
            return_value={
                "uuid": "069a79f4-44e9-4726-a5be-fca90e38aaf5",
                "name": "Notch",
                "total_minutes": 125,
            }
        )
    )

    response = await server.plugin_playtime(request)

    payload = json.loads(response.text)
    assert payload == {"ok": True, "delta": 15}
    stats.record_playtime.assert_awaited_once_with(
        uuid="069a79f4-44e9-4726-a5be-fca90e38aaf5",
        name="Notch",
        total_minutes=125,
    )
    weekly.deliver_for.assert_awaited_once_with(
        "069a79f4-44e9-4726-a5be-fca90e38aaf5"
    )


@pytest.mark.asyncio
async def test_playtime_endpoint_rejects_invalid_names_before_the_database():
    stats = SimpleNamespace(
        get=AsyncMock(),
        top=AsyncMock(),
        get_playtime=AsyncMock(),
        record_playtime=AsyncMock(),
        playtime_top=AsyncMock(),
    )
    server = make_server(stats=stats)
    request = SimpleNamespace(
        json=AsyncMock(
            return_value={
                "uuid": "069a79f4-44e9-4726-a5be-fca90e38aaf5",
                "name": "Bad Name",
                "total_minutes": 125,
            }
        )
    )

    response = await server.plugin_playtime(request)

    assert response.status == 400
    stats.record_playtime.assert_not_awaited()

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

from rifted.api import ApiServer


class FakeLinking:
    async def get_link_by_uuid(self, _uuid):
        return {"discord_id": "123456789", "minecraft_name": "Reporter"}


class FakeReports:
    def __init__(self, report=None):
        self.report = report

    async def get_open_for_reporter(self, **_kwargs):
        return self.report


def make_server(report=None) -> ApiServer:
    bot = SimpleNamespace(
        config=SimpleNamespace(api_key="test-key"),
        linking=FakeLinking(),
        reports=FakeReports(report),
        version="test",
    )
    return ApiServer(bot)  # type: ignore[arg-type]


def request_for(uuid: str):
    return SimpleNamespace(match_info={"uuid": uuid})


async def test_open_report_endpoint_allows_player_without_report():
    server = make_server()
    response = await server.plugin_open_report(request_for(str(uuid4())))

    assert response.status == 200
    assert json.loads(response.text) == {"ok": True}


async def test_open_report_endpoint_reports_existing_open_report():
    server = make_server(
        {
            "id": str(uuid4()),
            "report_number": 17,
            "status": "in_progress",
            "target_name": "Griefer",
        }
    )
    response = await server.plugin_open_report(request_for(str(uuid4())))

    payload = json.loads(response.text)
    assert response.status == 200
    assert payload["ok"] is False
    assert payload["report_number"] == 17
    assert "#17" in payload["message"]
    assert "In Progress" in payload["message"]


async def test_open_report_endpoint_rejects_invalid_uuid():
    server = make_server()
    response = await server.plugin_open_report(request_for("not-a-uuid"))

    assert response.status == 400
    assert json.loads(response.text)["ok"] is False

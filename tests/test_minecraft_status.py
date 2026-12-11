from __future__ import annotations

import asyncio
import json

from rifted.minecraft import MinecraftService, _frame, _varint


async def _serve_status_once(payload: bytes):
    """Starts a fake Java server that answers Server List Ping with ``payload``."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await asyncio.wait_for(reader.read(2048), timeout=2)
            body = _varint(len(payload)) + payload
            writer.write(_frame(0, body))
            await writer.drain()
        except (ConnectionError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


async def test_maintenance_ping_is_online_and_flagged():
    response = {
        "description": {"text": "Server is under maintenance"},
        "version": {"name": "\u00a7c\u26a0 \u00a74Maintenance", "protocol": -1},
        "players": None,
        "favicon": None,
    }
    payload = json.dumps(response).encode()
    server, port = await _serve_status_once(payload)
    try:
        service = MinecraftService("127.0.0.1", port, session=None, cache_seconds=0)
        status = await service.status(force=True)
    finally:
        server.close()
        await server.wait_closed()

    assert status.online is True
    assert status.maintenance is True
    assert status.version == "\u26a0 Maintenance"
    assert status.players_online == 0
    assert status.motd == "Server is under maintenance"


async def test_normal_ping_is_online_without_maintenance():
    response = {
        "description": {"text": "RIFTED FFA"},
        "version": {"name": "Paper 1.21.11", "protocol": 769},
        "players": {"online": 3, "max": 100, "sample": [{"name": "Alice"}, {"name": "Bob"}]},
        "favicon": None,
    }
    payload = json.dumps(response).encode()
    server, port = await _serve_status_once(payload)
    try:
        service = MinecraftService("127.0.0.1", port, session=None, cache_seconds=0)
        status = await service.status(force=True)
    finally:
        server.close()
        await server.wait_closed()

    assert status.online is True
    assert status.maintenance is False
    assert status.players_online == 3
    assert status.players_max == 100
    assert status.version == "Paper 1.21.11"
    assert status.player_names == ["Alice", "Bob"]


async def test_unreachable_server_is_offline():
    server, port = await _serve_status_once(b"{}")
    server.close()
    await server.wait_closed()

    service = MinecraftService("127.0.0.1", port, session=None, cache_seconds=0)
    status = await service.status(force=True)

    assert status.online is False
    assert status.maintenance is False


def _fake_config():
    from types import SimpleNamespace

    return SimpleNamespace(bot_name="RIFTED FFA", footer="", color=0x8B5CF6, mc_address="localhost")


def test_status_embed_three_states():
    from rifted.cogs.stats import _status_embed
    from rifted.minecraft import ServerStatus

    online = ServerStatus(online=True, host="h", port=1, players_online=5, players_max=100, version="Paper")
    maintenance = ServerStatus(
        online=True, host="h", port=1, maintenance=True, version="\u26a0 Maintenance"
    )
    offline = ServerStatus(online=False, host="h", port=1, error="Connection refused")

    online_fields = {f.name: f.value for f in _status_embed(online, _fake_config()).fields}
    maintenance_fields = {f.name: f.value for f in _status_embed(maintenance, _fake_config()).fields}
    offline_fields = {f.name: f.value for f in _status_embed(offline, _fake_config()).fields}

    assert online_fields["Status"] == "🟢 **Online**"
    assert maintenance_fields["Status"] == "🟡 **Maintenance**"
    assert offline_fields["Status"] == "🔴 **Offline**"
    assert "Error" in offline_fields
    assert "Online players" in online_fields

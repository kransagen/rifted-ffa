from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted.services.audit import AuditService


def make_service() -> AuditService:
    config = SimpleNamespace(
        audit_log_channel_id=None,
        bot_name="RIFTED FFA",
        mc_address="play.example.com",
    )
    return AuditService(config, AsyncMock(), SimpleNamespace())


@pytest.mark.asyncio
async def test_record_stores_every_field():
    service = make_service()
    service.db.insert.return_value = [
        {"id": 1, "action": "create", "punishment_type": "ban"}
    ]

    entry = await service.record(
        action="CREATE",
        punishment_type="BAN",
        target_name="Notch",
        target_discord_id=42,
        target_mc_uuid="uuid",
        reason="Cheating",
        duration_seconds=3600,
        expires_at="2026-01-02T03:04:05+00:00",
        actor="Staff",
        actor_discord_id=7,
        source="discord",
        punishment_id="punish-id",
    )

    assert entry["id"] == 1
    row = service.db.insert.await_args.args[1]
    assert row["action"] == "create"
    assert row["punishment_type"] == "ban"
    assert row["target_mc_name"] == "Notch"
    assert row["target_discord_id"] == "42"
    assert row["actor_discord_id"] == "7"
    assert row["duration_seconds"] == 3600
    assert row["punishment_id"] == "punish-id"


@pytest.mark.asyncio
async def test_record_normalises_unknown_source_to_system():
    service = make_service()
    service.db.insert.return_value = []

    await service.record(
        action="lift",
        punishment_type="freeze",
        target_name="Notch",
        source="somewhere",
    )

    assert service.db.insert.await_args.args[1]["source"] == "system"


@pytest.mark.asyncio
async def test_history_builds_filters_and_caps_limit():
    service = make_service()
    service.db.select.return_value = []

    await service.history(
        action="create", punishment_type="ban", name="Notch", limit=999
    )

    kwargs = service.db.select.await_args.kwargs
    assert kwargs["params"] == {
        "action": "eq.create",
        "punishment_type": "eq.ban",
        "target_mc_name": "ilike.Notch",
    }
    assert kwargs["limit"] == 100


def test_entry_embed_contains_target_and_reason():
    service = make_service()
    embed = service.entry_embed(
        {
            "action": "create",
            "punishment_type": "mute",
            "target_mc_name": "Notch",
            "actor": "Staff",
            "reason": "Spam",
            "source": "discord",
            "duration_seconds": 3600,
        }
    )

    text = embed.to_dict()
    values = [field["value"] for field in text["fields"]]
    assert "Notch" in " ".join(values)
    assert "Spam" in " ".join(values)
    assert "1h" in " ".join(values)

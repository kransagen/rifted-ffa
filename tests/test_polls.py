from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from rifted import ui
from rifted.services.polls import PollError, PollService, parse_duration


def _now(offset_seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).isoformat()


class FakeDB:
    def __init__(self):
        self.tables: dict[str, list[dict[str, Any]]] = {
            "polls": [],
            "poll_votes": [],
        }
        self.next_number = 0

    @staticmethod
    def _matches(row: dict[str, Any], params: dict[str, str]) -> bool:
        for key, raw in params.items():
            value = row.get(key)
            if raw.startswith("eq."):
                expected = raw[3:]
                if isinstance(value, bool):
                    if value != (expected.lower() == "true"):
                        return False
                elif str(value) != expected:
                    return False
            elif raw.startswith("in.(") and raw.endswith(")"):
                options = raw[4:-1].split(",")
                if str(value) not in options:
                    return False
            elif raw.startswith("gte."):
                expected = raw[4:]
                if value is None or str(value) < expected:
                    return False
            elif raw.startswith("lt."):
                expected = raw[3:]
                if value is None or not str(value) < expected:
                    return False
            else:
                if str(value) != raw:
                    return False
        return True

    async def select(
        self,
        table: str,
        *,
        columns: str = "*",
        params: dict[str, str] | None = None,
        limit: int | None = None,
        order: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = [
            dict(row)
            for row in self.tables.get(table, [])
            if self._matches(row, params or {})
        ]
        if order:
            field, _, direction = order.partition(".")
            rows.sort(
                key=lambda row: str(row.get(field) or ""),
                reverse=direction.lower() == "desc",
            )
        if limit is not None:
            rows = rows[:limit]
        return rows

    async def select_one(self, table: str, **kwargs: Any) -> dict[str, Any] | None:
        rows = await self.select(table, **kwargs)
        return rows[0] if rows else None

    async def insert(
        self,
        table: str,
        row: dict[str, Any] | list[dict[str, Any]],
        *,
        upsert: bool = False,
        on_conflict: str | None = None,
    ) -> list[dict[str, Any]]:
        if isinstance(row, list):
            result = []
            for item in row:
                result.extend(await self.insert(table, item, upsert=upsert, on_conflict=on_conflict))
            return result

        stored = dict(row)
        stored.setdefault("id", str(uuid4()))
        if table == "polls":
            self.next_number += 1
            stored.setdefault("poll_number", self.next_number)
            stored.setdefault("status", "active")
            stored.setdefault("active", True)
            stored.setdefault("yes_count", 0)
            stored.setdefault("no_count", 0)
            stored.setdefault("started_at", _now())
        elif table == "poll_votes":
            stored.setdefault("created_at", _now())
            stored.setdefault("updated_at", _now())
            if upsert and on_conflict:
                fields = [field.strip() for field in on_conflict.split(",")]
                for existing in self.tables[table]:
                    if all(existing.get(field) == stored.get(field) for field in fields):
                        existing.update(stored)
                        return [dict(existing)]
        self.tables.setdefault(table, []).append(stored)
        return [dict(stored)]

    async def update(
        self, table: str, params: dict[str, str], row: dict[str, Any]
    ) -> list[dict[str, Any]]:
        updated = []
        for stored in self.tables.get(table, []):
            if self._matches(stored, params):
                stored.update(row)
                updated.append(dict(stored))
        return updated

    async def delete(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        removed = [
            row for row in self.tables.get(table, []) if self._matches(row, params)
        ]
        self.tables[table] = [
            row for row in self.tables.get(table, []) if not self._matches(row, params)
        ]
        return removed


def make_service(db: FakeDB) -> PollService:
    config = SimpleNamespace(
        poll_default_seconds=60,
        poll_max_seconds=3600,
        poll_history_size=27,
        polls_channel_id=None,
        staff_chat_channel_id=None,
        mc_address="play.rifted.test",
        bot_name="RIFTED FFA",
    )
    return PollService(config, db, bot=None)  # type: ignore[arg-type]


@pytest.fixture
def no_discord(monkeypatch):
    async def _noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(PollService, "post_start", _noop)
    monkeypatch.setattr(PollService, "post_result", _noop)


def test_parse_duration():
    assert parse_duration("30s") == 30
    assert parse_duration("2m") == 120
    assert parse_duration("1h") == 3600
    assert parse_duration("45") == 45
    assert parse_duration("") == 60
    with pytest.raises(PollError, match="at most"):
        parse_duration("2h")
    with pytest.raises(PollError, match="Invalid"):
        parse_duration("abc")


async def test_create_and_state(no_discord):
    db = FakeDB()
    service = make_service(db)

    poll = await service.create(
        question="Should PvP be enabled at night?",
        duration_seconds=60,
        created_by="Staff",
        source="minecraft",
    )
    state = await service.state(poll)

    assert poll["poll_number"] == 1
    assert state["question"] == "Should PvP be enabled at night?"
    assert state["status"] == "active"
    assert state["active"] is True
    assert state["seconds_left"] > 0


async def test_create_blocks_second_active_poll(no_discord):
    db = FakeDB()
    service = make_service(db)
    await service.create(question="First poll?", duration_seconds=60, created_by="A")

    with pytest.raises(PollError, match="already running"):
        await service.create(question="Second poll?", duration_seconds=60, created_by="B")


async def test_vote_can_be_changed(no_discord):
    db = FakeDB()
    service = make_service(db)
    poll = await service.create(question="Enable events?", duration_seconds=60, created_by="A")

    first = await service.vote(
        poll["id"],
        voter_key="mc:uuid-1",
        voter_name="Player",
        source="minecraft",
        vote=True,
    )
    assert first["yes"] == 1
    assert first["my_vote"] is True

    second = await service.vote(
        poll["id"],
        voter_key="mc:uuid-1",
        voter_name="Player",
        source="minecraft",
        vote=False,
    )
    assert second["yes"] == 0
    assert second["no"] == 1
    assert second["my_vote"] is False


async def test_finish_stores_counts(no_discord):
    db = FakeDB()
    service = make_service(db)
    poll = await service.create(question="Enable events?", duration_seconds=60, created_by="A")
    await service.vote(
        poll["id"], voter_key="mc:1", voter_name="A", source="minecraft", vote=True
    )
    await service.vote(
        poll["id"], voter_key="discord:2", voter_name="B", source="discord", vote=False
    )

    finished = await service.finish(poll["id"], status="ended")
    assert finished is not None
    assert finished["status"] == "ended"
    assert finished["active"] is False
    assert finished["yes_count"] == 1
    assert finished["no_count"] == 1

    state = await service.state(finished)
    assert state["result"] == "tie"
    assert state["yes"] == 1
    assert state["no"] == 1


async def test_expired_poll_is_finished(no_discord):
    db = FakeDB()
    service = make_service(db)
    poll = await service.create(question="Expired?", duration_seconds=60, created_by="A")
    await db.update(
        "polls",
        {"id": f"eq.{poll['id']}"},
        {"ends_at": _now(-1)},
    )

    assert await service.get_active() is None
    stored = await service.get(poll["id"])
    assert stored["status"] == "ended"
    assert stored["active"] is False


async def test_history_is_newest_first(no_discord):
    db = FakeDB()
    service = make_service(db)
    for index in range(3):
        poll = await service.create(
            question=f"Question {index}?", duration_seconds=60, created_by="A"
        )
        await service.finish(poll["id"], status="ended")

    history = await service.history()
    assert [row["poll_number"] for row in history] == [3, 2, 1]


def test_poll_embeds_and_view_render():
    config = SimpleNamespace(bot_name="RIFTED FFA", mc_address="play.rifted.test")
    poll = {
        "id": str(uuid4()),
        "poll_number": 4,
        "question": "Enable events?",
        "created_by": "Staff",
        "status": "active",
        "active": True,
        "live_results": True,
        "duration_seconds": 60,
        "ends_at": _now(60),
    }
    state = {
        "yes": 3,
        "no": 1,
        "yes_percent": 75,
        "no_percent": 25,
        "total": 4,
        "result": "yes",
    }

    embed = ui.poll_embed(poll, state=state, config=config)
    view = ui.poll_view(poll)
    result = ui.poll_result_embed(poll, state=state, config=config)

    assert "Poll #4" in (embed.title or "")
    assert "🟩" in ui.poll_bar(3, 1)
    assert len(view.children) == 2
    assert "YES won" in (result.fields[0].value or "")

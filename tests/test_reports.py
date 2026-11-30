from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from rifted import ui
from rifted.services.reports import ReportError, ReportService


def _now(offset_seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).isoformat()


class FakeDB:
    def __init__(self, rows: list[dict[str, Any]] | None = None):
        self.rows = [dict(row) for row in rows or []]
        self.next_number = max(
            [int(row.get("report_number") or 0) for row in self.rows] + [0]
        ) + 1

    @staticmethod
    def _matches(row: dict[str, Any], params: dict[str, str]) -> bool:
        for key, raw in params.items():
            value = row.get(key)
            if raw.startswith("eq."):
                expected = raw[3:]
                if str(value) != expected:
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
            elif raw.startswith("like."):
                prefix = raw[5:]
                if not str(value).startswith(prefix.rstrip("%")):
                    return False
            else:
                if str(value) != raw:
                    return False
        return True

    async def select(
        self,
        _table: str,
        *,
        columns: str = "*",
        params: dict[str, str] | None = None,
        limit: int | None = None,
        order: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = [row for row in self.rows if self._matches(row, params or {})]
        if order:
            field, _, direction = order.partition(".")
            rows.sort(
                key=lambda row: str(row.get(field) or ""),
                reverse=direction.lower() == "desc",
            )
        if limit is not None:
            rows = rows[:limit]
        return [dict(row) for row in rows]

    async def select_one(self, table: str, **kwargs: Any) -> dict[str, Any] | None:
        rows = await self.select(table, **kwargs)
        return rows[0] if rows else None

    async def insert(self, _table: str, row: dict[str, Any]) -> list[dict[str, Any]]:
        stored = dict(row)
        stored.setdefault("id", str(uuid4()))
        stored.setdefault("report_number", self.next_number)
        stored.setdefault("created_at", _now())
        stored.setdefault("updated_at", _now())
        self.next_number += 1
        self.rows.append(stored)
        return [dict(stored)]

    async def update(
        self, _table: str, params: dict[str, str], row: dict[str, Any]
    ) -> list[dict[str, Any]]:
        updated = []
        for stored in self.rows:
            if self._matches(stored, params):
                stored.update(row)
                updated.append(dict(stored))
        return updated

    async def delete(self, _table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        removed = [row for row in self.rows if self._matches(row, params)]
        self.rows = [row for row in self.rows if not self._matches(row, params)]
        return [dict(row) for row in removed]


def make_service(db: FakeDB) -> ReportService:
    config = SimpleNamespace(
        report_cooldown_seconds=0,
        report_archive_keep_days=14,
        mc_address="play.rifted.test",
    )
    return ReportService(config, db, bot=None)  # type: ignore[arg-type]


@pytest.fixture
def no_discord(monkeypatch):
    async def _noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(ReportService, "post_to_discord", _noop)


def test_report_label_uses_number():
    assert ui.report_label({"report_number": 12, "id": "abc"}) == "#12"
    assert ui.report_label({"id": "abcdefgh1234"}) == "#abcdefgh"


def test_report_embed_and_actions_render():
    config = SimpleNamespace(bot_name="RIFTED FFA", mc_address="play.rifted.test")
    report = {
        "id": str(uuid4()),
        "report_number": 5,
        "status": "in_progress",
        "target_name": "Griefer",
        "reporter_mc_name": "Reporter",
        "reporter_discord_id": "123",
        "claimed_by": "456",
        "handler_name": "Staff",
        "reason": "Destroyed my base.",
        "has_clip": True,
        "wants_voice": False,
        "created_at": _now(),
    }

    embed = ui.report_embed(report, config)
    view = ui.report_actions_view(report)

    assert "Report #5" in (embed.title or "")
    assert any(field.name == "Has clip" and "Yes" in field.value for field in embed.fields)
    assert len(view.children) == 6


def test_report_statuses_and_open_set():
    assert ui.report_status({"status": "new"})[0] == "New"
    assert ui.report_status({"status": "in_progress"})[0] == "In Progress"
    assert ui.report_status({"status": "unfinished"})[0] == "Unfinished"
    assert ui.report_status({"status": "resolved"})[0] == "Resolved"
    assert ui.report_status({"status": "rejected"})[0] == "Rejected"
    assert ui.OPEN_REPORT_STATUSES == ("new", "in_progress", "unfinished")
    assert ui.ARCHIVED_REPORT_STATUSES == ("resolved",)


async def test_create_report_stores_answers(no_discord):
    db = FakeDB()
    service = make_service(db)

    report = await service.create(
        target_name="Griefer",
        reason="Destroyed my base at spawn.",
        reporter_mc_name="Reporter",
        reporter_mc_uuid="uuid-1",
        reporter_discord_id=123,
        has_clip=True,
        wants_voice=False,
    )

    assert report["status"] == "new"
    assert report["has_clip"] is True
    assert report["wants_voice"] is False
    assert report["report_number"] == 1
    assert report["reporter_mc_uuid"] == "uuid-1"


async def test_create_rejects_self_report(no_discord):
    db = FakeDB()
    service = make_service(db)

    with pytest.raises(ReportError, match="report yourself"):
        await service.create(
            target_name="Reporter",
            reason="Trying to report myself.",
            reporter_mc_name="Reporter",
        )

    assert db.rows == []


async def test_create_blocks_second_open_report(no_discord):
    db = FakeDB(
        [
            {
                "id": str(uuid4()),
                "report_number": 7,
                "status": "in_progress",
                "reporter_discord_id": "123",
                "reporter_mc_uuid": "uuid-1",
                "created_at": _now(),
            }
        ]
    )
    service = make_service(db)

    with pytest.raises(ReportError, match="open report"):
        await service.create(
            target_name="Griefer",
            reason="Another report.",
            reporter_mc_name="Reporter",
            reporter_mc_uuid="uuid-1",
            reporter_discord_id=123,
        )

    assert len(db.rows) == 1


async def test_create_blocks_open_uuid_report_after_linking(no_discord):
    db = FakeDB(
        [
            {
                "id": str(uuid4()),
                "report_number": 8,
                "status": "new",
                "reporter_discord_id": None,
                "reporter_mc_uuid": "uuid-1",
                "created_at": _now(),
            }
        ]
    )
    service = make_service(db)

    with pytest.raises(ReportError, match="open report"):
        await service.create(
            target_name="Griefer",
            reason="Same player, now linked to Discord.",
            reporter_mc_name="Reporter",
            reporter_mc_uuid="uuid-1",
            reporter_discord_id=123,
        )

    assert len(db.rows) == 1


async def test_rejected_report_is_deleted(no_discord):
    report_id = str(uuid4())
    db = FakeDB(
        [
            {
                "id": report_id,
                "report_number": 3,
                "status": "new",
                "target_name": "Griefer",
                "reason": "Bad behaviour",
                "reporter_mc_name": "Reporter",
                "reporter_discord_id": None,
                "created_at": _now(),
            }
        ]
    )
    service = make_service(db)

    result = await service.set_status(report_id, "rejected")

    assert result["deleted"] is True
    assert db.rows == []
    assert await service.get(report_id) is None


async def test_resolved_report_is_archived(no_discord):
    report_id = str(uuid4())
    db = FakeDB(
        [
            {
                "id": report_id,
                "report_number": 4,
                "status": "in_progress",
                "target_name": "Griefer",
                "reason": "Bad behaviour",
                "reporter_mc_name": "Reporter",
                "reporter_discord_id": None,
                "chat_channel_id": None,
                "created_at": _now(),
            }
        ]
    )
    service = make_service(db)

    report = await service.set_status(report_id, "resolved", note="Handled.")

    assert report["status"] == "resolved"
    assert report["resolution"] == "Handled."
    assert report["closed_at"] is not None
    assert report["report_number"] == 4


async def test_reopening_is_blocked_by_another_open_report(no_discord):
    archived_id = str(uuid4())
    db = FakeDB(
        [
            {
                "id": archived_id,
                "report_number": 1,
                "status": "resolved",
                "reporter_discord_id": "123",
                "reporter_mc_uuid": "uuid-1",
                "created_at": _now(-100),
                "closed_at": _now(-50),
            },
            {
                "id": str(uuid4()),
                "report_number": 2,
                "status": "new",
                "reporter_discord_id": "123",
                "reporter_mc_uuid": "uuid-1",
                "created_at": _now(),
            },
        ]
    )
    service = make_service(db)

    with pytest.raises(ReportError, match="another open report"):
        await service.set_status(archived_id, "in_progress")


async def test_cleanup_archive_removes_only_old_resolved(no_discord):
    old_id = str(uuid4())
    recent_id = str(uuid4())
    db = FakeDB(
        [
            {
                "id": old_id,
                "report_number": 1,
                "status": "resolved",
                "reporter_discord_id": None,
                "closed_at": _now(-30 * 24 * 3600),
                "created_at": _now(-31 * 24 * 3600),
            },
            {
                "id": recent_id,
                "report_number": 2,
                "status": "resolved",
                "reporter_discord_id": None,
                "closed_at": _now(-24 * 3600),
                "created_at": _now(-2 * 24 * 3600),
            },
        ]
    )
    service = make_service(db)

    removed = await service.cleanup_archive(14)

    assert removed == 1
    assert [row["id"] for row in db.rows] == [recent_id]


async def test_find_report_by_number(no_discord):
    report_id = str(uuid4())
    db = FakeDB(
        [
            {
                "id": report_id,
                "report_number": 42,
                "status": "new",
                "created_at": _now(),
            }
        ]
    )
    service = make_service(db)

    assert (await service.find("#42"))["id"] == report_id
    assert (await service.find(str(report_id)))["id"] == report_id

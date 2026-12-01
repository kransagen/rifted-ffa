from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rifted import ui
from rifted.services.tickets import TicketError, TicketService


def make_service() -> TicketService:
    config = SimpleNamespace(bot_name="RIFTED FFA", mc_address="play.example.net")
    db = AsyncMock()
    bot = SimpleNamespace()
    return TicketService(config, db, bot)


def test_all_requested_ticket_categories_are_available():
    for key in (
        "general",
        "player",
        "appeal",
        "vip",
        "other",
        "partnerships",
        "staff_application",
    ):
        assert key in ui.TICKET_CATEGORIES
        assert key in ui.TICKET_PANEL_KEYS


def test_staff_application_message_contains_questions():
    message = ui.ticket_category_message("staff_application")
    assert "application" in message.lower()
    for question in ui.STAFF_APPLICATION_QUESTIONS:
        assert question in message


def test_other_categories_have_their_own_message():
    general = ui.ticket_category_message("general")
    partnerships = ui.ticket_category_message("partnerships")
    assert general != partnerships
    assert "partnership" in partnerships.lower()


@pytest.mark.asyncio
async def test_rate_ticket_stores_rating_once():
    service = make_service()
    service.db.select_one.side_effect = [
        {"id": "ticket-id", "user_id": "42", "ticket_number": 7},
        None,  # no existing rating
    ]
    service.db.insert.return_value = [{"rating": 5}]

    row = await service.rate("ticket-id", 42, 5)

    assert row["rating"] == 5
    inserted = service.db.insert.await_args.args[1]
    assert inserted["ticket_id"] == "ticket-id"
    assert inserted["user_id"] == "42"
    assert inserted["rating"] == 5


@pytest.mark.asyncio
async def test_rate_ticket_rejects_second_rating():
    service = make_service()
    service.db.select_one.side_effect = [
        {"id": "ticket-id", "user_id": "42", "ticket_number": 7},
        {"rating": 4},
    ]

    with pytest.raises(TicketError):
        await service.rate("ticket-id", 42, 5)
    service.db.insert.assert_not_awaited()


@pytest.mark.asyncio
async def test_rate_ticket_rejects_other_user():
    service = make_service()
    service.db.select_one.return_value = {
        "id": "ticket-id",
        "user_id": "42",
        "ticket_number": 7,
    }

    with pytest.raises(TicketError):
        await service.rate("ticket-id", 99, 5)

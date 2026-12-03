from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from rifted import ui
from rifted.services.tickets import TicketError, TicketService


def make_service() -> TicketService:
    config = SimpleNamespace(
        bot_name="RIFTED FFA",
        mc_address="play.example.net",
        ticket_category_id=None,
        ticket_category_ids={},
        ticket_category_for=lambda category: None,
    )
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
    assert "## 🎫 Staff Application" in message
    assert len(ui.STAFF_APPLICATION_QUESTIONS) == 16
    for index, question in enumerate(ui.STAFF_APPLICATION_QUESTIONS, 1):
        assert f"**`{index}.` {question}**" in message
    assert "Lying or providing false information" in message
    assert "maturity, activity, communication, judgement" in message


def test_other_categories_have_their_own_message():
    general = ui.ticket_category_message("general")
    partnerships = ui.ticket_category_message("partnerships")
    assert general != partnerships
    assert "partnership" in partnerships.lower()


def test_close_request_asks_the_owner_and_offers_a_close_button():
    ticket = {"id": "ticket-id", "ticket_number": 7, "user_id": "42"}
    config = SimpleNamespace(bot_name="RIFTED FFA", mc_address="play.example.net")

    embed = ui.ticket_close_request_embed(ticket, config)
    assert "<@42>" in embed.description
    assert "#7" in embed.description
    assert "/ticket close" in embed.description

    view = ui.ticket_close_request_view(ticket)
    button = view.children[0]
    assert button.custom_id == "ticket:close:ticket-id"
    assert button.label == "Close ticket"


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


@pytest.mark.asyncio
async def test_create_ticket_uses_the_per_category_channel():
    config = SimpleNamespace(
        bot_name="RIFTED FFA",
        mc_address="play.example.net",
        staff_role_id=None,
        ticket_category_id=999,
        ticket_category_ids={"general": 111},
        ticket_category_for=lambda category: 111 if category == "general" else 999,
    )
    db = AsyncMock()
    db.select.return_value = []
    db.insert.return_value = [
        {
            "id": "ticket-id",
            "ticket_number": 1,
            "category": "general",
            "subject": "Help",
            "description": "Something is broken",
            "user_id": "42",
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    ]
    service = TicketService(config, db, SimpleNamespace())

    category = MagicMock(spec=discord.CategoryChannel)
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 222
    channel.send = AsyncMock()
    guild = MagicMock(spec=discord.Guild)
    guild.default_role = MagicMock()
    guild.me = MagicMock()
    guild.get_role.return_value = None
    guild.get_channel.return_value = category
    guild.create_text_channel = AsyncMock(return_value=channel)
    user = MagicMock(spec=discord.Member)
    user.id = 42

    ticket, created = await service.create(
        guild=guild,
        user=user,
        category="general",
        subject="Help",
        description="Something is broken",
    )

    assert created is channel
    assert ticket["id"] == "ticket-id"
    guild.get_channel.assert_called_once_with(111)
    assert guild.create_text_channel.await_args.kwargs["category"] is category


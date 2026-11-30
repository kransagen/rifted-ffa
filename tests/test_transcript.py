from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from rifted.utils.transcript import build_transcript


class FakeAuthor:
    def __init__(self, name: str, bot: bool = False):
        self.display_name = name
        self.bot = bot
        self.display_avatar = SimpleNamespace(url="https://cdn.example/avatar.png")

    def __str__(self) -> str:
        return f"{self.display_name}#0001"


def make_message(content: str, *, name: str = "Player", bot: bool = False):
    return SimpleNamespace(
        author=FakeAuthor(name, bot),
        content=content,
        created_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        attachments=[],
    )


def test_transcript_escapes_html_and_contains_ticket_metadata():
    html = build_transcript(
        ticket={
            "ticket_number": 42,
            "category": "bug",
            "subject": "Server <crash>",
            "user_id": "123",
            "created_at": "2026-01-02T03:04:05+00:00",
        },
        messages=[make_message("<script>alert('xss')</script>")],
        guild_name="RIFTED FFA",
        brand="RIFTED FFA",
    )
    assert "Ticket #42" in html
    assert "RIFTED FFA" in html
    assert "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;" in html
    assert "<script>alert" not in html
    assert "Server &lt;crash&gt;" in html
    assert "Player" in html


def test_transcript_handles_empty_history():
    html = build_transcript(
        ticket={"ticket_number": 1, "category": "general", "subject": "Hi", "user_id": "1"},
        messages=[],
        guild_name="RIFTED FFA",
    )
    assert "No messages were captured." in html

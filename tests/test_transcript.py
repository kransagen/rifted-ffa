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


def test_transcript_keeps_written_text_verbatim():
    text = build_transcript(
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
    assert "Ticket #42" in text
    assert "RIFTED FFA" in text
    assert "Server <crash>" in text
    assert "<script>alert('xss')</script>" in text
    assert "&lt;" not in text
    assert "Player (Player#0001)" in text
    assert "[2026-01-02 03:04:05 UTC]" in text


def test_transcript_keeps_multiline_content_and_attachments():
    message = make_message("line one\nline two")
    message.attachments = [
        SimpleNamespace(filename="proof.png", url="https://cdn.example/proof.png")
    ]
    text = build_transcript(
        ticket={"ticket_number": 7, "category": "general", "subject": "Hi", "user_id": "1"},
        messages=[message],
        guild_name="RIFTED FFA",
    )
    assert "line one\nline two" in text
    assert "[attachment] proof.png - https://cdn.example/proof.png" in text


def test_transcript_handles_empty_history():
    text = build_transcript(
        ticket={"ticket_number": 1, "category": "general", "subject": "Hi", "user_id": "1"},
        messages=[],
        guild_name="RIFTED FFA",
    )
    assert "No messages were captured." in text
    assert text.endswith("\n")

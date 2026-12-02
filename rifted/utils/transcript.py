from __future__ import annotations

import discord


def _format_message(message: discord.Message) -> str:
    """Render one message as the author wrote it, with no markup added."""
    created = message.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    author = message.author.display_name
    username = str(message.author)
    if author and author != username:
        label = f"{author} ({username})"
    else:
        label = author or username

    content = message.content or ""
    lines = [f"[{created}] {label}: {content}".rstrip()]
    for attachment in message.attachments:
        lines.append(f"    [attachment] {attachment.filename} - {attachment.url}")
    if not content and not message.attachments:
        lines.append("    [empty message]")
    return "\n".join(lines)


def build_transcript(
    *,
    ticket: dict,
    messages: list[discord.Message],
    guild_name: str,
    brand: str = "RIFTED FFA",
) -> str:
    """Build a plain-text ticket transcript.

    The message content is copied verbatim: no HTML, no escaping and no
    markdown stripping, so the file contains exactly what was written.
    """
    number = ticket.get("ticket_number", "—")
    category = str(ticket.get("category", "—")).title()
    subject = str(ticket.get("subject", "—"))
    opened_by = str(ticket.get("user_id", "—"))
    closed_by = str(ticket.get("closed_by") or "—")
    reason = str(ticket.get("close_reason") or "—")
    created_at = str(ticket.get("created_at", "—"))
    closed_at = str(ticket.get("closed_at") or "—")

    lines = [
        f"{brand} - Ticket #{number}",
        f"Server: {guild_name}",
        f"Category: {category}",
        f"Subject: {subject}",
        f"Opened by: {opened_by}",
        f"Opened at: {created_at}",
        f"Closed by: {closed_by}",
        f"Closed at: {closed_at}",
        f"Close reason: {reason}",
        f"Messages: {len(messages)}",
        "-" * 60,
        "",
    ]

    if messages:
        for message in messages:
            lines.append(_format_message(message))
            lines.append("")
    else:
        lines.append("No messages were captured.")

    return "\n".join(lines).rstrip() + "\n"

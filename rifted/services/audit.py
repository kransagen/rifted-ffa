from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import discord

from .. import theme
from ..db import Supabase, SupabaseError

log = logging.getLogger(__name__)

ACTION_LABELS = {
    "create": ("Issued", "➕", theme.SUCCESS),
    "lift": ("Lifted", "➖", theme.WARNING),
    "expire": ("Expired", "⏳", theme.MUTED),
    "update": ("Updated", "✏️", theme.PURPLE_LIGHT),
}

TYPE_LABELS = {
    "ban": ("Ban", "🔨"),
    "mute": ("Mute", "🔇"),
    "voicemute": ("Voice mute", "🎙️"),
    "freeze": ("Freeze", "❄️"),
    "kick": ("Kick", "👢"),
}

SOURCE_LABELS = {
    "discord": "Discord",
    "minecraft": "Minecraft",
    "system": "System",
}


def _dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def format_duration(seconds: int | None) -> str:
    if seconds is None or seconds <= 0:
        return "Permanent"
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes and len(parts) < 2:
        parts.append(f"{minutes}m")
    if secs and not parts:
        parts.append(f"{secs}s")
    return " ".join(parts) or "0s"


class AuditService:
    """Stores every punishment action in ``punishment_audit_log``."""

    def __init__(self, config, db: Supabase, bot):
        self.config = config
        self.db = db
        self.bot = bot

    async def record(
        self,
        *,
        action: str,
        punishment_type: str,
        target_name: str,
        reason: str | None = None,
        duration_seconds: int | None = None,
        expires_at: str | None = None,
        actor: str | None = None,
        actor_discord_id: int | str | None = None,
        source: str = "discord",
        target_discord_id: int | str | None = None,
        target_mc_uuid: str | None = None,
        punishment_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        row = {
            "punishment_id": punishment_id,
            "action": (action or "update").strip().lower()[:32],
            "punishment_type": (punishment_type or "unknown").strip().lower()[:32],
            "target_discord_id": str(target_discord_id) if target_discord_id else None,
            "target_mc_uuid": target_mc_uuid,
            "target_mc_name": (target_name or "?")[:32],
            "reason": (reason or "")[:1000] or None,
            "duration_seconds": duration_seconds,
            "expires_at": expires_at,
            "actor": (actor or "")[:100] or None,
            "actor_discord_id": str(actor_discord_id) if actor_discord_id else None,
            "source": source if source in SOURCE_LABELS else "system",
            "metadata": metadata or {},
        }
        try:
            rows = await self.db.insert("punishment_audit_log", row)
        except SupabaseError:
            log.exception("Could not store the punishment audit entry")
            return None

        entry = rows[0] if rows else row
        await self._post(entry)
        return entry

    async def history(
        self,
        *,
        action: str | None = None,
        punishment_type: str | None = None,
        name: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {}
        if action:
            params["action"] = f"eq.{action}"
        if punishment_type:
            params["punishment_type"] = f"eq.{punishment_type}"
        if name:
            params["target_mc_name"] = f"ilike.{name}"
        return await self.db.select(
            "punishment_audit_log",
            params=params or None,
            order="created_at.desc",
            limit=max(1, min(100, limit)),
        )

    async def _post(self, entry: dict[str, Any]) -> None:
        channel_id = getattr(self.config, "audit_log_channel_id", None)
        if not channel_id:
            return
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except Exception:
                log.debug("Audit log channel %s was not found", channel_id)
                return
        try:
            await channel.send(embed=self.entry_embed(entry))
        except Exception:
            log.debug("Could not post an audit entry to Discord", exc_info=True)

    def entry_embed(self, entry: dict[str, Any]) -> discord.Embed:
        action = str(entry.get("action") or "update").lower()
        action_label, action_emoji, color = ACTION_LABELS.get(
            action, ("Updated", "✏️", theme.PURPLE_LIGHT)
        )
        type_key = str(entry.get("punishment_type") or "unknown").lower()
        type_label, type_emoji = TYPE_LABELS.get(type_key, (type_key.title(), "⚠️"))
        source = SOURCE_LABELS.get(str(entry.get("source") or ""), "System")

        embed = theme.embed(
            title=f"{action_emoji} {action_label}: {type_emoji} {type_label}",
            color=color,
            config=self.config,
        )
        embed.add_field(
            name="Player", value=f"`{entry.get('target_mc_name') or '?'}`", inline=True
        )
        embed.add_field(name="Action", value=action_label, inline=True)
        embed.add_field(name="Source", value=source, inline=True)
        embed.add_field(
            name="Staff", value=str(entry.get("actor") or "—")[:100], inline=True
        )
        duration = entry.get("duration_seconds")
        embed.add_field(
            name="Duration",
            value=format_duration(int(duration)) if duration is not None else "—",
            inline=True,
        )
        expires = _dt(entry.get("expires_at"))
        embed.add_field(
            name="Expires",
            value=theme.ts(expires) if expires else "—",
            inline=True,
        )
        embed.add_field(
            name="Reason",
            value=str(entry.get("reason") or "No reason provided.")[:1000],
            inline=False,
        )
        if entry.get("target_discord_id"):
            embed.add_field(
                name="Discord",
                value=f"<@{entry['target_discord_id']}>",
                inline=True,
            )
        created = _dt(entry.get("created_at"))
        if created:
            embed.set_footer(
                text=f"{theme.footer(self.config)} • {created.strftime('%Y-%m-%d %H:%M:%S UTC')}"
            )
        return embed

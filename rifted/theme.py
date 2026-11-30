from __future__ import annotations

from datetime import datetime, timezone

import discord

BRAND = "RIFTED FFA"
BRAND_COLOR = 0x8B5CF6
PURPLE = 0x8B5CF6
PURPLE_DARK = 0x6D28D9
PURPLE_LIGHT = 0xA855F7
SUCCESS = 0x22C55E
DANGER = 0xEF4444
WARNING = 0xF59E0B
MUTED = 0x6B7280

ICON = {
    "server": "🖥️",
    "online": "🟢",
    "offline": "🔴",
    "players": "👥",
    "link": "🔗",
    "ticket": "🎫",
    "report": "🚨",
    "staff": "🛡️",
    "info": "ℹ️",
    "check": "✅",
    "cross": "❌",
    "clock": "⏳",
    "spark": "🟣",
}


def footer(config=None) -> str:
    name = getattr(config, "bot_name", BRAND) or BRAND
    address = getattr(config, "mc_address", "")
    return f"{name} • {address}" if address else name


def embed(
    *,
    title: str | None = None,
    description: str | None = None,
    color: int = BRAND_COLOR,
    config=None,
    timestamp: bool = True,
) -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=color)
    if timestamp:
        e.timestamp = datetime.now(timezone.utc)
    e.set_footer(text=footer(config))
    return e


def success(description: str, *, title: str | None = None, config=None) -> discord.Embed:
    return embed(title=title, description=description, color=SUCCESS, config=config)


def error(description: str, *, title: str | None = None, config=None) -> discord.Embed:
    return embed(title=title, description=description, color=DANGER, config=config)


def warning(description: str, *, title: str | None = None, config=None) -> discord.Embed:
    return embed(title=title, description=description, color=WARNING, config=config)


def info(description: str, *, title: str | None = None, config=None) -> discord.Embed:
    return embed(title=title, description=description, color=BRAND_COLOR, config=config)


def ts(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return f"<t:{int(value.timestamp())}:f>"


def ts_relative(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return f"<t:{int(value.timestamp())}:R>"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)

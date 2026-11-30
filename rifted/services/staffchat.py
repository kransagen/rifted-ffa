from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

import discord

from .. import theme
from ..config import Config

if TYPE_CHECKING:
    from ..bot import RiftedBot

log = logging.getLogger(__name__)

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class StaffChatService:
    """Two-way bridge between the Discord staff channel and the game."""

    def __init__(self, config: Config, bot: "RiftedBot"):
        self.config = config
        self.bot = bot

    async def _channel(self) -> discord.abc.Messageable | None:
        channel_id = self.config.staff_chat_channel_id
        if not channel_id:
            return None
        channel = self.bot.get_channel(channel_id)
        if channel is None and self.bot.is_ready():
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                log.debug("Could not fetch staff chat channel %s", channel_id, exc_info=True)
        return channel

    async def send_from_game(
        self,
        *,
        name: str,
        uuid: str | None,
        message: str,
        server: str,
    ) -> bool:
        channel = await self._channel()
        if channel is None:
            return False
        text = str(message or "").strip()
        if not text:
            return False
        embed = theme.embed(
            title="🛡️ Staff chat",
            description=discord.utils.escape_mentions(text[:1500]),
            color=theme.PURPLE,
            config=self.config,
        )
        embed.set_author(name=f"{name} • {server or self.config.mc_address}")
        footer = theme.footer(self.config)
        if uuid:
            footer = f"{footer} • {uuid}"
        embed.set_footer(text=footer)
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        return True

    async def relay_to_game(self, *, author: str, content: str) -> bool:
        if not self.config.rcon_enabled:
            return False
        text = _CONTROL_RE.sub(" ", str(content or "")).strip()
        if not text:
            return False
        safe_author = _CONTROL_RE.sub("_", str(author or "Discord")).replace(" ", "_")
        safe_author = safe_author[:32] or "Discord"
        text = text[:400]
        try:
            await self.bot.rcon.command(f"scmsg {safe_author} {text}")
            return True
        except Exception:
            log.exception("Could not relay staff chat message to the game")
            return False

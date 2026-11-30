from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from .. import ui
from ..config import Config

if TYPE_CHECKING:
    from ..bot import RiftedBot

log = logging.getLogger(__name__)


class EventService:
    """Posts server events such as giveaway results to Discord."""

    def __init__(self, config: Config, bot: "RiftedBot"):
        self.config = config
        self.bot = bot

    async def _channel(self) -> discord.abc.Messageable | None:
        channel_id = (
            self.config.giveaway_channel_id
            or self.config.polls_channel_id
            or self.config.staff_chat_channel_id
        )
        if not channel_id:
            return None
        channel = self.bot.get_channel(channel_id)
        if channel is None and self.bot.is_ready():
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                log.debug("Could not fetch event channel %s", channel_id, exc_info=True)
        return channel

    async def post_giveaway(
        self,
        *,
        prize: str,
        host: str,
        finalists: list[str],
        winner: str,
    ) -> bool:
        channel = await self._channel()
        if channel is None:
            return False
        embed = ui.giveaway_embed(
            prize=prize,
            host=host,
            finalists=finalists,
            winner=winner,
            config=self.config,
        )
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        return True

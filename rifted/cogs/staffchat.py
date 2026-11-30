from __future__ import annotations

import logging

import discord
from discord.ext import commands

from .. import ui

log = logging.getLogger(__name__)


class StaffChatCog(commands.Cog):
    """Relays messages from the Discord staff channel into the game."""

    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        channel_id = self.bot.config.staff_chat_channel_id
        if not channel_id or message.channel.id != channel_id:
            return
        if message.guild is None or message.author.bot or message.webhook_id:
            return
        if not ui.is_staff(message.author, self.bot.config):
            return

        content = str(message.content or "").strip()
        if message.attachments:
            urls = " ".join(attachment.url for attachment in message.attachments)
            content = f"{content} {urls}".strip()
        if not content:
            return

        try:
            await self.bot.staffchat.relay_to_game(
                author=message.author.display_name,
                content=content,
            )
        except Exception:
            log.exception("Could not relay staff chat message from %s", message.author.id)


async def setup(bot) -> None:
    await bot.add_cog(StaffChatCog(bot))

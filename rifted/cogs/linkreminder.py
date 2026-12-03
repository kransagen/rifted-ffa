from __future__ import annotations

import logging

import discord
from discord.ext import commands, tasks

from .. import theme

log = logging.getLogger(__name__)

STATE_KEY = "link_reminder_message_id"

DEFAULT_TEXT = (
    "**Link your Minecraft account and receive a reward.**\n\n"
    "Use `/link` here in Discord to get your code, then type "
    "`/discord link <code>` on the server.\n"
    "Once linked, the reward is delivered automatically."
)


class LinkReminderCog(commands.Cog):
    """Posts a periodic reminder that linking a Minecraft account gives a reward."""

    def __init__(self, bot):
        self.bot = bot
        self._warned = False

    async def cog_load(self) -> None:
        if not self.bot.config.link_reminder_enabled:
            return
        self.reminder_loop.change_interval(
            seconds=self.bot.config.link_reminder_seconds
        )
        self.reminder_loop.start()

    async def cog_unload(self) -> None:
        self.reminder_loop.cancel()

    @tasks.loop(seconds=3600)
    async def reminder_loop(self) -> None:
        try:
            await self.send_reminder()
        except Exception:
            log.exception("Could not send the link reminder")

    async def send_reminder(self) -> None:
        config = self.bot.config
        if not config.link_reminder_enabled:
            return
        channel_id = config.link_reminder_channel_id
        if not channel_id:
            return

        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                log.debug(
                    "Link reminder channel %s was not found", channel_id, exc_info=True
                )
                return
        if not isinstance(channel, discord.TextChannel):
            if not self._warned:
                self._warned = True
                log.warning(
                    "Link reminder channel %s must be a text channel", channel_id
                )
            return

        await self._delete_previous(channel)
        message = await channel.send(embed=self.build_embed())
        try:
            await self.bot.stats.set_state(
                STATE_KEY, {"message_id": str(message.id)}
            )
        except Exception:
            log.exception("Could not store the link reminder message id")

    async def _delete_previous(self, channel: discord.TextChannel) -> None:
        try:
            state = await self.bot.stats.get_state(STATE_KEY)
        except Exception:
            log.exception("Could not read the previous link reminder message id")
            return
        message_id = state.get("message_id") if isinstance(state, dict) else state
        if not message_id:
            return
        try:
            message = await channel.fetch_message(int(message_id))
            await message.delete()
        except (ValueError, TypeError, discord.NotFound):
            return
        except discord.Forbidden:
            log.warning(
                "Missing Manage Messages permission to replace the link reminder"
            )
        except discord.HTTPException:
            log.debug("Could not delete the previous link reminder", exc_info=True)

    def build_embed(self) -> discord.Embed:
        config = self.bot.config
        text = (config.link_reminder_text or DEFAULT_TEXT).replace("\\n", "\n")
        text = text.replace("%invite%", config.discord_invite)
        return theme.embed(
            title="Link your Minecraft account",
            description=text[:4000],
            config=config,
        )

    @reminder_loop.before_loop
    async def before_reminder(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(LinkReminderCog(bot))

from __future__ import annotations

import logging
from datetime import timedelta

import discord
from discord.ext import commands, tasks

from .. import theme
from ..services.stats import current_week_start

log = logging.getLogger(__name__)

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
STATE_KEY = "leaderboard_message_id"


def _number(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _playtime(minutes: int) -> str:
    hours, rest = divmod(max(0, minutes), 60)
    if hours and rest:
        return f"{hours}h {rest}m"
    if hours:
        return f"{hours}h"
    return f"{rest}m"


def _kd(row: dict) -> float:
    raw = row.get("kd")
    if raw is not None:
        try:
            return round(float(raw), 2)
        except (TypeError, ValueError):
            pass
    kills = _number(row.get("kills"))
    deaths = _number(row.get("deaths"))
    return round(kills / deaths, 2) if deaths else float(kills)


class LeaderboardCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._warned = False

    async def cog_load(self) -> None:
        self.update_loop.change_interval(
            seconds=self.bot.config.leaderboard_update_seconds
        )
        self.update_loop.start()

    async def cog_unload(self) -> None:
        self.update_loop.cancel()

    @tasks.loop(seconds=600)
    async def update_loop(self) -> None:
        await self.bot.wait_until_ready()
        try:
            await self.update()
        except Exception:
            log.exception("Could not update the Discord leaderboard")

    async def update(self) -> None:
        channel_id = self.bot.config.leaderboard_channel_id
        if not channel_id:
            return
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                log.debug("Leaderboard channel %s was not found", channel_id, exc_info=True)
                return
        if not isinstance(channel, discord.TextChannel):
            if not self._warned:
                self._warned = True
                log.warning("Leaderboard channel %s must be a text channel", channel_id)
            return

        embed = await self.build_embed()
        message = await self._existing_message(channel)
        if message is not None:
            await message.edit(embed=embed)
            return
        message = await channel.send(embed=embed)
        await self.bot.stats.set_state(STATE_KEY, {"message_id": str(message.id)})

    async def _existing_message(
        self, channel: discord.TextChannel
    ) -> discord.Message | None:
        state = await self.bot.stats.get_state(STATE_KEY)
        message_id = None
        if isinstance(state, dict):
            message_id = state.get("message_id")
        elif state:
            message_id = state
        if not message_id:
            return None
        try:
            return await channel.fetch_message(int(message_id))
        except (ValueError, TypeError, discord.NotFound):
            return None
        except discord.HTTPException:
            log.debug("Could not fetch the leaderboard message", exc_info=True)
            return None

    async def build_embed(self) -> discord.Embed:
        week = current_week_start()
        kills = await self.bot.stats.top(sort="kills", limit=10, weekly=True, week_of=week)
        playtime = await self.bot.stats.top(
            sort="playtime", limit=10, weekly=True, week_of=week
        )

        embed = theme.embed(
            title="🏆 Weekly leaderboard",
            description=(
                f"Week **{week} – {week + timedelta(days=6)}** • "
                "stats reset every Monday at 00:00 UTC."
            ),
            config=self.bot.config,
        )
        embed.add_field(
            name="⚔️ Kills",
            value=self._lines(kills, "kills"),
            inline=False,
        )
        embed.add_field(
            name="⏱️ Playtime",
            value=self._lines(playtime, "playtime"),
            inline=False,
        )
        embed.set_footer(
            text=(
                f"{theme.footer(self.bot.config)} • "
                f"updates every {self.bot.config.leaderboard_update_seconds // 60} min"
            )
        )
        return embed

    @staticmethod
    def _lines(rows: list[dict], category: str) -> str:
        if not rows:
            return "No statistics recorded yet this week."
        lines: list[str] = []
        for index, row in enumerate(rows, start=1):
            medal = MEDALS.get(index, f"`#{index}`")
            name = str(row.get("player_name") or "?")
            if category == "playtime":
                value = _playtime(_number(row.get("playtime_minutes")))
            elif category == "kd":
                value = f"K/D {_kd(row):.2f}"
            else:
                value = f"{_number(row.get('kills')):,} kills"
            lines.append(f"{medal} **{name}** — {value}")
        return "\n".join(lines)[:4000]

    @update_loop.before_loop
    async def before_update(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(LeaderboardCog(bot))

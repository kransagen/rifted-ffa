from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .. import theme
from ..services.stats import current_week_start

log = logging.getLogger(__name__)

CATEGORIES = {
    "kills": ("Kills", "⚔️"),
    "deaths": ("Deaths", "💀"),
    "kd": ("K/D", "📈"),
    "playtime": ("Playtime", "⏱️"),
}

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def _number(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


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


def _kd_text(row: dict) -> str:
    return f"{_kd(row):.2f}"


def _playtime_text(minutes: int) -> str:
    hours, rest = divmod(max(0, minutes), 60)
    if hours and rest:
        return f"{hours}h {rest}m"
    if hours:
        return f"{hours}h"
    return f"{rest}m"


def _row_playtime(row: dict) -> int:
    return _number(row.get("playtime_minutes") or row.get("total_minutes"))


class PlayerStatsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(
        name="stats", description="Show Minecraft kills, deaths, playtime and K/D."
    )
    @app_commands.describe(player="Minecraft name (default: your linked account)")
    async def stats(
        self, interaction: discord.Interaction, player: str | None = None
    ) -> None:
        await interaction.response.defer()
        target_name = (player or "").strip() or None
        row = None
        weekly = None
        playtime = None
        target_uuid = None

        if target_name is None:
            linked = await self.bot.linking.get_link(interaction.user.id)
            if not linked:
                await interaction.followup.send(
                    embed=theme.warning(
                        "Link your Minecraft account first with `/link` in Discord, "
                        "or use `/stats <player>`.",
                        title="No linked account",
                        config=self.bot.config,
                    )
                )
                return
            target_name = str(linked.get("minecraft_name") or "?")
            target_uuid = linked.get("minecraft_uuid")
            row = await self.bot.stats.get(uuid=target_uuid, name=target_name)
            weekly = await self.bot.stats.get(
                uuid=target_uuid, name=target_name, weekly=True
            )
            playtime = await self.bot.stats.get_playtime(
                uuid=target_uuid, name=target_name
            )
        else:
            row = await self.bot.stats.get(name=target_name)
            weekly = await self.bot.stats.get(name=target_name, weekly=True)
            playtime = await self.bot.stats.get_playtime(name=target_name)

        if not row and not weekly and not playtime:
            await interaction.followup.send(
                embed=theme.info(
                    f"No statistics recorded for **{target_name}** yet. "
                    "Kills and deaths are counted automatically in game.",
                    title="No stats",
                    config=self.bot.config,
                )
            )
            return

        name = str(
            (row or {}).get("player_name")
            or (weekly or {}).get("player_name")
            or (playtime or {}).get("player_name")
            or target_name
        )
        week = current_week_start()
        embed = theme.embed(
            title=f"⚔️ {name}",
            description=f"This week: **{week}**",
            config=self.bot.config,
        )

        all_time = row or {}
        embed.add_field(
            name="All-time kills", value=f"`{_number(all_time.get('kills')):,}`", inline=True
        )
        embed.add_field(
            name="All-time deaths", value=f"`{_number(all_time.get('deaths')):,}`", inline=True
        )
        embed.add_field(
            name="All-time K/D", value=f"`{_kd_text(all_time)}`", inline=True
        )
        if playtime:
            embed.add_field(
                name="All-time playtime",
                value=f"`{_playtime_text(_row_playtime(playtime))}`",
                inline=True,
            )

        weekly = weekly or {}
        embed.add_field(
            name="Weekly kills", value=f"`{_number(weekly.get('kills')):,}`", inline=True
        )
        embed.add_field(
            name="Weekly deaths", value=f"`{_number(weekly.get('deaths')):,}`", inline=True
        )
        embed.add_field(
            name="Weekly K/D", value=f"`{_kd_text(weekly)}`", inline=True
        )
        embed.add_field(
            name="Weekly playtime",
            value=f"`{_playtime_text(_row_playtime(weekly))}`",
            inline=True,
        )
        await interaction.followup.send(embed=embed)

    @app_commands.command(
        name="top", description="Show the Minecraft kills, deaths, K/D or playtime leaderboard."
    )
    @app_commands.describe(category="Which leaderboard to show", period="Weekly or all-time")
    @app_commands.choices(
        category=[
            app_commands.Choice(name="Kills", value="kills"),
            app_commands.Choice(name="Deaths", value="deaths"),
            app_commands.Choice(name="K/D", value="kd"),
            app_commands.Choice(name="Playtime", value="playtime"),
        ],
        period=[
            app_commands.Choice(name="This week", value="week"),
            app_commands.Choice(name="All-time", value="all"),
        ],
    )
    async def top(
        self,
        interaction: discord.Interaction,
        category: app_commands.Choice[str] | None = None,
        period: app_commands.Choice[str] | None = None,
    ) -> None:
        sort = category.value if category is not None else "kills"
        selected_period = period.value if period is not None else "week"
        label, emoji = CATEGORIES.get(sort, CATEGORIES["kills"])
        period_label = "This week" if selected_period == "week" else "All-time"
        week = current_week_start()
        await interaction.response.defer()

        if sort == "playtime" and selected_period == "all":
            rows = await self.bot.stats.playtime_top(limit=10)
        else:
            rows = await self.bot.stats.top(
                sort=sort,
                limit=10,
                weekly=selected_period == "week",
                week_of=week,
            )
        if not rows:
            await interaction.followup.send(
                embed=theme.info(
                    "No statistics have been recorded for this period yet.",
                    title="Leaderboard",
                    config=self.bot.config,
                )
            )
            return

        lines: list[str] = []
        for index, row in enumerate(rows, start=1):
            medal = MEDALS.get(index, f"`#{index}`")
            name = str(row.get("player_name") or "?")
            if sort == "playtime":
                value = f"{_playtime_text(_row_playtime(row))} played"
            elif sort == "deaths":
                value = f"{_number(row.get('deaths')):,} deaths"
            elif sort == "kd":
                value = f"K/D {_kd_text(row)} ({_number(row.get('kills')):,}/{_number(row.get('deaths')):,})"
            else:
                value = f"{_number(row.get('kills')):,} kills"
            lines.append(f"{medal} **{name}** — {value}")

        embed = theme.embed(
            title=f"{emoji} Top 10 • {label} • {period_label}",
            description="\n".join(lines)[:4000],
            config=self.bot.config,
        )
        await interaction.followup.send(embed=embed)


async def setup(bot) -> None:
    await bot.add_cog(PlayerStatsCog(bot))

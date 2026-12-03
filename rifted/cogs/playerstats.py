from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .. import theme

log = logging.getLogger(__name__)

CATEGORIES = {
    "kills": ("Kills", "⚔️"),
    "deaths": ("Deaths", "💀"),
    "kd": ("K/D", "📈"),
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


class PlayerStatsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(
        name="stats", description="Show Minecraft kills, deaths and K/D."
    )
    @app_commands.describe(player="Minecraft name (default: your linked account)")
    async def stats(
        self, interaction: discord.Interaction, player: str | None = None
    ) -> None:
        await interaction.response.defer()
        target_name = (player or "").strip() or None
        row = None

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
            row = await self.bot.stats.get(
                uuid=linked.get("minecraft_uuid"), name=target_name
            )
        else:
            row = await self.bot.stats.get(name=target_name)

        if not row:
            await interaction.followup.send(
                embed=theme.info(
                    f"No statistics recorded for **{target_name}** yet. "
                    "Kills and deaths are counted automatically in game.",
                    title="No stats",
                    config=self.bot.config,
                )
            )
            return

        name = str(row.get("player_name") or target_name)
        kills = _number(row.get("kills"))
        deaths = _number(row.get("deaths"))
        embed = theme.embed(
            title=f"⚔️ {name}",
            config=self.bot.config,
        )
        embed.add_field(name="Kills", value=f"`{kills:,}`", inline=True)
        embed.add_field(name="Deaths", value=f"`{deaths:,}`", inline=True)
        embed.add_field(name="K/D", value=f"`{_kd_text(row)}`", inline=True)
        await interaction.followup.send(embed=embed)

    @app_commands.command(
        name="top", description="Show the Minecraft kills, deaths or K/D leaderboard."
    )
    @app_commands.describe(category="Which leaderboard to show")
    @app_commands.choices(
        category=[
            app_commands.Choice(name="Kills", value="kills"),
            app_commands.Choice(name="Deaths", value="deaths"),
            app_commands.Choice(name="K/D", value="kd"),
        ]
    )
    async def top(
        self,
        interaction: discord.Interaction,
        category: app_commands.Choice[str] | None = None,
    ) -> None:
        sort = category.value if category is not None else "kills"
        label, emoji = CATEGORIES.get(sort, CATEGORIES["kills"])
        await interaction.response.defer()
        rows = await self.bot.stats.top(sort=sort, limit=10)
        if not rows:
            await interaction.followup.send(
                embed=theme.info(
                    "No kills or deaths have been recorded yet.",
                    title="Leaderboard",
                    config=self.bot.config,
                )
            )
            return

        lines: list[str] = []
        for index, row in enumerate(rows, start=1):
            medal = MEDALS.get(index, f"`#{index}`")
            name = str(row.get("player_name") or "?")
            if sort == "deaths":
                value = f"{_number(row.get('deaths')):,} deaths"
            elif sort == "kd":
                value = f"K/D {_kd_text(row)} ({_number(row.get('kills')):,}/{_number(row.get('deaths')):,})"
            else:
                value = f"{_number(row.get('kills')):,} kills"
            lines.append(f"{medal} **{name}** — {value}")

        embed = theme.embed(
            title=f"{emoji} Top 10 • {label}",
            description="\n".join(lines)[:4000],
            config=self.bot.config,
        )
        await interaction.followup.send(embed=embed)


async def setup(bot) -> None:
    await bot.add_cog(PlayerStatsCog(bot))

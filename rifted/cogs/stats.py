from __future__ import annotations

import io
import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import theme
from ..minecraft import ServerStatus

log = logging.getLogger(__name__)


def _status_embed(
    status: ServerStatus,
    config,
    *,
    online_names: list[str] | None = None,
) -> discord.Embed:
    color = (
        theme.WARNING
        if status.maintenance
        else theme.SUCCESS
        if status.online
        else theme.DANGER
    )
    e = theme.embed(
        title=f"🖥️ {config.bot_name}",
        description=(status.motd or "No MOTD").strip()[:300] if status.online else None,
        color=color,
        config=config,
    )
    if status.maintenance:
        status_text = "🟡 **Maintenance**"
    elif status.online:
        status_text = "🟢 **Online**"
    else:
        status_text = "🔴 **Offline**"
    e.add_field(name="Status", value=status_text, inline=True)
    if status.maintenance:
        if online_names is not None:
            players_text = f"👥 **{len(online_names)}**"
        elif status.players_max:
            players_text = f"👥 **{status.player_ratio}**"
        else:
            players_text = "`hidden`"
    else:
        players_text = f"👥 **{status.player_ratio}**"
    e.add_field(name="Players", value=players_text, inline=True)
    e.add_field(name="Version", value=f"`{status.version or '—'}`", inline=True)
    e.add_field(name="Address", value=f"`{status.address}`", inline=True)
    e.add_field(
        name="Latency",
        value=f"`{round(status.latency_ms)} ms`" if status.latency_ms is not None else "`—`",
        inline=True,
    )
    if status.online and not status.maintenance:
        names = online_names if online_names is not None else status.player_names
        shown = ", ".join(f"`{name}`" for name in names[:15])
        if len(names) > 15:
            shown += f" **+{len(names) - 15} more**"
        e.add_field(name="Online players", value=shown or "No player list available.", inline=False)
    elif not status.online:
        e.add_field(
            name="Error",
            value=f"`{(status.error or 'Server unreachable')[:200]}`",
            inline=False,
        )
    return e


class StatusView(discord.ui.View):
    def __init__(self, bot, *, author_id: int):
        super().__init__(timeout=180)
        self.bot = bot
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=theme.warning("Run `/status` yourself to refresh.", config=self.bot.config),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.primary)
    async def refresh(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.defer()
        status = await self.bot.minecraft.status(force=True)
        await interaction.edit_original_response(embed=_status_embed(status, self.bot.config))


class StatsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._warned_channel_ids: set[int] = set()

    async def cog_load(self) -> None:
        self.update_loop.change_interval(seconds=self.bot.config.stats_update_seconds)
        self.update_loop.start()

    async def cog_unload(self) -> None:
        self.update_loop.cancel()

    @app_commands.command(name="status", description="Show the RIFTED FFA Minecraft server status.")
    @app_commands.checks.cooldown(1, 10.0, key=lambda interaction: (interaction.guild_id, interaction.user.id))
    async def status(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        result = await self.bot.minecraft.status(force=True)
        names = await self._rcon_player_names()
        embed = _status_embed(result, self.bot.config, online_names=names)
        file = None
        icon = result.icon_bytes()
        if icon:
            try:
                file = discord.File(io.BytesIO(icon), filename="server-icon.png")
                embed.set_thumbnail(url="attachment://server-icon.png")
            except Exception:
                file = None
        view = StatusView(self.bot, author_id=interaction.user.id)
        if file:
            await interaction.followup.send(embed=embed, file=file, view=view)
        else:
            await interaction.followup.send(embed=embed, view=view)

    async def _rcon_player_names(self) -> list[str] | None:
        if not self.bot.config.rcon_enabled:
            return None
        try:
            response = await self.bot.rcon.command("list")
        except Exception:
            return None
        if ":" not in response:
            return None
        raw = response.split(":", 1)[1].strip()
        if not raw:
            return []
        return [part.strip() for part in raw.split(",") if part.strip()]

    @tasks.loop(seconds=300)
    async def update_loop(self) -> None:
        await self.bot.wait_until_ready()
        try:
            status = await self.bot.minecraft.status(force=True)
        except Exception:
            log.exception("Could not fetch Minecraft status for stats update")
            return

        if status.maintenance:
            activity = discord.Activity(
                type=discord.ActivityType.watching, name=f"{self.bot.config.bot_name} (maintenance)"
            )
        elif status.online:
            player_text = f"{status.players_online} players on {self.bot.config.bot_name}"
            activity = discord.Activity(type=discord.ActivityType.watching, name=player_text)
        else:
            activity = discord.Activity(
                type=discord.ActivityType.watching, name=f"{self.bot.config.bot_name} (offline)"
            )
        try:
            await self.bot.change_presence(activity=activity)
        except Exception:
            log.debug("Could not update presence", exc_info=True)

        if self.bot.config.stats_players_channel_id:
            await self._rename_channel(
                self.bot.config.stats_players_channel_id,
                "Players: maintenance"
                if status.maintenance
                else f"Players: {status.players_online}/{status.players_max}"
                if status.online
                else "Players: offline",
            )
        if self.bot.config.stats_status_channel_id:
            await self._rename_channel(
                self.bot.config.stats_status_channel_id,
                "🟡 Maintenance"
                if status.maintenance
                else f"🟢 Online • {status.players_online}/{status.players_max}"
                if status.online
                else "🔴 Offline",
            )

    async def _rename_channel(self, channel_id: int, name: str) -> None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except Exception:
                if channel_id not in self._warned_channel_ids:
                    self._warned_channel_ids.add(channel_id)
                    log.warning("Stats channel %s was not found", channel_id)
                return
        if not isinstance(channel, discord.VoiceChannel):
            if channel_id not in self._warned_channel_ids:
                self._warned_channel_ids.add(channel_id)
                log.warning("Stats channel %s must be a voice channel", channel_id)
            return
        if channel.name == name:
            return
        try:
            await channel.edit(name=name, reason="Minecraft stats update")
        except discord.HTTPException:
            log.debug("Could not rename stats channel %s (rate limited?)", channel_id, exc_info=True)

    @update_loop.before_loop
    async def before_update(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(StatsCog(bot))

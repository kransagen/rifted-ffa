from __future__ import annotations

import logging
from datetime import UTC, datetime

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from . import __version__, theme
from .api import ApiServer
from .config import Config
from .db import Supabase
from .db_setup import ensure_database
from .minecraft import MinecraftService
from .rcon import RconClient
from .services.audit import AuditService
from .services.events import EventService
from .services.linking import LinkingService
from .services.luckperms import LuckPermsService
from .services.polls import PollService
from .services.punishments import PunishmentService
from .services.reports import ReportService
from .services.staffchat import StaffChatService
from .services.staffcommands import StaffCommandsService
from .services.stats import StatsService
from .services.tickets import TicketService
from .services.weekly import WeeklyService

log = logging.getLogger(__name__)

COGS = (
    "rifted.cogs.link",
    "rifted.cogs.tickets",
    "rifted.cogs.reports",
    "rifted.cogs.staffchat",
    "rifted.cogs.polls",
    "rifted.cogs.stats",
    "rifted.cogs.playerstats",
    "rifted.cogs.leaderboard",
    "rifted.cogs.admin",
    "rifted.cogs.punishments",
    "rifted.cogs.staffcommands",
)


class RiftedBot(commands.Bot):
    version = __version__

    def __init__(self, config: Config):
        intents = discord.Intents.default()
        intents.members = True
        # Needed so ticket transcripts can include message text.
        intents.message_content = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions(
                everyone=False, roles=False, users=True, replied_user=False
            ),
            activity=discord.Activity(
                type=discord.ActivityType.watching, name=config.bot_name
            ),
        )
        self.config = config
        self.started_at = datetime.now(UTC)
        self.session: aiohttp.ClientSession | None = None
        self.db: Supabase
        self.minecraft: MinecraftService
        self.rcon: RconClient
        self.luckperms: LuckPermsService
        self.linking: LinkingService
        self.reports: ReportService
        self.tickets: TicketService
        self.polls: PollService
        self.punishments: PunishmentService
        self.staffchat: StaffChatService
        self.events: EventService
        self.stats: StatsService
        self.weekly: WeeklyService
        self.audit: AuditService
        self.command_catalog: StaffCommandsService
        self.api: ApiServer

    @property
    def guild(self) -> discord.Guild | None:
        if self.config.guild_id:
            return self.get_guild(self.config.guild_id)
        return self.guilds[0] if self.guilds else None

    @property
    def uptime(self) -> str:
        delta = datetime.now(UTC) - self.started_at
        seconds = int(delta.total_seconds())
        days, seconds = divmod(seconds, 86400)
        hours, seconds = divmod(seconds, 3600)
        minutes, seconds = divmod(seconds, 60)
        parts = []
        if days:
            parts.append(f"{days}d")
        if hours:
            parts.append(f"{hours}h")
        if minutes:
            parts.append(f"{minutes}m")
        parts.append(f"{seconds}s")
        return " ".join(parts)

    async def setup_hook(self) -> None:
        self.config.init_dirs()
        self.session = aiohttp.ClientSession(
            headers={"User-Agent": f"RiftedFFA-Bot/{self.version}"}
        )
        self.db = Supabase(self.config.supabase_url, self.config.supabase_key, self.session)
        await ensure_database(self.config)
        self.minecraft = MinecraftService(
            self.config.mc_host,
            self.config.mc_port,
            session=self.session,
            online_mode=self.config.mc_online_mode,
        )
        log.info(
            "Minecraft linking mode: %s",
            "online (Mojang UUIDs)"
            if self.config.mc_online_mode
            else "offline (local UUIDs)",
        )
        self.rcon = RconClient(
            self.config.rcon_host, self.config.rcon_port, self.config.rcon_password
        )
        self.luckperms = LuckPermsService(self.config, self.rcon, self.db)
        self.linking = LinkingService(self.config, self.db, self.minecraft)
        self.reports = ReportService(self.config, self.db, self)
        self.tickets = TicketService(self.config, self.db, self)
        self.polls = PollService(self.config, self.db, self)
        self.stats = StatsService(self.db)
        self.weekly = WeeklyService(self.config, self.db, self)
        self.audit = AuditService(self.config, self.db, self)
        self.punishments = PunishmentService(self.config, self.db, self, self.rcon)
        self.staffchat = StaffChatService(self.config, self)
        self.events = EventService(self.config, self)
        self.command_catalog = StaffCommandsService(self)
        self.api = ApiServer(self)

        for extension in COGS:
            try:
                await self.load_extension(extension)
                log.info("Loaded extension %s", extension)
            except Exception:
                log.exception("Failed to load extension %s", extension)

        self.tree.on_error = self.on_app_command_error

        try:
            if self.config.guild_id:
                guild = discord.Object(id=self.config.guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("Synced %s slash commands to guild %s", len(synced), self.config.guild_id)

                # Guild commands are live now, so stale global commands only cause
                # every command to show up twice. Clear them after the guild sync
                # so a failed guild sync cannot leave the bot without commands.
                self.tree.clear_commands(guild=None)
                try:
                    await self.tree.sync()
                    log.info("Cleared old global slash commands (using guild sync)")
                except Exception:
                    log.exception("Could not clear old global slash commands")
            else:
                synced = await self.tree.sync()
                log.info("Synced %s global slash commands", len(synced))
        except Exception:
            log.exception("Could not sync slash commands")

        try:
            await self.api.start()
        except Exception:
            log.exception("Could not start the plugin API server")

        try:
            await self.punishments.start()
        except Exception:
            log.exception("Could not start the punishment expiry task")

        try:
            await self.weekly.start()
        except Exception:
            log.exception("Could not start the weekly statistics task")

        for warning in self.config.validate_for_features():
            log.warning("CONFIG: %s", warning)

    async def on_ready(self) -> None:
        assert self.user is not None
        log.info(
            "Logged in as %s (%s) • %s guild(s) • discord.py %s",
            self.user,
            self.user.id,
            len(self.guilds),
            discord.__version__,
        )
        guild = self.guild
        if guild:
            log.info("Active guild: %s (%s)", guild.name, guild.id)

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        original = getattr(error, "original", error)
        if isinstance(original, app_commands.CommandOnCooldown):
            message = f"Slow down. Try again in **{original.retry_after:.1f}s**."
        elif isinstance(original, app_commands.CheckFailure):
            message = str(original) or "You do not have permission to use this command."
        elif isinstance(original, app_commands.MissingPermissions):
            message = "You do not have permission to use this command."
        else:
            log.error(
                "Command /%s failed",
                interaction.command.qualified_name if interaction.command else "unknown",
                exc_info=(type(original), original, original.__traceback__),
            )
            message = "Something went wrong. The error has been logged for the developers."

        embed = theme.error(message, title="Command failed", config=self.config)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            log.debug("Could not send command error to user", exc_info=True)

    async def close(self) -> None:
        try:
            if hasattr(self, "punishments"):
                await self.punishments.stop()
        except Exception:
            log.exception("Error while stopping the punishment service")
        try:
            if hasattr(self, "weekly"):
                await self.weekly.stop()
        except Exception:
            log.exception("Error while stopping the weekly service")
        try:
            if hasattr(self, "api"):
                await self.api.stop()
        except Exception:
            log.exception("Error while stopping the API server")
        if self.session:
            await self.session.close()
        await super().close()

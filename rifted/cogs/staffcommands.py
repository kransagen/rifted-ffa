from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import theme, ui
from ..services.staffcommands import chunk_embeds

log = logging.getLogger(__name__)

CHANNEL_KEY = "staff_commands_channel_id"
MESSAGES_KEY = "staff_commands_message_ids"
LAST_REFRESH_KEY = "staff_commands_last_refresh"


class StaffCommandsCog(commands.Cog):
    """Auto-updating Discord reference of every A-team command."""

    staffcommands = app_commands.Group(
        name="staffcommands",
        description="Manage the auto-updating A-team command reference.",
    )

    def __init__(self, bot):
        self.bot = bot
        self._lock = asyncio.Lock()
        self._warned = False

    async def cog_load(self) -> None:
        self.bot.command_catalog.on_update = self._on_catalog_update
        self.refresh_loop.change_interval(
            seconds=self.bot.config.staff_commands_refresh_seconds
        )
        self.refresh_loop.start()

    async def cog_unload(self) -> None:
        self.refresh_loop.cancel()
        if self.bot.command_catalog is not None:
            self.bot.command_catalog.on_update = None

    # ------------------------------------------------------------- state
    async def _state(self, key: str, default=None):
        try:
            value = await self.bot.stats.get_state(key)
        except Exception:
            log.debug("Could not read bot state %s", key, exc_info=True)
            return default
        return default if value is None else value

    async def _channel_id(self) -> int:
        raw = await self._state(CHANNEL_KEY)
        if isinstance(raw, dict):
            raw = raw.get("channel_id")
        if raw is not None:
            try:
                return int(raw)
            except (TypeError, ValueError):
                return 0
        return self.bot.config.staff_commands_channel_id or 0

    async def _message_ids(self) -> list[int]:
        raw = await self._state(MESSAGES_KEY, [])
        if isinstance(raw, dict):
            raw = raw.get("message_ids")
        if not isinstance(raw, list):
            return []
        result: list[int] = []
        for value in raw:
            try:
                result.append(int(value))
            except (TypeError, ValueError):
                continue
        return result

    async def _resolve_channel(self) -> discord.TextChannel | None:
        channel_id = await self._channel_id()
        if not channel_id:
            return None
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                log.debug("Command reference channel %s was not found", channel_id)
                return None
        if not isinstance(channel, discord.TextChannel):
            if not self._warned:
                self._warned = True
                log.warning(
                    "STAFF_COMMANDS_CHANNEL_ID %s is not a text channel", channel_id
                )
            return None
        return channel

    async def _delete_messages(self, channel_id: int, message_ids: list[int]) -> None:
        if not message_ids:
            return
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return
        if not isinstance(channel, discord.TextChannel):
            return
        for message_id in message_ids:
            try:
                message = await channel.fetch_message(message_id)
                await message.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                continue

    # ------------------------------------------------------------- refresh
    async def _on_catalog_update(self) -> None:
        if not self.bot.is_ready():
            return
        try:
            await self.refresh()
        except Exception:
            log.exception("Could not refresh the A-team command reference")

    async def refresh(self) -> int:
        """Edit or create the reference messages. Returns the message count."""
        async with self._lock:
            channel = await self._resolve_channel()
            if channel is None:
                return 0

            embeds = await self.bot.command_catalog.build_embeds()
            chunks = chunk_embeds(embeds)
            old_ids = await self._message_ids()
            new_ids: list[int] = []

            for index, chunk in enumerate(chunks):
                message: discord.Message | None = None
                if index < len(old_ids):
                    try:
                        message = await channel.fetch_message(old_ids[index])
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        message = None
                if message is None:
                    message = await channel.send(embeds=chunk)
                else:
                    await message.edit(embeds=chunk)
                new_ids.append(message.id)

            for stale in old_ids[len(new_ids):]:
                try:
                    message = await channel.fetch_message(stale)
                    await message.delete()
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    continue

            await self.bot.stats.set_state(
                MESSAGES_KEY, {"message_ids": [str(message_id) for message_id in new_ids]}
            )
            await self.bot.stats.set_state(
                LAST_REFRESH_KEY,
                {
                    "at": datetime.now(UTC).isoformat(),
                    "messages": len(new_ids),
                    "embeds": len(embeds),
                },
            )

            if new_ids:
                try:
                    first = await channel.fetch_message(new_ids[0])
                    if not first.pinned:
                        await first.pin(reason="A-team command reference")
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass

            log.info(
                "Updated the A-team command reference in #%s (%s messages, %s embeds)",
                channel.name,
                len(new_ids),
                len(embeds),
            )
            return len(new_ids)

    @tasks.loop(seconds=900)
    async def refresh_loop(self) -> None:
        try:
            await self.refresh()
        except Exception:
            log.exception("Could not refresh the A-team command reference")

    @refresh_loop.before_loop
    async def before_refresh_loop(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------- commands
    @staffcommands.command(
        name="setup",
        description="Set the channel where the A-team command reference is maintained.",
    )
    @app_commands.guild_only()
    @app_commands.describe(channel="Text channel that should hold the reference")
    async def setup(
        self, interaction: discord.Interaction, channel: discord.TextChannel
    ) -> None:
        if not self._can_manage(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        old_id = await self._channel_id()
        old_ids = await self._message_ids()
        if old_id and old_id != channel.id:
            await self._delete_messages(old_id, old_ids)

        await self.bot.stats.set_state(CHANNEL_KEY, {"channel_id": str(channel.id)})
        await self.bot.stats.set_state(MESSAGES_KEY, {"message_ids": []})
        count = await self.refresh()
        await interaction.edit_original_response(
            embed=theme.success(
                f"The A-team command reference now lives in {channel.mention}.\n"
                f"Posted **{count}** message(s) and pinned the first one.\n"
                "It refreshes automatically; use `/staffcommands refresh` to force an update.\n\n"
                "Make sure only the A-team can view this channel.",
                title="Command reference configured",
                config=self.bot.config,
            )
        )

    @staffcommands.command(
        name="clear",
        description="Remove the command reference and delete its messages.",
    )
    @app_commands.guild_only()
    async def clear(self, interaction: discord.Interaction) -> None:
        if not self._can_manage(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        channel_id = await self._channel_id()
        message_ids = await self._message_ids()
        if channel_id and message_ids:
            await self._delete_messages(channel_id, message_ids)
        await self.bot.stats.set_state(CHANNEL_KEY, {"channel_id": "0"})
        await self.bot.stats.set_state(MESSAGES_KEY, {"message_ids": []})
        await interaction.edit_original_response(
            embed=theme.success(
                "The command reference was removed and its messages were deleted.",
                title="Command reference cleared",
                config=self.bot.config,
            )
        )

    @staffcommands.command(
        name="refresh",
        description="Update the A-team command reference immediately.",
    )
    @app_commands.guild_only()
    async def refresh_now(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        count = await self.refresh()
        if count:
            await interaction.edit_original_response(
                embed=theme.success(
                    f"Updated **{count}** message(s).",
                    title="Command reference refreshed",
                    config=self.bot.config,
                )
            )
        else:
            await interaction.edit_original_response(
                embed=theme.warning(
                    "No channel is configured. Use `/staffcommands setup` first.",
                    title="Nothing to refresh",
                    config=self.bot.config,
                )
            )

    @staffcommands.command(
        name="status",
        description="Show where and when the A-team command reference was updated.",
    )
    @app_commands.guild_only()
    async def status(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        channel_id = await self._channel_id()
        message_ids = await self._message_ids()
        last = await self._state(LAST_REFRESH_KEY, {})
        snapshot = await self.bot.command_catalog.snapshot()

        embed = theme.embed(title="🛡️ A-team command reference", config=self.bot.config)
        if channel_id:
            channel = self.bot.get_channel(channel_id)
            embed.add_field(
                name="Channel",
                value=channel.mention if channel else f"`{channel_id}` (not cached)",
                inline=True,
            )
        else:
            embed.add_field(name="Channel", value="Not configured", inline=True)
        embed.add_field(name="Messages", value=str(len(message_ids)), inline=True)
        embed.add_field(
            name="Refresh interval",
            value=f"{self.bot.config.staff_commands_refresh_seconds // 60} min",
            inline=True,
        )
        if isinstance(last, dict) and last.get("at"):
            try:
                moment = datetime.fromisoformat(str(last["at"]).replace("Z", "+00:00"))
                embed.add_field(
                    name="Last refresh",
                    value=theme.ts(moment),
                    inline=True,
                )
            except ValueError:
                pass
        if snapshot and snapshot.get("received_at"):
            embed.add_field(
                name="Minecraft snapshot",
                value=f"{len(snapshot.get('commands') or [])} commands · "
                f"{len(snapshot.get('plugins') or [])} plugins",
                inline=False,
            )
        else:
            embed.add_field(
                name="Minecraft snapshot",
                value="Not received yet · using the bundled fallback list",
                inline=False,
            )
        await interaction.edit_original_response(embed=embed)

    # ------------------------------------------------------------- checks
    def _is_staff(self, interaction: discord.Interaction) -> bool:
        return ui.is_staff(interaction.user, self.bot.config)

    def _can_manage(self, interaction: discord.Interaction) -> bool:
        if not isinstance(interaction.user, discord.Member):
            return False
        return (
            self._is_staff(interaction)
            or interaction.user.guild_permissions.manage_guild
        )


async def setup(bot) -> None:
    await bot.add_cog(StaffCommandsCog(bot))

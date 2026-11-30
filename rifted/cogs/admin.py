from __future__ import annotations

import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

from .. import theme, ui

log = logging.getLogger(__name__)


class AdminCog(commands.Cog):
    sync_group = app_commands.Group(
        name="rolesync", description="Re-apply Discord roles to LuckPerms"
    )

    def __init__(self, bot):
        self.bot = bot

    def _is_staff(self, interaction: discord.Interaction) -> bool:
        return ui.is_staff(interaction.user, self.bot.config)

    @sync_group.command(name="member", description="Re-sync one member's roles to LuckPerms.")
    @app_commands.guild_only()
    @app_commands.describe(member="Member whose groups should be reconciled")
    async def sync_member(
        self, interaction: discord.Interaction, member: discord.Member
    ) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        linked = await self.bot.linking.get_link(member.id)
        if not linked:
            await interaction.edit_original_response(
                embed=theme.error(
                    f"{member.mention} has no linked Minecraft account.", config=self.bot.config
                )
            )
            return
        await self.bot.luckperms.reconcile(member, linked)
        await interaction.edit_original_response(
            embed=theme.success(
                f"Synced **{linked['minecraft_name']}** to LuckPerms.", config=self.bot.config
            )
        )

    @sync_group.command(name="all", description="Re-sync every linked member. Can take a while.")
    @app_commands.guild_only()
    async def sync_all(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            await interaction.edit_original_response(
                embed=theme.error("Use this in a server.", config=self.bot.config)
            )
            return
        started = time.monotonic()
        links = await self.bot.linking.list_links()
        synced = 0
        missing = 0
        for linked in links:
            member = guild.get_member(int(linked["discord_id"]))
            if member is None:
                missing += 1
                continue
            await self.bot.luckperms.reconcile(member, linked)
            synced += 1
        elapsed = round(time.monotonic() - started, 1)
        await interaction.edit_original_response(
            embed=theme.success(
                f"Reconciled **{synced}** linked member(s) in **{elapsed}s**.\n"
                f"Members no longer in the server: **{missing}**",
                title="LuckPerms sync finished",
                config=self.bot.config,
            )
        )

    @app_commands.command(name="linkinfo", description="Show the Minecraft link of a member.")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to inspect")
    async def linkinfo(
        self, interaction: discord.Interaction, member: discord.Member
    ) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        linked = await self.bot.linking.get_link(member.id)
        if not linked:
            await interaction.response.send_message(
                embed=theme.info(f"{member.mention} has no linked account.", config=self.bot.config),
                ephemeral=True,
            )
            return
        e = theme.embed(title="🔗 Link information", config=self.bot.config)
        e.add_field(name="Discord", value=f"{member.mention} (`{member.id}`)", inline=False)
        e.add_field(name="Minecraft", value=f"**{linked['minecraft_name']}**", inline=True)
        e.add_field(name="UUID", value=f"`{linked['minecraft_uuid']}`", inline=False)
        e.add_field(name="Linked at", value=theme.ts(ui._dt(linked.get("created_at"))), inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="rifted", description="Show RIFTED FFA bot diagnostics.")
    @app_commands.guild_only()
    async def rifted(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        linked_count = 0
        report_counts = {"new": 0, "in_progress": 0, "unfinished": 0, "resolved": 0}
        ticket_counts = {"open": 0, "claimed": 0, "closed": 0}
        try:
            linked_count = len(await self.bot.linking.list_links())
            report_counts.update(await self.bot.reports.counts())
            ticket_counts.update(await self.bot.tickets.counts())
        except Exception:
            log.exception("Could not collect diagnostics")

        mc = await self.bot.minecraft.status(force=True)
        e = theme.embed(title="🟣 RIFTED FFA • Diagnostics", config=self.bot.config)
        e.add_field(name="Uptime", value=self.bot.uptime, inline=True)
        e.add_field(name="Latency", value=f"{round(self.bot.latency * 1000)} ms", inline=True)
        e.add_field(name="Guilds", value=str(len(self.bot.guilds)), inline=True)
        e.add_field(
            name="Minecraft",
            value=(
                f"🟢 Online • {mc.player_ratio}"
                if mc.online
                else "🔴 Offline"
            ),
            inline=True,
        )
        e.add_field(name="Linked accounts", value=str(linked_count), inline=True)
        e.add_field(
            name="API",
            value=f"`{self.bot.config.api_host}:{self.bot.config.api_port}`",
            inline=True,
        )
        e.add_field(
            name="Reports",
            value=(
                f"🆕 {report_counts.get('new', 0)} new • "
                f"🔧 {report_counts.get('in_progress', 0)} in progress • "
                f"⏸️ {report_counts.get('unfinished', 0)} unfinished • "
                f"✅ {report_counts.get('resolved', 0)} resolved"
            ),
            inline=False,
        )
        e.add_field(
            name="Tickets",
            value=(
                f"🟡 {ticket_counts.get('open', 0)} open • "
                f"🟣 {ticket_counts.get('claimed', 0)} claimed • "
                f"⚫ {ticket_counts.get('closed', 0)} closed"
            ),
            inline=False,
        )
        await interaction.edit_original_response(embed=e)


async def setup(bot) -> None:
    await bot.add_cog(AdminCog(bot))

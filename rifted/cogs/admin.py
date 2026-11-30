from __future__ import annotations

import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

from .. import theme, ui
from ..services.luckperms import GROUP_RE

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

    @sync_group.command(name="add", description="Map a Discord role to a LuckPerms group.")
    @app_commands.guild_only()
    @app_commands.describe(
        role="Discord role to map",
        group="LuckPerms group name, for example vip",
    )
    async def add_mapping(
        self, interaction: discord.Interaction, role: discord.Role, group: str
    ) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        group = group.strip()
        if not GROUP_RE.fullmatch(group):
            await interaction.response.send_message(
                embed=theme.error(
                    "LuckPerms group names may only contain letters, numbers, `_`, `.` and `-` "
                    "(max 64 characters).",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return
        if role.is_default():
            await interaction.response.send_message(
                embed=theme.error(
                    "The @everyone role cannot be mapped.", config=self.bot.config
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.bot.luckperms.add_mapping(role.id, group, interaction.user.id)
        except Exception:
            log.exception("Could not save role mapping")
            await interaction.edit_original_response(
                embed=theme.error(
                    "Could not save the mapping. Check the bot logs.",
                    config=self.bot.config,
                )
            )
            return

        synced = await self.bot.luckperms.reconcile_members(role.members)
        await interaction.edit_original_response(
            embed=theme.success(
                f"Saved mapping {role.mention} → `{group}`.\n"
                f"Synced **{synced}** linked member(s) that have this role.\n"
                "Run `/rolesync all` for a full server resync.",
                title="Role mapping saved",
                config=self.bot.config,
            )
        )

    @sync_group.command(name="remove", description="Remove a Discord role to LuckPerms mapping.")
    @app_commands.guild_only()
    @app_commands.describe(
        role="Discord role whose mapping should be removed",
        group="Optional: only remove this LuckPerms group",
    )
    async def remove_mapping(
        self,
        interaction: discord.Interaction,
        role: discord.Role,
        group: str | None = None,
    ) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        group = group.strip() if group else None
        if group and not GROUP_RE.fullmatch(group):
            await interaction.response.send_message(
                embed=theme.error("Invalid LuckPerms group name.", config=self.bot.config),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            removed = await self.bot.luckperms.remove_mapping(role.id, group)
        except Exception:
            log.exception("Could not remove role mapping")
            await interaction.edit_original_response(
                embed=theme.error(
                    "Could not remove the mapping. Check the bot logs.",
                    config=self.bot.config,
                )
            )
            return

        env_groups = {
            mapping.group
            for mapping in self.bot.luckperms.env_mappings_for_role(role.id)
        }
        if not removed:
            if env_groups:
                text = (
                    f"{role.mention} is mapped from `.env` (`ROLE_MAPPINGS` / `MOD_ROLE_IDS`), "
                    "so it cannot be removed here. Edit `.env` and restart the bot."
                )
            else:
                text = f"No Discord-managed mapping found for {role.mention}."
            await interaction.edit_original_response(
                embed=theme.warning(text, config=self.bot.config)
            )
            return

        holders = await self.bot.luckperms.group_holder_ids(removed)
        members = [interaction.guild.get_member(discord_id) for discord_id in holders]
        synced = await self.bot.luckperms.reconcile_members(
            member for member in members if member is not None
        )
        text = (
            f"Removed {role.mention} → "
            + ", ".join(f"`{name}`" for name in removed)
            + f".\nReconciled **{synced}** affected linked member(s)."
        )
        still_env = sorted(env_groups & set(removed))
        if still_env:
            text += (
                "\n\n⚠️ These groups are still mapped from `.env`: "
                + ", ".join(f"`{name}`" for name in still_env)
                + ". Edit `.env` and restart the bot to remove them completely."
            )
        await interaction.edit_original_response(
            embed=theme.success(
                text, title="Role mapping removed", config=self.bot.config
            )
        )

    @sync_group.command(name="list", description="List Discord role to LuckPerms mappings.")
    @app_commands.guild_only()
    async def list_mappings(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction):
            await interaction.response.send_message(
                embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        lines: list[str] = []
        for mapping in self.bot.config.role_mappings:
            role = interaction.guild.get_role(mapping.role_id)
            role_text = role.mention if role else f"`{mapping.role_id}` (missing role)"
            lines.append(f"{role_text} → `{mapping.group}` · `.env`")

        for row in await self.bot.luckperms.mapping_rows():
            try:
                role_id = int(row["discord_role_id"])
            except (KeyError, TypeError, ValueError):
                continue
            role = interaction.guild.get_role(role_id)
            role_text = role.mention if role else f"`{role_id}` (missing role)"
            lines.append(f"{role_text} → `{row.get('group_name', '?')}` · Discord")

        description = (
            "\n".join(lines)
            if lines
            else "No mappings yet. Add one with `/rolesync add`."
        )
        if len(description) > 4000:
            description = description[:3990] + "\n…"
        await interaction.edit_original_response(
            embed=theme.embed(
                title="🔁 Role → LuckPerms mappings",
                description=description,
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

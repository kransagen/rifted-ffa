from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import theme, ui
from ..services.linking import LinkError
from ..theme import ts_relative
from ..utils import timefmt

log = logging.getLogger(__name__)


class LinkModal(discord.ui.Modal, title="Link your Minecraft account"):
    username: discord.ui.TextInput = discord.ui.TextInput(
        label="Minecraft username",
        placeholder="Exactly as you type it when joining",
        min_length=3,
        max_length=16,
    )

    def __init__(self, bot):
        super().__init__(custom_id="link:modal", timeout=300)
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        name = str(self.username.value).strip()
        try:
            pending = await self.bot.linking.start(interaction.user.id, name)
        except LinkError as exc:
            await interaction.edit_original_response(
                embed=theme.error(str(exc), title="Could not start linking", config=self.bot.config)
            )
            return
        except Exception:
            log.exception("Unexpected error in link modal")
            await interaction.edit_original_response(
                embed=theme.error(
                    "Something went wrong while contacting the database. Please try again.",
                    config=self.bot.config,
                )
            )
            return

        e = theme.embed(
            title="🔗 Link request created",
            description=(
                f"**Minecraft account:** `{pending.profile.name}`\n"
                f"**Your code:**\n```\n{pending.code}\n```\n"
                f"Join the server at **`{self.bot.config.mc_address}`** and run this command in chat:\n"
                f"```\n/discord link {pending.code}\n```\n"
                f"The code expires {ts_relative(pending.expires_at)}. "
                "Keep it private - it links the account to your Discord user."
            ),
            config=self.bot.config,
        )
        await interaction.edit_original_response(embed=e)


class UnlinkConfirmView(discord.ui.View):
    def __init__(self, bot, member: discord.Member, linked: dict):
        super().__init__(timeout=90)
        self.bot = bot
        self.member = member
        self.linked = linked

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.member.id:
            await interaction.response.send_message(
                embed=theme.warning("This confirmation is not for you.", config=self.bot.config),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Unlink", style=discord.ButtonStyle.danger, emoji="🔓")
    async def confirm(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        try:
            await self.bot.luckperms.remove_all(self.member, self.linked)
            await self.bot.linking.unlink(self.member.id)
            if self.bot.config.linked_role_id:
                role = self.member.guild.get_role(self.bot.config.linked_role_id)
                if role and role in self.member.roles:
                    await self.member.remove_roles(role, reason="Minecraft account unlinked")
        except Exception:
            log.exception("Could not unlink %s", self.member.id)
            await interaction.edit_original_response(
                embed=theme.error(
                    "Could not fully unlink your account. Please ask staff to check the logs.",
                    config=self.bot.config,
                ),
                view=None,
            )
            return
        await interaction.edit_original_response(
            embed=theme.success(
                f"**{self.linked['minecraft_name']}** has been unlinked from your Discord account.",
                title="Account unlinked",
                config=self.bot.config,
            ),
            view=None,
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=theme.info("Unlink cancelled.", config=self.bot.config), view=None
        )


class LinkCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.cleanup_codes.start()

    async def cog_unload(self) -> None:
        self.cleanup_codes.cancel()

    @tasks.loop(hours=6)
    async def cleanup_codes(self) -> None:
        try:
            removed = await self.bot.linking.cleanup_expired_codes()
            if removed:
                log.info("Removed %s expired link codes", removed)
        except Exception:
            log.exception("Could not clean up expired link codes")

    @cleanup_codes.before_loop
    async def before_cleanup(self) -> None:
        await self.bot.wait_until_ready()

    @app_commands.command(name="link", description="Link your Minecraft account to your Discord account.")
    @app_commands.guild_only()
    async def link(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(LinkModal(self.bot))

    @app_commands.command(name="unlink", description="Remove the link between Minecraft and Discord.")
    @app_commands.guild_only()
    async def unlink(self, interaction: discord.Interaction) -> None:
        linked = await self.bot.linking.get_link(interaction.user.id)
        if not linked:
            await interaction.response.send_message(
                embed=theme.warning(
                    "Your Discord account is not linked yet. Use `/link` first.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return
        e = theme.warning(
            f"Are you sure you want to unlink **{linked['minecraft_name']}**?\n"
            "Your linked role and synced LuckPerms groups will be removed.",
            title="Confirm unlink",
            config=self.bot.config,
        )
        await interaction.response.send_message(
            embed=e, view=UnlinkConfirmView(self.bot, interaction.user, linked), ephemeral=True
        )

    @app_commands.command(name="account", description="Show the Minecraft account linked to Discord.")
    @app_commands.guild_only()
    @app_commands.describe(user="Staff only: look up another member.")
    async def account(
        self, interaction: discord.Interaction, user: discord.Member | None = None
    ) -> None:
        target = user or interaction.user
        if user and user.id != interaction.user.id and not ui.is_staff(interaction.user, self.bot.config):
            await interaction.response.send_message(
                embed=theme.error("Only staff can look up other members.", config=self.bot.config),
                ephemeral=True,
            )
            return
        linked = await self.bot.linking.get_link(target.id)
        if not linked:
            await interaction.response.send_message(
                embed=theme.info(
                    f"{target.mention} has no linked Minecraft account."
                    + (" Use `/link` to connect one." if target.id == interaction.user.id else ""),
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return
        e = theme.embed(
            title="🔗 Linked account",
            color=theme.PURPLE,
            config=self.bot.config,
        )
        e.add_field(name="Discord", value=target.mention, inline=True)
        e.add_field(name="Minecraft", value=f"**{linked['minecraft_name']}**", inline=True)
        e.add_field(name="UUID", value=f"`{linked['minecraft_uuid']}`", inline=False)
        e.add_field(name="Linked", value=theme.ts(timefmt.parse(linked.get("created_at"))), inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if [r.id for r in before.roles] == [r.id for r in after.roles]:
            return
        if not self.bot.config.role_mappings:
            return
        linked = await self.bot.linking.get_link(after.id)
        if not linked:
            return
        changed = {r.id for r in before.roles} ^ {r.id for r in after.roles}
        await self.bot.luckperms.apply_changed_roles(after, changed, linked)


async def setup(bot) -> None:
    await bot.add_cog(LinkCog(bot))

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .. import theme, ui
from ..services.audit import ACTION_LABELS
from ..services.audit import TYPE_LABELS as AUDIT_TYPE_LABELS
from ..services.punishments import (
    TYPE_LABELS,
    PunishmentError,
    format_duration,
    parse_duration,
)

log = logging.getLogger(__name__)


PAST_TENSE = {"ban": "banned", "mute": "muted"}


class PunishmentCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def _is_staff(self, interaction: discord.Interaction) -> bool:
        return ui.is_staff(interaction.user, self.bot.config)

    async def _staff_only(self, interaction: discord.Interaction) -> bool:
        if self._is_staff(interaction):
            return True
        await interaction.response.send_message(
            embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
        )
        return False

    async def _apply(
        self,
        interaction: discord.Interaction,
        *,
        type: str,
        player: str,
        duration: str | None,
        reason: str | None,
        member: discord.Member | None,
    ) -> None:
        label, emoji, _color = TYPE_LABELS[type]
        if type == "ban":
            default = self.bot.config.default_ban_seconds or None
        else:
            default = self.bot.config.default_mute_seconds or None
        try:
            seconds = parse_duration(duration, default=default)
        except PunishmentError as exc:
            await interaction.response.send_message(
                embed=theme.error(str(exc), config=self.bot.config), ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        target_name = member.display_name if member is not None else player
        try:
            punishment = await self.bot.punishments.create(
                type=type,
                target_name=target_name,
                reason=(reason or "").strip() or "No reason provided.",
                duration_seconds=seconds,
                issued_by=str(interaction.user),
                issued_by_discord_id=interaction.user.id,
                target_discord_id=member.id if member is not None else None,
                source="discord",
            )
        except PunishmentError as exc:
            await interaction.followup.send(
                embed=theme.error(str(exc), config=self.bot.config), ephemeral=True
            )
            return
        except Exception:
            log.exception("Could not apply %s", type)
            await interaction.followup.send(
                embed=theme.error(
                    f"The {label.lower()} could not be applied. Check the bot logs.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return

        e = theme.success(
            f"**{punishment.get('target_mc_name')}** received a **{label.lower()}**.\n"
            f"**Duration:** {format_duration(seconds)}\n"
            f"**Reason:** {punishment.get('reason')}",
            title=f"{emoji} {label} applied",
            config=self.bot.config,
        )
        if punishment.get("target_discord_id"):
            e.add_field(name="Discord", value=f"<@{punishment['target_discord_id']}>", inline=True)
        e.add_field(
            name="Minecraft",
            value=(
                f"`{punishment.get('target_mc_name')}`"
                if punishment.get("target_mc_uuid")
                else "Not linked (matched by name)"
            ),
            inline=True,
        )
        await interaction.followup.send(embed=e, ephemeral=True)

    @app_commands.command(name="ban", description="Ban a player on the Minecraft server.")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.describe(
        player="Minecraft username",
        duration="Example: 1h, 7d, 2w or permanent (default: permanent)",
        reason="Why the player is being banned",
        member="Optional linked Discord member",
    )
    async def ban(
        self,
        interaction: discord.Interaction,
        player: str,
        duration: str | None = None,
        reason: str | None = None,
        member: discord.Member | None = None,
    ) -> None:
        if not await self._staff_only(interaction):
            return
        await self._apply(
            interaction,
            type="ban",
            player=player,
            duration=duration,
            reason=reason,
            member=member,
        )

    @app_commands.command(name="mute", description="Mute a player on the Minecraft server.")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(
        player="Minecraft username",
        duration="Example: 30m, 12h, 7d or permanent (default: 1h)",
        reason="Why the player is being muted",
        member="Optional linked Discord member",
    )
    async def mute(
        self,
        interaction: discord.Interaction,
        player: str,
        duration: str | None = None,
        reason: str | None = None,
        member: discord.Member | None = None,
    ) -> None:
        if not await self._staff_only(interaction):
            return
        await self._apply(
            interaction,
            type="mute",
            player=player,
            duration=duration,
            reason=reason,
            member=member,
        )

    async def _lift(
        self, interaction: discord.Interaction, *, type: str, player: str
    ) -> None:
        label, emoji, _color = TYPE_LABELS[type]
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            lifted = await self.bot.punishments.lift(
                type=type,
                target_name=player,
                lifted_by=str(interaction.user),
            )
        except Exception:
            log.exception("Could not lift %s", type)
            await interaction.followup.send(
                embed=theme.error(
                    f"The {label.lower()} could not be lifted. Check the bot logs.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return
        if not lifted:
            await interaction.followup.send(
                embed=theme.warning(
                    f"No active {label.lower()} found for **{player}**.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            embed=theme.success(
                f"**{lifted.get('target_mc_name')}** is no longer {PAST_TENSE[type]}.",
                title=f"{emoji} {label} lifted",
                config=self.bot.config,
            ),
            ephemeral=True,
        )

    @app_commands.command(name="unban", description="Lift an active Minecraft ban.")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.describe(player="Minecraft username")
    async def unban(self, interaction: discord.Interaction, player: str) -> None:
        if not await self._staff_only(interaction):
            return
        await self._lift(interaction, type="ban", player=player)

    @app_commands.command(name="unmute", description="Lift an active Minecraft mute.")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(player="Minecraft username")
    async def unmute(self, interaction: discord.Interaction, player: str) -> None:
        if not await self._staff_only(interaction):
            return
        await self._lift(interaction, type="mute", player=player)

    @app_commands.command(name="punishments", description="Show active bans and mutes.")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(player="Optional Minecraft username")
    async def punishments(
        self, interaction: discord.Interaction, player: str | None = None
    ) -> None:
        if not await self._staff_only(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        if player:
            rows = await self.bot.punishments.history_for(name=player)
        else:
            rows = await self.bot.punishments.active()
        if not rows:
            await interaction.followup.send(
                embed=theme.info(
                    "No punishments found." if not player else f"No punishments found for **{player}**.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return

        lines: list[str] = []
        for row in rows[:20]:
            if not row.get("active"):
                icon = "⚫"
            elif str(row.get("type")) == "ban":
                icon = "🔨"
            else:
                icon = "🔇"
            remaining = self.bot.punishments.remaining(row) if row.get("active") else "lifted"
            lines.append(
                f"{icon} **{str(row.get('type', '?')).title()}** • "
                f"`{row.get('target_mc_name', '?')}` • {remaining}\n"
                f"└ {str(row.get('reason', '—'))[:120]} • by {row.get('issued_by', '—')}"
            )
        await interaction.followup.send(
            embed=theme.embed(
                title=f"🛡️ Punishments{' • ' + player if player else ''}",
                description="\n".join(lines)[:4000],
                config=self.bot.config,
            ),
            ephemeral=True,
        )

    @app_commands.command(
        name="audit", description="Show the punishment audit log."
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(
        player="Optional Minecraft username",
        action="Optional action filter",
        type="Optional punishment type filter",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="Issued", value="create"),
            app_commands.Choice(name="Lifted", value="lift"),
            app_commands.Choice(name="Expired", value="expire"),
        ],
        type=[
            app_commands.Choice(name="Ban", value="ban"),
            app_commands.Choice(name="Mute", value="mute"),
            app_commands.Choice(name="Voice mute", value="voicemute"),
            app_commands.Choice(name="Freeze", value="freeze"),
            app_commands.Choice(name="Kick", value="kick"),
        ],
    )
    async def audit(
        self,
        interaction: discord.Interaction,
        player: str | None = None,
        action: app_commands.Choice[str] | None = None,
        type: app_commands.Choice[str] | None = None,
    ) -> None:
        if not await self._staff_only(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        rows = await self.bot.audit.history(
            action=action.value if action is not None else None,
            punishment_type=type.value if type is not None else None,
            name=player,
            limit=25,
        )
        if not rows:
            await interaction.followup.send(
                embed=theme.info(
                    "No audit entries found for those filters.",
                    title="Punishment audit",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return

        lines: list[str] = []
        for row in rows:
            action_key = str(row.get("action") or "update")
            action_label, action_emoji, _color = ACTION_LABELS.get(
                action_key, ("Updated", "✏️", theme.PURPLE_LIGHT)
            )
            type_key = str(row.get("punishment_type") or "unknown")
            type_label, type_emoji = AUDIT_TYPE_LABELS.get(
                type_key, (type_key.title(), "⚠️")
            )
            created = str(row.get("created_at") or "")
            when = created[:19].replace("T", " ") if created else "—"
            lines.append(
                f"{action_emoji} **{action_label} {type_emoji} {type_label}** • "
                f"`{row.get('target_mc_name', '?')}` • by {row.get('actor') or '—'}\n"
                f"└ {str(row.get('reason') or 'No reason provided.')[:120]} • "
                f"{row.get('source') or 'system'} • {when}"
            )
        await interaction.followup.send(
            embed=theme.embed(
                title=f"📋 Punishment audit{' • ' + player if player else ''}",
                description="\n".join(lines)[:4000],
                config=self.bot.config,
            ),
            ephemeral=True,
        )


async def setup(bot) -> None:
    await bot.add_cog(PunishmentCog(bot))

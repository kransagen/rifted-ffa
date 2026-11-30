from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import theme, ui
from ..minecraft import is_valid_username
from ..services.reports import ReportError

log = logging.getLogger(__name__)


def _short(text: Any, limit: int = 120) -> str:
    value = str(text or "—").replace("\n", " ")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _clip_embed(target: str, reason: str, config) -> discord.Embed:
    return theme.embed(
        title="🚨 New report • Question 1/2",
        description=(
            f"**Reported player:** `{target}`\n"
            f"**Reason:** {reason[:500]}\n\n"
            "Do you have a **clip or recording** of what happened?"
        ),
        color=theme.WARNING,
        config=config,
    )


def _voice_embed(target: str, reason: str, has_clip: bool, config) -> discord.Embed:
    return theme.embed(
        title="🚨 New report • Question 2/2",
        description=(
            f"**Reported player:** `{target}`\n"
            f"**Reason:** {reason[:500]}\n"
            f"**Has clip:** {'✅ Yes' if has_clip else '❌ No'}\n\n"
            "Do you want to discuss this report in **voice chat** with the staff team?"
        ),
        color=theme.WARNING,
        config=config,
    )


class ReportReasonModal(discord.ui.Modal):
    reason: discord.ui.TextInput = discord.ui.TextInput(
        label="What happened?",
        placeholder="Describe the situation. Include time, location and details.",
        style=discord.TextStyle.paragraph,
        min_length=3,
        max_length=1000,
    )

    def __init__(self, bot, target: str, author_id: int):
        super().__init__(
            title=f"Report {target}",
            custom_id=f"report:wiz:reason:{uuid4().hex}",
            timeout=600,
        )
        self.bot = bot
        self.target = target
        self.author_id = author_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        reason = str(self.reason.value).strip()
        await interaction.response.send_message(
            embed=_clip_embed(self.target, reason, self.bot.config),
            view=ClipQuestionView(
                self.bot,
                author_id=self.author_id,
                target=self.target,
                reason=reason,
            ),
            ephemeral=True,
        )


class ManualReportModal(discord.ui.Modal, title="Report an offline player"):
    player: discord.ui.TextInput = discord.ui.TextInput(
        label="Minecraft username",
        placeholder="Exactly as it appears on the server",
        min_length=3,
        max_length=16,
    )
    reason: discord.ui.TextInput = discord.ui.TextInput(
        label="What happened?",
        placeholder="Describe the situation. Include time and details.",
        style=discord.TextStyle.paragraph,
        min_length=3,
        max_length=1000,
    )

    def __init__(self, bot, author_id: int):
        super().__init__(custom_id=f"report:wiz:manual:{uuid4().hex}", timeout=600)
        self.bot = bot
        self.author_id = author_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        player = str(self.player.value).strip()
        if not is_valid_username(player):
            await interaction.response.send_message(
                embed=theme.error(
                    "That is not a valid Minecraft username (3-16 characters, letters, numbers or underscore).",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            embed=_clip_embed(player, str(self.reason.value).strip(), self.bot.config),
            view=ClipQuestionView(
                self.bot,
                author_id=self.author_id,
                target=player,
                reason=str(self.reason.value).strip(),
            ),
            ephemeral=True,
        )


class ClipQuestionView(discord.ui.View):
    def __init__(self, bot, *, author_id: int, target: str, reason: str):
        super().__init__(timeout=300)
        self.bot = bot
        self.author_id = author_id
        self.target = target
        self.reason = reason

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=theme.warning(
                    "This report form belongs to someone else. Run `/report` yourself.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Yes", emoji="✅", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=_voice_embed(self.target, self.reason, True, self.bot.config),
            view=VoiceQuestionView(
                self.bot,
                author_id=self.author_id,
                target=self.target,
                reason=self.reason,
                has_clip=True,
            ),
        )

    @discord.ui.button(label="No", emoji="❌", style=discord.ButtonStyle.danger)
    async def no(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=_voice_embed(self.target, self.reason, False, self.bot.config),
            view=VoiceQuestionView(
                self.bot,
                author_id=self.author_id,
                target=self.target,
                reason=self.reason,
                has_clip=False,
            ),
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=theme.info("Report cancelled. Nothing was submitted.", config=self.bot.config),
            view=None,
        )


class VoiceQuestionView(discord.ui.View):
    def __init__(
        self,
        bot,
        *,
        author_id: int,
        target: str,
        reason: str,
        has_clip: bool,
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.author_id = author_id
        self.target = target
        self.reason = reason
        self.has_clip = has_clip

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=theme.warning(
                    "This report form belongs to someone else. Run `/report` yourself.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return False
        return True

    async def _finish(self, interaction: discord.Interaction, wants_voice: bool) -> None:
        await interaction.response.defer()
        linked = await self.bot.linking.get_link(interaction.user.id)
        reporter_name = linked["minecraft_name"] if linked else str(interaction.user)
        try:
            report = await self.bot.reports.create(
                target_name=self.target,
                reason=self.reason,
                reporter_mc_name=reporter_name,
                reporter_mc_uuid=linked["minecraft_uuid"] if linked else None,
                reporter_discord_id=interaction.user.id,
                server=self.bot.config.mc_address,
                source="discord",
                has_clip=self.has_clip,
                wants_voice=wants_voice,
            )
        except ReportError as exc:
            await interaction.edit_original_response(
                embed=theme.error(str(exc), title="Report not sent", config=self.bot.config),
                view=None,
            )
            return
        except Exception:
            log.exception("Could not create Discord report")
            await interaction.edit_original_response(
                embed=theme.error(
                    "Could not send your report. Please try again or open a ticket.",
                    config=self.bot.config,
                ),
                view=None,
            )
            return

        e = theme.success(
            (
                f"Your report **{ui.report_label(report)}** against **{self.target}** was submitted.\n\n"
                f"**Status:** 🆕 New\n"
                f"**Has clip:** {'✅ Yes' if self.has_clip else '❌ No'}\n"
                f"**Wants voice chat:** {'✅ Yes' if wants_voice else '❌ No'}\n\n"
                "The staff team will review it. You will receive a DM when the status changes "
                "if your DMs are open. You can have only one open report at a time."
            ),
            title="🚨 Report received",
            config=self.bot.config,
        )
        await interaction.edit_original_response(embed=e, view=None)

    @discord.ui.button(label="Yes", emoji="✅", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await self._finish(interaction, True)

    @discord.ui.button(label="No", emoji="❌", style=discord.ButtonStyle.danger)
    async def no(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await self._finish(interaction, False)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=theme.info("Report cancelled. Nothing was submitted.", config=self.bot.config),
            view=None,
        )


class PlayerPickerView(discord.ui.View):
    def __init__(
        self,
        bot,
        *,
        author_id: int,
        names: list[str],
        linked_name: str | None,
    ):
        super().__init__(timeout=180)
        self.bot = bot
        self.author_id = author_id
        self.linked_name = linked_name
        options = [
            discord.SelectOption(label=name[:100], value=name[:100], emoji="🧑")
            for name in names[:24]
        ]
        if options:
            self.add_item(PlayerSelect(options))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=theme.warning(
                    "This player list belongs to someone else. Run `/report` yourself.",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(
        label="Type a name instead",
        emoji="⌨️",
        style=discord.ButtonStyle.secondary,
        row=1,
    )
    async def manual(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.send_modal(ManualReportModal(self.bot, self.author_id))

    @discord.ui.button(
        label="Cancel",
        style=discord.ButtonStyle.secondary,
        row=1,
    )
    async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=theme.info("Report cancelled. Nothing was submitted.", config=self.bot.config),
            view=None,
        )


class PlayerSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]):
        super().__init__(placeholder="Choose a player to report", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        assert isinstance(view, PlayerPickerView)
        target = self.values[0]
        if view.linked_name and target.lower() == view.linked_name.lower():
            await interaction.response.send_message(
                embed=theme.error("You cannot report yourself.", config=view.bot.config),
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            ReportReasonModal(view.bot, target, view.author_id)
        )


class StatusNoteModal(discord.ui.Modal):
    def __init__(self, bot, report_id: str, status: str):
        label = "Resolution" if status == "resolved" else "Rejection reason"
        super().__init__(
            title=f"Report • {label}",
            custom_id=f"report:wiz:note:{uuid4().hex}",
            timeout=600,
        )
        self.bot = bot
        self.report_id = report_id
        self.status = status
        self.note: discord.ui.TextInput = discord.ui.TextInput(
            label=label,
            placeholder="Explain the outcome. This is sent to the reporter if possible.",
            style=discord.TextStyle.paragraph,
            max_length=1000,
            required=False,
        )
        self.add_item(self.note)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await _apply_status(
            self.bot, interaction, self.report_id, self.status, str(self.note.value or "")
        )


async def _apply_status(
    bot,
    interaction: discord.Interaction,
    report_id: str,
    status: str,
    note: str,
) -> None:
    try:
        report = await bot.reports.set_status(report_id, status, interaction.user, note)
    except ReportError as exc:
        await interaction.edit_original_response(
            embed=theme.error(str(exc), config=bot.config)
        )
        return
    except Exception:
        log.exception("Could not set report status")
        await interaction.edit_original_response(
            embed=theme.error("Could not update that report.", config=bot.config)
        )
        return

    label = ui.report_label(report)
    if report.get("deleted"):
        embed = theme.success(
            f"Report **{label}** was rejected and deleted. The reporter can submit a new report.",
            title="Report rejected",
            config=bot.config,
        )
    else:
        status_label, _color, emoji = ui.report_status(report)
        embed = theme.success(
            f"Report **{label}** is now {emoji} **{status_label}**.",
            title="Report updated",
            config=bot.config,
        )
    await interaction.edit_original_response(embed=embed)


class ReportsCog(commands.Cog):
    report_group = app_commands.Group(name="reports", description="Staff report management")

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self) -> None:
        self.cleanup_archive.start()

    async def cog_unload(self) -> None:
        self.cleanup_archive.cancel()

    def _is_staff(self, interaction: discord.Interaction) -> bool:
        return ui.is_staff(interaction.user, self.bot.config)

    async def _require_staff(self, interaction: discord.Interaction) -> bool:
        if self._is_staff(interaction):
            return True
        await interaction.response.send_message(
            embed=theme.error("Staff only.", config=self.bot.config), ephemeral=True
        )
        return False

    async def _linked(self, discord_id: int) -> dict[str, Any] | None:
        return await self.bot.linking.get_link(discord_id)

    async def _online_players(self) -> list[str]:
        names: list[str] = []
        if self.bot.config.rcon_enabled:
            try:
                response = await self.bot.rcon.command("list")
                if ":" in response:
                    raw = response.split(":", 1)[1].strip()
                    if raw:
                        names = [part.strip() for part in raw.split(",") if part.strip()]
            except Exception:
                log.debug("RCON player list failed", exc_info=True)
        if not names:
            try:
                status = await self.bot.minecraft.status()
                names = list(status.player_names)
            except Exception:
                log.debug("Minecraft status player list failed", exc_info=True)
        seen: set[str] = set()
        result: list[str] = []
        for name in names:
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            result.append(name)
        return result

    def _open_report_embed(self, report: dict[str, Any]) -> discord.Embed:
        status_label, color, emoji = ui.report_status(report)
        handler = report.get("claimed_by")
        handled = f"<@{handler}>" if handler else "—"
        e = theme.embed(
            title=f"📋 You already have an open report {ui.report_label(report)}",
            description=(
                "You can have only **one open report** at a time. "
                "Wait for the staff team to resolve it before submitting another one."
            ),
            color=color,
            config=self.bot.config,
        )
        e.add_field(name="Reported player", value=f"**{report.get('target_name', '—')}**", inline=True)
        e.add_field(name="Status", value=f"{emoji} {status_label}", inline=True)
        e.add_field(name="Handled by", value=handled, inline=True)
        e.add_field(name="Reason", value=_short(report.get("reason"), 300), inline=False)
        e.add_field(name="Opened", value=theme.ts_relative(ui._dt(report.get("created_at"))), inline=False)
        if report.get("chat_channel_id"):
            e.add_field(name="Private chat", value=f"<#{report['chat_channel_id']}>", inline=False)
        return e

    async def _show_my_report(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        linked = await self._linked(interaction.user.id)
        report = await self.bot.reports.get_open_for_reporter(
            discord_id=interaction.user.id,
            uuid=linked["minecraft_uuid"] if linked else None,
        )
        if not report:
            await interaction.edit_original_response(
                embed=theme.info(
                    "You have no open report. Use `/report` to create one.",
                    config=self.bot.config,
                )
            )
            return
        await interaction.edit_original_response(
            embed=self._open_report_embed(report)
        )

    async def _report_entry(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        linked = await self._linked(interaction.user.id)
        report = await self.bot.reports.get_open_for_reporter(
            discord_id=interaction.user.id,
            uuid=linked["minecraft_uuid"] if linked else None,
        )
        if report:
            await interaction.edit_original_response(
                embed=self._open_report_embed(report)
            )
            return

        linked_name = linked["minecraft_name"] if linked else None
        names = await self._online_players()
        if linked_name:
            names = [name for name in names if name.lower() != linked_name.lower()]
        names = [name for name in names if name.lower() != str(interaction.user.name).lower()]
        if not names:
            await interaction.edit_original_response(
                embed=theme.info(
                    "No other players are online right now.\n"
                    "Use `/report player:<name>` to report an **offline** player.",
                    title="No players online",
                    config=self.bot.config,
                )
            )
            return
        await interaction.edit_original_response(
            embed=theme.embed(
                title="🚨 Report a player",
                description=(
                    "Choose an online player from the list below.\n"
                    "If the player is offline, click **Type a name instead**."
                ),
                color=theme.DANGER,
                config=self.bot.config,
            ),
            view=PlayerPickerView(
                self.bot,
                author_id=interaction.user.id,
                names=names,
                linked_name=linked_name,
            ),
        )

    async def _begin_with_player(self, interaction: discord.Interaction, player: str) -> None:
        player = (player or "").strip()
        if not is_valid_username(player):
            await interaction.response.send_message(
                embed=theme.error(
                    "That is not a valid Minecraft username (3-16 characters, letters, numbers or underscore).",
                    config=self.bot.config,
                ),
                ephemeral=True,
            )
            return

        linked = await self._linked(interaction.user.id)
        if linked and player.lower() == str(linked["minecraft_name"]).lower():
            await interaction.response.send_message(
                embed=theme.error("You cannot report yourself.", config=self.bot.config),
                ephemeral=True,
            )
            return

        report = await self.bot.reports.get_open_for_reporter(
            discord_id=interaction.user.id,
            uuid=linked["minecraft_uuid"] if linked else None,
        )
        if report:
            await interaction.response.send_message(
                embed=self._open_report_embed(report), ephemeral=True
            )
            return

        await interaction.response.send_modal(
            ReportReasonModal(self.bot, player, interaction.user.id)
        )

    # ------------------------------------------------------------------ commands
    @app_commands.guild_only()
    @app_commands.command(
        name="report",
        description="Report a player to the RIFTED FFA staff team.",
    )
    @app_commands.describe(
        player="Minecraft username. Leave empty to pick an online player from a list.",
    )
    async def report(
        self, interaction: discord.Interaction, player: str | None = None
    ) -> None:
        if player:
            await self._begin_with_player(interaction, player)
        else:
            await self._report_entry(interaction)

    @report_group.command(name="panel", description="Post the report panel in this channel.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def panel(self, interaction: discord.Interaction) -> None:
        if not await self._require_staff(interaction):
            return
        if not isinstance(interaction.channel, discord.abc.Messageable):
            await interaction.response.send_message(
                embed=theme.error("I cannot post here.", config=self.bot.config), ephemeral=True
            )
            return
        await interaction.channel.send(
            embed=ui.report_panel_embed(self.bot.config), view=ui.report_panel_view()
        )
        await interaction.response.send_message(
            embed=theme.success("Report panel posted.", config=self.bot.config), ephemeral=True
        )

    @report_group.command(name="list", description="List open reports.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    async def list_reports(self, interaction: discord.Interaction) -> None:
        if not await self._require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        rows = await self.bot.reports.list_reports(
            statuses=list(ui.OPEN_REPORT_STATUSES), limit=200
        )
        if not rows:
            await interaction.edit_original_response(
                embed=theme.success(
                    "There are no open reports. Nice and quiet.", config=self.bot.config
                )
            )
            return
        await self._send_pages(
            interaction,
            rows,
            title="🚨 Open reports",
            description=f"{len(rows)} report(s) waiting for staff.",
        )

    @report_group.command(name="archive", description="List resolved reports.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    async def archive(self, interaction: discord.Interaction) -> None:
        if not await self._require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        rows = await self.bot.reports.list_reports(
            statuses=list(ui.ARCHIVED_REPORT_STATUSES), limit=200
        )
        if not rows:
            await interaction.edit_original_response(
                embed=theme.info("The report archive is empty.", config=self.bot.config)
            )
            return
        await self._send_pages(
            interaction,
            rows,
            title="🗂️ Report archive",
            description=f"{len(rows)} resolved report(s).",
        )

    async def _send_pages(
        self,
        interaction: discord.Interaction,
        rows: list[dict[str, Any]],
        *,
        title: str,
        description: str,
    ) -> None:
        pages: list[discord.Embed] = []
        per_page = 4
        for page_index in range(0, len(rows), per_page):
            e = theme.embed(
                title=title,
                description=description,
                config=self.bot.config,
            )
            for report in rows[page_index : page_index + per_page]:
                status_label, _color, emoji = ui.report_status(report)
                handler = report.get("claimed_by")
                e.add_field(
                    name=(
                        f"{emoji} {ui.report_label(report)} • "
                        f"{report.get('target_name', '—')} • {status_label}"
                    ),
                    value=(
                        f"**Reported by:** {report.get('reporter_mc_name', '—')}\n"
                        f"**Reason:** {_short(report.get('reason'), 160)}\n"
                        f"**Handled by:** {f'<@{handler}>' if handler else '—'}\n"
                        f"**Opened:** {theme.ts_relative(ui._dt(report.get('created_at')))}"
                    ),
                    inline=False,
                )
            pages.append(e)

        if len(pages) == 1:
            await interaction.edit_original_response(embed=pages[0])
        else:
            view = ui.Paginator(pages, author_id=interaction.user.id)
            await interaction.edit_original_response(embed=pages[0], view=view)

    @report_group.command(name="view", description="Open report details.")
    @app_commands.guild_only()
    @app_commands.describe(report="Report number or ID")
    @app_commands.default_permissions(manage_messages=True)
    async def view(self, interaction: discord.Interaction, report: str) -> None:
        if not await self._require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await self.bot.reports.find(report)
        if not row:
            await interaction.edit_original_response(
                embed=theme.error("No report matches that number or ID.", config=self.bot.config)
            )
            return
        await interaction.edit_original_response(
            embed=ui.report_embed(row, self.bot.config),
            view=ui.report_actions_view(row),
        )

    @report_group.command(name="status", description="Change a report status.")
    @app_commands.guild_only()
    @app_commands.describe(report="Report number or ID", status="New status", note="Optional note for the reporter")
    @app_commands.choices(
        status=[
            app_commands.Choice(name="In Progress", value="in_progress"),
            app_commands.Choice(name="Unfinished", value="unfinished"),
            app_commands.Choice(name="Resolved", value="resolved"),
            app_commands.Choice(name="Rejected", value="rejected"),
        ]
    )
    @app_commands.default_permissions(manage_messages=True)
    async def status(
        self,
        interaction: discord.Interaction,
        report: str,
        status: app_commands.Choice[str],
        note: str = "",
    ) -> None:
        if not await self._require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await self.bot.reports.find(report)
        if not row:
            await interaction.edit_original_response(
                embed=theme.error("No report matches that number or ID.", config=self.bot.config)
            )
            return
        await _apply_status(self.bot, interaction, str(row["id"]), status.value, note)

    @report_group.command(name="close", description="Resolve a report by its number or ID.")
    @app_commands.guild_only()
    @app_commands.describe(report="Report number or ID", resolution="What was the outcome?")
    @app_commands.default_permissions(manage_messages=True)
    async def close(
        self, interaction: discord.Interaction, report: str, resolution: str
    ) -> None:
        if not await self._require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await self.bot.reports.find(report)
        if not row:
            await interaction.edit_original_response(
                embed=theme.error("No report matches that number or ID.", config=self.bot.config)
            )
            return
        await _apply_status(self.bot, interaction, str(row["id"]), "resolved", resolution)

    @report_group.command(name="chat", description="Open a private chat with the reporter.")
    @app_commands.guild_only()
    @app_commands.describe(report="Report number or ID")
    @app_commands.default_permissions(manage_messages=True)
    async def chat(self, interaction: discord.Interaction, report: str) -> None:
        if not await self._require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await self.bot.reports.find(report)
        if not row:
            await interaction.edit_original_response(
                embed=theme.error("No report matches that number or ID.", config=self.bot.config)
            )
            return
        try:
            channel = await self.bot.reports.start_chat(row, interaction.user)
        except ReportError as exc:
            await interaction.edit_original_response(
                embed=theme.error(str(exc), config=self.bot.config)
            )
            return
        await interaction.edit_original_response(
            embed=theme.success(
                f"Private report chat opened: {channel.mention}",
                config=self.bot.config,
            )
        )

    @report_group.command(name="endchat", description="Close the private chat for a report.")
    @app_commands.guild_only()
    @app_commands.describe(report="Report number or ID")
    @app_commands.default_permissions(manage_messages=True)
    async def endchat(self, interaction: discord.Interaction, report: str) -> None:
        if not await self._require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await self.bot.reports.find(report)
        if not row:
            await interaction.edit_original_response(
                embed=theme.error("No report matches that number or ID.", config=self.bot.config)
            )
            return
        if not row.get("chat_channel_id"):
            await interaction.edit_original_response(
                embed=theme.info("This report has no open private chat.", config=self.bot.config)
            )
            return
        await self.bot.reports.end_chat(row, staff=interaction.user)
        await interaction.edit_original_response(
            embed=theme.success("The report chat is closing.", config=self.bot.config)
        )

    @report_group.command(name="stats", description="Show report counters.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    async def stats(self, interaction: discord.Interaction) -> None:
        if not await self._require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        counts = await self.bot.reports.counts()
        open_total = sum(counts.get(status, 0) for status in ui.OPEN_REPORT_STATUSES)
        e = theme.embed(title="📊 Report statistics", config=self.bot.config)
        e.add_field(name="🆕 New", value=str(counts.get("new", 0)), inline=True)
        e.add_field(name="🔧 In Progress", value=str(counts.get("in_progress", 0)), inline=True)
        e.add_field(name="⏸️ Unfinished", value=str(counts.get("unfinished", 0)), inline=True)
        e.add_field(name="✅ Resolved", value=str(counts.get("resolved", 0)), inline=True)
        e.add_field(name="📂 Open total", value=str(open_total), inline=True)
        await interaction.edit_original_response(embed=e)

    # ------------------------------------------------------------------ components
    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is not discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id", "")
        if not isinstance(custom_id, str) or not custom_id.startswith("report:"):
            return
        if custom_id.startswith("report:wiz:"):
            return

        parts = custom_id.split(":")
        action = parts[1] if len(parts) > 1 else ""

        try:
            if action == "panel":
                sub = parts[2] if len(parts) > 2 else ""
                if sub == "create":
                    await self._report_entry(interaction)
                elif sub == "mine":
                    await self._show_my_report(interaction)
                return

            if action == "set" and len(parts) >= 4:
                if not await self._require_staff(interaction):
                    return
                report_id, new_status = parts[2], parts[3]
                if new_status in {"resolved", "rejected"}:
                    await interaction.response.send_modal(
                        StatusNoteModal(self.bot, report_id, new_status)
                    )
                    return
                await interaction.response.defer(ephemeral=True, thinking=True)
                await _apply_status(self.bot, interaction, report_id, new_status, "")
                return

            if action == "chat" and len(parts) >= 3:
                if not await self._require_staff(interaction):
                    return
                await interaction.response.defer(ephemeral=True, thinking=True)
                row = await self.bot.reports.get(parts[2])
                if not row:
                    await interaction.edit_original_response(
                        embed=theme.error("That report does not exist.", config=self.bot.config)
                    )
                    return
                try:
                    channel = await self.bot.reports.start_chat(row, interaction.user)
                except ReportError as exc:
                    await interaction.edit_original_response(
                        embed=theme.error(str(exc), config=self.bot.config)
                    )
                    return
                await interaction.edit_original_response(
                    embed=theme.success(
                        f"Private report chat opened: {channel.mention}",
                        config=self.bot.config,
                    )
                )
                return

            if action == "refresh" and len(parts) >= 3:
                if not await self._require_staff(interaction):
                    return
                await interaction.response.defer(ephemeral=True, thinking=True)
                row = await self.bot.reports.get(parts[2])
                if not row:
                    await interaction.edit_original_response(
                        embed=theme.error("That report does not exist.", config=self.bot.config)
                    )
                    return
                await self.bot.reports.refresh_message(row)
                await interaction.edit_original_response(
                    embed=theme.success("Report message refreshed.", config=self.bot.config)
                )
                return
        except Exception:
            log.exception("Report interaction failed: %s", custom_id)
            try:
                if interaction.response.is_done():
                    await interaction.followup.send(
                        embed=theme.error("Something went wrong.", config=self.bot.config),
                        ephemeral=True,
                    )
                else:
                    await interaction.response.send_message(
                        embed=theme.error("Something went wrong.", config=self.bot.config),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass

    # ------------------------------------------------------------------ cleanup
    @tasks.loop(hours=6)
    async def cleanup_archive(self) -> None:
        try:
            removed = await self.bot.reports.cleanup_archive(
                self.bot.config.report_archive_keep_days
            )
            if removed:
                log.info("Removed %s old archived report(s)", removed)
        except Exception:
            log.exception("Could not clean up the report archive")

    @cleanup_archive.before_loop
    async def before_cleanup(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(ReportsCog(bot))

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import discord

from .. import theme, ui
from ..config import Config
from ..db import Supabase, SupabaseError

log = logging.getLogger(__name__)

ALL_STATUSES = ("new", "in_progress", "unfinished", "resolved", "rejected")
MANUAL_STATUSES = ("in_progress", "unfinished", "resolved", "rejected")


class ReportError(RuntimeError):
    def __init__(self, message: str, *, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _channel_name(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-")
    return (cleaned or "report")[:90]


class ReportService:
    def __init__(self, config: Config, db: Supabase, bot: discord.Client):
        self.config = config
        self.db = db
        self.bot = bot
        self._tasks: set[asyncio.Task] = set()

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)

        def _done(finished: asyncio.Task) -> None:
            self._tasks.discard(finished)
            if finished.cancelled():
                return
            error = finished.exception()
            if error is not None:
                log.error("Background report task failed", exc_info=error)

        task.add_done_callback(_done)

    # ------------------------------------------------------------------ create
    async def create(
        self,
        *,
        target_name: str,
        reason: str,
        reporter_mc_name: str,
        reporter_mc_uuid: str | None = None,
        reporter_discord_id: int | None = None,
        server: str | None = None,
        source: str = "minecraft",
        has_clip: bool = False,
        wants_voice: bool = False,
    ) -> dict[str, Any]:
        target_name = (target_name or "").strip()
        reason = (reason or "").strip()
        if not target_name or len(target_name) > 32:
            raise ReportError("Enter a valid player name.")
        if reporter_mc_name and target_name.lower() == reporter_mc_name.lower():
            raise ReportError("You cannot report yourself.")
        if len(reason) < 3:
            raise ReportError("Describe the problem in at least 3 characters.")
        if len(reason) > 1000:
            reason = reason[:997] + "..."

        existing = await self.get_open_for_reporter(
            discord_id=reporter_discord_id, uuid=reporter_mc_uuid
        )
        if existing:
            label = ui.report_label(existing)
            status_label = ui.report_status(existing)[0]
            raise ReportError(
                f"You already have an open report **{label}** ({status_label}). "
                "Wait for the staff team to resolve it before submitting another one."
            )

        await self._check_cooldown(reporter_mc_uuid, reporter_discord_id)

        row = {
            "target_name": target_name,
            "reason": reason,
            "reporter_mc_name": (reporter_mc_name or "Unknown")[:32],
            "reporter_mc_uuid": reporter_mc_uuid,
            "reporter_discord_id": str(reporter_discord_id) if reporter_discord_id else None,
            "server": (server or self.config.mc_address)[:64],
            "source": source,
            "status": "new",
            "has_clip": bool(has_clip),
            "wants_voice": bool(wants_voice),
        }
        try:
            inserted = await self.db.insert("reports", row)
        except SupabaseError as exc:
            if exc.status == 409:
                existing = await self.get_open_for_reporter(
                    discord_id=reporter_discord_id, uuid=reporter_mc_uuid
                )
                if existing:
                    raise ReportError(
                        f"You already have an open report **{ui.report_label(existing)}**."
                    ) from exc
            raise
        if not inserted:
            raise ReportError("The report could not be saved. Please try again.")
        report = inserted[0]
        # Do not make the Minecraft plugin wait for the Discord round-trip.
        self._spawn(self.post_to_discord(report))
        return report

    async def _check_cooldown(
        self, reporter_uuid: str | None, reporter_discord_id: int | None
    ) -> None:
        if self.config.report_cooldown_seconds <= 0:
            return
        cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=self.config.report_cooldown_seconds)
        ).isoformat()
        if reporter_discord_id:
            params = {
                "reporter_discord_id": f"eq.{reporter_discord_id}",
                "created_at": f"gte.{cutoff}",
            }
        elif reporter_uuid:
            params = {"reporter_mc_uuid": f"eq.{reporter_uuid}", "created_at": f"gte.{cutoff}"}
        else:
            return
        rows = await self.db.select("reports", params=params, limit=1, order="created_at.desc")
        if rows:
            created = rows[0].get("created_at")
            retry_after = self.config.report_cooldown_seconds
            try:
                dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                retry_after = max(
                    1,
                    int(
                        (
                            dt + timedelta(seconds=self.config.report_cooldown_seconds)
                            - datetime.now(timezone.utc)
                        ).total_seconds()
                    ),
                )
            except Exception:
                pass
            raise ReportError(
                f"You already sent a report recently. You can report again in **{retry_after}s**.",
                retry_after=retry_after,
            )

    # ------------------------------------------------------------------ read
    async def get(self, report_id: str) -> dict[str, Any] | None:
        return await self.db.select_one("reports", params={"id": f"eq.{report_id}"})

    async def get_by_number(self, number: int) -> dict[str, Any] | None:
        return await self.db.select_one(
            "reports", params={"report_number": f"eq.{int(number)}"}
        )

    async def find(self, value: str) -> dict[str, Any] | None:
        value = str(value or "").strip().lstrip("#")
        if not value:
            return None
        if value.isdigit():
            report = await self.get_by_number(int(value))
            if report:
                return report
        if len(value) >= 32:
            return await self.get(value)
        rows = await self.db.select(
            "reports",
            params={"id": f"like.{value.lower()}%"},
            limit=1,
            order="created_at.desc",
        )
        return rows[0] if rows else None

    async def get_open_for_reporter(
        self, *, discord_id: int | None = None, uuid: str | None = None
    ) -> dict[str, Any] | None:
        base = {"status": f"in.({','.join(ui.OPEN_REPORT_STATUSES)})"}
        if discord_id:
            rows = await self.db.select(
                "reports",
                params={**base, "reporter_discord_id": f"eq.{discord_id}"},
                limit=1,
                order="created_at.desc",
            )
            if rows:
                return rows[0]
        if uuid:
            rows = await self.db.select(
                "reports",
                params={**base, "reporter_mc_uuid": f"eq.{uuid}"},
                limit=1,
                order="created_at.desc",
            )
            if rows:
                return rows[0]
        return None

    async def list_reports(
        self, *, statuses: list[str] | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {}
        if statuses:
            params["status"] = f"in.({','.join(statuses)})"
        return await self.db.select(
            "reports", params=params, limit=limit, order="created_at.desc"
        )

    async def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for status in ("new", "in_progress", "unfinished", "resolved"):
            rows = await self.db.select(
                "reports", params={"status": f"eq.{status}"}, columns="id"
            )
            result[status] = len(rows)
        return result

    # ------------------------------------------------------------------ status
    async def set_status(
        self,
        report_id: str,
        new_status: str,
        staff: discord.Member | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        if new_status not in MANUAL_STATUSES:
            raise ReportError("Unknown report status.")
        current = await self.get(report_id)
        if not current:
            raise ReportError("That report does not exist anymore.")
        if current.get("status") == new_status and new_status != "rejected":
            raise ReportError(
                f"That report already has status **{ui.report_status(current)[0]}**."
            )

        note = (note or "").strip()[:1000]
        label = ui.report_label(current)

        reopening = (
            new_status in ui.OPEN_REPORT_STATUSES
            and current.get("status") not in ui.OPEN_REPORT_STATUSES
        )
        if reopening:
            reporter_discord_id = None
            raw_discord_id = current.get("reporter_discord_id")
            if raw_discord_id:
                try:
                    reporter_discord_id = int(raw_discord_id)
                except (TypeError, ValueError):
                    reporter_discord_id = None
            other = await self.get_open_for_reporter(
                discord_id=reporter_discord_id,
                uuid=current.get("reporter_mc_uuid"),
            )
            if other and str(other.get("id")) != str(report_id):
                raise ReportError(
                    f"The reporter already has another open report "
                    f"**{ui.report_label(other)}**. Resolve it before reopening this one."
                )

        if new_status == "rejected":
            await self._notify_reporter(current, "rejected", staff, note)
            await self.end_chat(current, staff=staff, silent=True)
            await self.delete_report(current, delete_message=True)
            current["status"] = "rejected"
            current["deleted"] = True
            return current

        updates: dict[str, Any] = {
            "status": new_status,
            "claimed_by": str(staff.id) if staff else current.get("claimed_by"),
            "handler_name": (
                (staff.display_name or str(staff)) if staff else current.get("handler_name")
            ),
            "updated_at": _now(),
            "closed_at": _now() if new_status == "resolved" else None,
            "resolution": note if new_status == "resolved" else None,
        }
        if new_status == "resolved" and not updates["resolution"]:
            updates["resolution"] = "Resolved by staff."

        updated = await self.db.update("reports", {"id": f"eq.{report_id}"}, updates)
        if not updated:
            raise ReportError("That report was changed by another staff member.")
        report = updated[0]

        if new_status == "resolved":
            await self.end_chat(report, staff=staff, silent=False)
        await self._notify_reporter(report, new_status, staff, note)
        await self.refresh_message(report)
        log.info(
            "Report %s status changed to %s by %s",
            label,
            new_status,
            staff.id if staff else "system",
        )
        return report

    async def claim(self, report_id: str, staff: discord.Member) -> dict[str, Any]:
        return await self.set_status(report_id, "in_progress", staff)

    async def resolve(
        self, report_id: str, staff: discord.Member, resolution: str
    ) -> dict[str, Any]:
        return await self.set_status(report_id, "resolved", staff, resolution)

    # ------------------------------------------------------------------ chat
    async def start_chat(
        self, report: dict[str, Any], staff: discord.Member
    ) -> discord.TextChannel:
        if report.get("status") not in ui.OPEN_REPORT_STATUSES:
            raise ReportError("This report is closed. Chat can only be opened for an open report.")
        reporter_id = report.get("reporter_discord_id")
        if not reporter_id:
            raise ReportError(
                "This report was submitted in-game and the reporter is not linked to Discord. "
                "Chat is unavailable."
            )
        guild = self.bot.guild
        if guild is None:
            raise ReportError("The bot is not connected to a Discord server.")

        existing_id = report.get("chat_channel_id")
        if existing_id:
            try:
                channel = guild.get_channel(int(existing_id)) or await guild.fetch_channel(
                    int(existing_id)
                )
            except discord.HTTPException:
                channel = None
            if isinstance(channel, discord.TextChannel):
                await self._grant_chat_access(channel, staff)
                await channel.send(
                    embed=theme.info(
                        f"{staff.mention} joined the report chat.",
                        config=self.config,
                    )
                )
                return channel
            await self.db.update(
                "reports", {"id": f"eq.{report['id']}"}, {"chat_channel_id": None}
            )
            report["chat_channel_id"] = None

        try:
            reporter = guild.get_member(int(reporter_id)) or await guild.fetch_member(
                int(reporter_id)
            )
        except discord.HTTPException as exc:
            raise ReportError(
                "The reporter is no longer in this Discord server, so a private chat cannot be opened."
            ) from exc

        reports_channel = await self._get_reports_channel()
        category = None
        if isinstance(reports_channel, discord.TextChannel):
            category = reports_channel.category
        if category is None and self.config.ticket_category_id:
            candidate = guild.get_channel(self.config.ticket_category_id)
            if isinstance(candidate, discord.CategoryChannel):
                category = candidate

        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            reporter: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
                add_reactions=True,
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
                attach_files=True,
                embed_links=True,
            ),
        }
        staff_role = (
            guild.get_role(self.config.staff_role_id) if self.config.staff_role_id else None
        )
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_messages=True,
                attach_files=True,
                embed_links=True,
            )

        number = report.get("report_number") or str(report.get("id", ""))[:6]
        name = _channel_name(f"report-{number}-chat")
        try:
            channel = await guild.create_text_channel(
                name=name,
                category=category,
                overwrites=overwrites,
                topic=(
                    f"Report {ui.report_label(report)} • {report.get('target_name', '?')} • "
                    f"reporter {reporter} ({reporter.id})"
                ),
                reason=f"Report chat opened by {staff} ({staff.id})",
            )
        except discord.HTTPException as exc:
            raise ReportError(
                "I could not create the report chat. Check my Manage Channels permission."
            ) from exc

        await self.db.update(
            "reports",
            {"id": f"eq.{report['id']}"},
            {"chat_channel_id": str(channel.id)},
        )
        report["chat_channel_id"] = str(channel.id)

        e = theme.embed(
            title=f"💬 Report {ui.report_label(report)} • Private chat",
            description=(
                "This channel is private. Only the reporter, the staff team and the bot can see it.\n\n"
                f"**Reported player:** {report.get('target_name', '—')}\n"
                f"**Reporter:** {reporter.mention}\n"
                f"**Handled by:** {staff.mention}"
            ),
            color=theme.PURPLE,
            config=self.config,
        )
        await channel.send(
            content=f"{reporter.mention} {staff.mention}",
            embed=e,
            allowed_mentions=discord.AllowedMentions(users=[reporter, staff], roles=False),
        )

        if report.get("status") == "new":
            try:
                await self.set_status(
                    str(report["id"]), "in_progress", staff, "Chat started with the reporter."
                )
            except ReportError:
                log.debug("Could not move report to in_progress", exc_info=True)
        return channel

    async def end_chat(
        self,
        report: dict[str, Any],
        *,
        staff: discord.Member | None = None,
        silent: bool = False,
    ) -> None:
        channel_id = report.get("chat_channel_id")
        if not channel_id:
            return
        report["chat_channel_id"] = None
        try:
            await self.db.update(
                "reports", {"id": f"eq.{report['id']}"}, {"chat_channel_id": None}
            )
        except SupabaseError:
            log.debug("Could not clear report chat channel", exc_info=True)

        guild = self.bot.guild
        channel = guild.get_channel(int(channel_id)) if guild else None
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(int(channel_id))
            except discord.HTTPException:
                return
        if not isinstance(channel, discord.TextChannel):
            return
        if not silent:
            try:
                await channel.send(
                    embed=theme.info(
                        "This report chat was closed"
                        + (f" by {staff.mention}" if staff else "")
                        + ". The channel will be deleted in **5 seconds**.",
                        config=self.config,
                    )
                )
            except discord.HTTPException:
                pass
        self._spawn(self._delete_later(channel))

    async def _delete_later(self, channel: discord.TextChannel) -> None:
        await asyncio.sleep(5)
        try:
            await channel.delete(reason="Report chat closed")
        except discord.HTTPException:
            log.debug("Could not delete report chat channel %s", channel.id)

    async def _grant_chat_access(
        self, channel: discord.TextChannel, staff: discord.Member
    ) -> None:
        try:
            await channel.set_permissions(
                staff,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
            )
        except discord.HTTPException:
            log.debug("Could not grant report chat access to %s", staff.id, exc_info=True)

    # ------------------------------------------------------------------ discord
    async def _get_reports_channel(self) -> discord.abc.Messageable | None:
        if not self.config.reports_channel_id:
            return None
        channel = self.bot.get_channel(self.config.reports_channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(self.config.reports_channel_id)
            except discord.HTTPException:
                return None
        return channel if isinstance(channel, discord.abc.Messageable) else None

    async def post_to_discord(self, report: dict[str, Any]) -> None:
        channel = await self._get_reports_channel()
        if channel is None:
            log.warning(
                "REPORTS_CHANNEL_ID is missing or invalid - report %s is only in the database.",
                report.get("id"),
            )
            return
        try:
            await self.bot.wait_until_ready()
            message = await channel.send(
                embed=ui.report_embed(report, self.config),
                view=ui.report_actions_view(report),
            )
            await self.db.update(
                "reports",
                {"id": f"eq.{report['id']}"},
                {"discord_channel_id": str(channel.id), "discord_message_id": str(message.id)},
            )
            report["discord_channel_id"] = str(channel.id)
            report["discord_message_id"] = str(message.id)
        except Exception:
            log.exception("Could not post report %s to Discord", report.get("id"))

    async def refresh_message(self, report: dict[str, Any]) -> None:
        channel_id = report.get("discord_channel_id")
        message_id = report.get("discord_message_id")
        if not channel_id or not message_id:
            return
        try:
            channel = self.bot.get_channel(int(channel_id)) or await self.bot.fetch_channel(
                int(channel_id)
            )
            if not isinstance(channel, discord.abc.Messageable):
                return
            message = await channel.fetch_message(int(message_id))
            await message.edit(
                embed=ui.report_embed(report, self.config),
                view=ui.report_actions_view(report),
            )
        except discord.NotFound:
            return
        except Exception:
            log.exception("Could not update report message %s", report.get("id"))

    async def delete_report(
        self, report: dict[str, Any], *, delete_message: bool = True
    ) -> None:
        try:
            await self.db.delete("reports", {"id": f"eq.{report['id']}"})
        except SupabaseError:
            log.exception("Could not delete report %s", report.get("id"))
        if not delete_message:
            return
        channel_id = report.get("discord_channel_id")
        message_id = report.get("discord_message_id")
        if not channel_id or not message_id:
            return
        try:
            channel = self.bot.get_channel(int(channel_id)) or await self.bot.fetch_channel(
                int(channel_id)
            )
            if not isinstance(channel, discord.abc.Messageable):
                return
            message = await channel.fetch_message(int(message_id))
            await message.delete()
        except discord.NotFound:
            return
        except Exception:
            log.debug("Could not delete report message %s", report.get("id"), exc_info=True)

    # ------------------------------------------------------------------ notify
    async def _notify_reporter(
        self,
        report: dict[str, Any],
        status: str,
        staff: discord.Member | None,
        note: str,
    ) -> None:
        reporter_id = report.get("reporter_discord_id")
        titles = {
            "in_progress": "🔧 Your report is being handled",
            "unfinished": "⏸️ Your report is unfinished",
            "resolved": "✅ Your report was resolved",
            "rejected": "❌ Your report was rejected",
        }
        descriptions = {
            "in_progress": "A staff member is now handling your report. They may contact you for more details.",
            "unfinished": "The staff team will handle your report later. It stays open.",
            "resolved": "Thanks for reporting! You can submit a new report now.",
            "rejected": "The staff team rejected your report as invalid. You can submit a new report with `/report`.",
        }
        label, color, emoji = ui.report_status({**report, "status": status})

        if reporter_id:
            e = theme.embed(
                title=titles.get(status, "Report update"),
                description=descriptions.get(status, f"Your report status is now **{label}**."),
                color=color,
                config=self.config,
            )
            e.add_field(name="Report", value=ui.report_label(report), inline=True)
            e.add_field(name="Reported player", value=str(report.get("target_name") or "—"), inline=True)
            e.add_field(name="Status", value=f"{emoji} {label}", inline=True)
            if staff:
                e.add_field(name="Staff member", value=f"{staff.mention} ({staff})", inline=True)
            if note:
                field_name = "Resolution" if status == "resolved" else "Note"
                e.add_field(name=field_name, value=note[:1000], inline=False)
            try:
                user = self.bot.get_user(int(reporter_id)) or await self.bot.fetch_user(
                    int(reporter_id)
                )
                await user.send(embed=e)
            except Exception:
                log.debug("Could not DM report reporter %s", reporter_id, exc_info=True)

        # Tell the reporter in Minecraft too when the report is closed. This also
        # covers players who never linked their Discord account.
        if status in {"resolved", "rejected"}:
            await self._notify_in_game(report, status, note)

    async def _notify_in_game(
        self, report: dict[str, Any], status: str, note: str
    ) -> None:
        player = str(report.get("reporter_mc_name") or "").strip()
        if not player or not getattr(self.config, "rcon_enabled", False) or not getattr(
            self.config, "rcon_password", ""
        ):
            return
        label = ui.report_label(report)
        target = str(report.get("target_name") or "the reported player")
        if status == "resolved":
            headline = f"Your report {label} against {target} was resolved."
            color = "green"
        else:
            headline = f"Your report {label} against {target} was rejected."
            color = "red"
        detail = f" {note.strip()}" if note.strip() else ""
        text = f"[{self.config.bot_name}] {headline}{detail}"
        payload = json.dumps(
            {"text": text[:900], "color": color},
            ensure_ascii=False,
        )
        try:
            await self.bot.rcon.command(f"tellraw {player} {payload}")
        except Exception:
            log.debug("Could not notify %s in Minecraft about report %s", player, label, exc_info=True)

    # ------------------------------------------------------------------ archive
    async def cleanup_archive(self, keep_days: int) -> int:
        if keep_days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat()
        rows = await self.db.select(
            "reports",
            params={
                "status": "eq.resolved",
                "closed_at": f"lt.{cutoff}",
            },
            limit=500,
            order="closed_at.asc",
        )
        removed = 0
        for row in rows:
            await self.end_chat(row, silent=True)
            await self.delete_report(row, delete_message=True)
            removed += 1
        if removed:
            log.info("Removed %s archived report(s) older than %s days", removed, keep_days)
        return removed

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discord

from .. import theme, ui
from ..config import Config
from ..db import Supabase, SupabaseError
from ..utils.transcript import build_transcript

log = logging.getLogger(__name__)


class TicketError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TicketService:
    def __init__(self, config: Config, db: Supabase, bot: discord.Client):
        self.config = config
        self.db = db
        self.bot = bot

    async def get_by_channel(self, channel_id: int) -> dict[str, Any] | None:
        return await self.db.select_one("tickets", params={"channel_id": f"eq.{channel_id}"})

    async def get(self, ticket_id: str) -> dict[str, Any] | None:
        return await self.db.select_one("tickets", params={"id": f"eq.{ticket_id}"})

    async def get_open_for_user(self, user_id: int) -> dict[str, Any] | None:
        rows = await self.db.select(
            "tickets",
            params={"user_id": f"eq.{user_id}", "status": "in.(open,claimed)"},
            limit=1,
            order="created_at.desc",
        )
        return rows[0] if rows else None

    async def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for status in ("open", "claimed", "closed"):
            rows = await self.db.select(
                "tickets", params={"status": f"eq.{status}"}, columns="id"
            )
            result[status] = len(rows)
        return result

    async def create(
        self,
        *,
        guild: discord.Guild,
        user: discord.Member,
        category: str,
        subject: str,
        description: str,
    ) -> tuple[dict[str, Any], discord.TextChannel]:
        if category not in ui.TICKET_CATEGORIES:
            raise TicketError("Unknown ticket category.")
        category_id = self.config.ticket_category_for(category)
        if not category_id:
            label = ui.TICKET_CATEGORIES[category][0]
            raise TicketError(
                f"The ticket system is not configured for **{label}** yet "
                "(TICKET_CATEGORY_ID or TICKET_CATEGORY_IDS is missing)."
            )

        subject = (subject or "").strip()[:100]
        description = (description or "").strip()[:1500]
        if not subject:
            raise TicketError("Please enter a subject.")
        if len(description) < 5:
            raise TicketError("Please describe your issue in a bit more detail.")

        existing = await self.get_open_for_user(user.id)
        if existing:
            channel_id = existing.get("channel_id")
            channel = guild.get_channel(int(channel_id)) if channel_id else None
            if channel is not None:
                raise TicketError(f"You already have an open ticket: <#{channel_id}>")
            # The channel disappeared (deleted manually) or the bot crashed
            # between the database insert and channel creation. Clean it up.
            await self.db.delete("tickets", {"id": f"eq.{existing['id']}"})

        try:
            inserted = await self.db.insert(
                "tickets",
                {
                    "user_id": str(user.id),
                    "category": category,
                    "subject": subject,
                    "description": description,
                    "status": "open",
                },
            )
        except SupabaseError as exc:
            if exc.status == 409:
                existing = await self.get_open_for_user(user.id)
                if existing and existing.get("channel_id"):
                    raise TicketError(
                        f"You already have an open ticket: <#{existing['channel_id']}>"
                    ) from exc
                raise TicketError("Could not create the ticket. Please try again.") from exc
            raise

        if not inserted:
            raise TicketError("Could not create the ticket. Please try again.")
        ticket = inserted[0]

        category_obj = guild.get_channel(category_id)
        if not isinstance(category_obj, discord.CategoryChannel):
            await self.db.delete("tickets", {"id": f"eq.{ticket['id']}"})
            label = ui.TICKET_CATEGORIES[category][0]
            raise TicketError(
                f"The Discord category configured for **{label}** does not exist "
                "or is not a category. Check TICKET_CATEGORY_IDS."
            )

        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(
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
        staff_role = guild.get_role(self.config.staff_role_id) if self.config.staff_role_id else None
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_messages=True,
                attach_files=True,
                embed_links=True,
            )

        number = ticket.get("ticket_number")
        name = f"ticket-{int(number):04d}" if number is not None else f"ticket-{str(ticket['id'])[:6]}"
        try:
            channel = await guild.create_text_channel(
                name=name,
                category=category_obj,
                overwrites=overwrites,
                topic=f"Ticket #{number} • {user} ({user.id}) • {ui.TICKET_CATEGORIES[category][0]}",
                reason=f"Ticket opened by {user} ({user.id})",
            )
        except discord.HTTPException as exc:
            await self.db.delete("tickets", {"id": f"eq.{ticket['id']}"})
            log.exception("Could not create ticket channel")
            raise TicketError(
                "I could not create the ticket channel. Check my Manage Channels permission."
            ) from exc

        await self.db.update(
            "tickets", {"id": f"eq.{ticket['id']}"}, {"channel_id": str(channel.id)}
        )
        ticket["channel_id"] = str(channel.id)

        mention = f"<@&{staff_role.id}> " if staff_role else ""
        await channel.send(
            content=f"{mention}<@{user.id}> opened a ticket.",
            embed=ui.ticket_embed(ticket, self.config),
            view=ui.ticket_actions_view(ticket),
            allowed_mentions=discord.AllowedMentions(
                roles=[staff_role] if staff_role else [], users=[user], everyone=False
            ),
        )
        await self._send_category_message(channel, category)
        return ticket, channel

    async def _send_category_message(
        self, channel: discord.TextChannel, category: str
    ) -> None:
        """Post the category-specific instructions or staff application questions."""
        label = ui.TICKET_CATEGORIES.get(category, ("Ticket", "🎫", ""))[0]
        try:
            await channel.send(
                embed=theme.embed(
                    title=f"📋 {label} • What we need from you",
                    description=ui.ticket_category_message(category),
                    color=theme.PURPLE_LIGHT,
                    config=self.config,
                )
            )
        except discord.HTTPException:
            log.debug("Could not send category message for %s", category, exc_info=True)

    async def claim(self, ticket_id: str, staff: discord.Member) -> dict[str, Any]:
        updated = await self.db.update(
            "tickets",
            {"id": f"eq.{ticket_id}", "status": "eq.open"},
            {"status": "claimed", "claimed_by": str(staff.id)},
        )
        if not updated:
            current = await self.get(ticket_id)
            if not current:
                raise TicketError("That ticket does not exist anymore.")
            raise TicketError(f"That ticket is already **{current['status']}**.")
        ticket = updated[0]
        await self._refresh_ticket_message(ticket)
        return ticket

    async def _refresh_ticket_message(self, ticket: dict[str, Any]) -> None:
        channel_id = ticket.get("channel_id")
        if not channel_id:
            return
        try:
            channel = self.bot.get_channel(int(channel_id))
            if not isinstance(channel, discord.TextChannel):
                return
            async for message in channel.history(limit=15, oldest_first=True):
                if message.author.id == self.bot.user.id and message.embeds:
                    embed = message.embeds[0]
                    if embed.title and f"#{ticket.get('ticket_number')}" in embed.title:
                        new_embed = ui.ticket_embed(ticket, self.config)
                        await message.edit(embed=new_embed, view=ui.ticket_actions_view(ticket))
                        return
        except Exception:
            log.debug("Could not refresh ticket message", exc_info=True)

    async def close(
        self,
        *,
        ticket: dict[str, Any],
        channel: discord.TextChannel,
        closed_by: discord.User | discord.Member,
        reason: str,
    ) -> dict[str, Any]:
        if ticket.get("status") == "closed":
            raise TicketError("That ticket is already closed.")

        reason = (reason or "").strip()[:500] or "No reason provided."
        messages: list[discord.Message] = []
        try:
            async for message in channel.history(limit=3000, oldest_first=True):
                messages.append(message)
        except Exception:
            log.exception("Could not read ticket history for %s", channel.id)

        closed_at = _now()
        updated = await self.db.update(
            "tickets",
            {"id": f"eq.{ticket['id']}", "status": "neq.closed"},
            {
                "status": "closed",
                "closed_by": str(closed_by.id),
                "close_reason": reason,
                "closed_at": closed_at,
            },
        )
        if not updated:
            raise TicketError("That ticket was already closed.")

        ticket = updated[0]
        ticket["closed_by"] = str(closed_by.id)
        ticket["close_reason"] = reason
        ticket["closed_at"] = closed_at

        transcript_path: Path | None = None
        try:
            html_text = build_transcript(
                ticket=ticket,
                messages=messages,
                guild_name=channel.guild.name,
                brand=self.config.bot_name,
            )
            directory = self.config.data_dir / "transcripts"
            directory.mkdir(parents=True, exist_ok=True)
            transcript_path = directory / (
                f"ticket-{ticket.get('ticket_number', 'unknown')}-{int(datetime.now().timestamp())}.html"
            )
            await asyncio.to_thread(transcript_path.write_text, html_text, encoding="utf-8")
            await self.db.update(
                "tickets",
                {"id": f"eq.{ticket['id']}"},
                {"transcript_path": str(transcript_path)},
            )
            ticket["transcript_path"] = str(transcript_path)
        except Exception:
            log.exception("Could not write transcript for ticket %s", ticket.get("id"))

        await self._send_transcript(ticket, transcript_path, channel, closed_by, reason)
        await self._send_transcript_dm(ticket, transcript_path, reason)

        try:
            await channel.send(
                embed=theme.warning(
                    f"This ticket was closed by **{closed_by}**.\n> {reason}\n\n"
                    "The channel will be deleted in **5 seconds**.",
                    title="🔒 Ticket closed",
                    config=self.config,
                )
            )
            asyncio.create_task(
                self._delete_later(channel, f"Ticket closed by {closed_by} ({closed_by.id})")
            )
        except discord.HTTPException:
            log.exception("Could not delete ticket channel %s", channel.id)

        return ticket

    async def _delete_later(self, channel: discord.TextChannel, reason: str) -> None:
        await asyncio.sleep(5)
        try:
            await channel.delete(reason=reason)
        except discord.HTTPException:
            log.warning("Could not delete ticket channel %s", channel.id)

    async def _send_transcript(
        self,
        ticket: dict[str, Any],
        path: Path | None,
        channel: discord.TextChannel,
        closed_by: discord.User | discord.Member,
        reason: str,
    ) -> None:
        if not self.config.ticket_transcripts_channel_id:
            return
        try:
            target = self.bot.get_channel(self.config.ticket_transcripts_channel_id)
            if target is None:
                target = await self.bot.fetch_channel(self.config.ticket_transcripts_channel_id)
            if not isinstance(target, discord.abc.Messageable):
                return
            e = theme.embed(
                title=f"📄 Transcript • Ticket #{ticket.get('ticket_number', '—')}",
                color=theme.PURPLE_DARK,
                config=self.config,
            )
            e.add_field(name="Opened by", value=f"<@{ticket.get('user_id')}>", inline=True)
            e.add_field(name="Closed by", value=f"{closed_by.mention}", inline=True)
            e.add_field(name="Category", value=str(ticket.get("category", "—")).title(), inline=True)
            e.add_field(name="Reason", value=reason[:1000], inline=False)
            e.add_field(name="Channel", value=f"#{channel.name}", inline=False)
            exists = path is not None and await asyncio.to_thread(path.exists)
            if exists and path is not None:
                size = (await asyncio.to_thread(path.stat)).st_size
                if size <= 7 * 1024 * 1024:
                    await target.send(embed=e, file=discord.File(path, filename=path.name))
                    return
                e.add_field(name="Transcript file", value=f"Saved on the bot host: `{path}`", inline=False)
            await target.send(embed=e)
        except Exception:
            log.exception("Could not send ticket transcript to Discord")

    async def _send_transcript_dm(
        self,
        ticket: dict[str, Any],
        path: Path | None,
        reason: str,
    ) -> None:
        """DM the closed ticket transcript and offer a rating."""
        raw_user = ticket.get("user_id")
        if not raw_user:
            return
        try:
            user_id = int(raw_user)
        except (TypeError, ValueError):
            return
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
        except Exception:
            log.debug("Could not fetch ticket owner %s for transcript DM", raw_user, exc_info=True)
            return

        number = ticket.get("ticket_number", "—")
        category_label = ui.TICKET_CATEGORIES.get(
            str(ticket.get("category")), ("Ticket", "🎫", "")
        )[0]
        e = theme.embed(
            title=f"📄 Your ticket #{number} was closed",
            description=(
                f"**Category:** {category_label}\n"
                f"**Reason:** {reason[:500]}\n\n"
                "The full transcript is attached. Please rate how we handled your ticket below."
            ),
            color=theme.PURPLE_DARK,
            config=self.config,
        )
        view = ui.TicketRatingView(str(ticket["id"]))
        try:
            exists = path is not None and await asyncio.to_thread(path.exists)
            if exists and path is not None:
                size = (await asyncio.to_thread(path.stat)).st_size
                if size <= 7 * 1024 * 1024:
                    await user.send(
                        embed=e,
                        file=discord.File(path, filename=path.name),
                        view=view,
                    )
                    return
                e.add_field(
                    name="Transcript",
                    value="The transcript is too large to attach. Ask staff for a copy.",
                    inline=False,
                )
            await user.send(embed=e, view=view)
        except discord.Forbidden:
            log.info("Could not DM ticket transcript to %s - DMs are closed", user_id)
        except Exception:
            log.debug("Could not DM ticket transcript to %s", user_id, exc_info=True)

    async def rate(self, ticket_id: str, user_id: int, rating: int) -> dict[str, Any]:
        if rating not in ui.TICKET_RATING_LABELS:
            raise TicketError("Choose a rating between 1 and 5 stars.")
        ticket = await self.get(ticket_id)
        if not ticket:
            raise TicketError("That ticket does not exist anymore.")
        if str(ticket.get("user_id")) != str(user_id):
            raise TicketError("Only the ticket owner can rate this ticket.")
        existing = await self.db.select_one(
            "ticket_ratings", params={"ticket_id": f"eq.{ticket_id}"}
        )
        if existing:
            raise TicketError("You have already rated this ticket. Thank you!")
        rows = await self.db.insert(
            "ticket_ratings",
            {
                "ticket_id": ticket_id,
                "user_id": str(user_id),
                "rating": int(rating),
            },
        )
        if not rows:
            raise TicketError("Your rating could not be saved. Please try again.")
        log.info("Ticket %s rated %s/5 by %s", ticket.get("ticket_number"), rating, user_id)
        return rows[0]

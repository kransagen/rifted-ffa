from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import discord

from .. import ui
from ..config import Config
from ..db import Supabase, SupabaseError

log = logging.getLogger(__name__)

DURATION_RE = re.compile(r"^(\d+)\s*([smh])?$", re.IGNORECASE)
MAX_QUESTION_LENGTH = 200


class PollError(RuntimeError):
    """Raised when a poll action is not allowed."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def parse_duration(raw: str, *, default: int = 60, maximum: int = 3600) -> int:
    """Parse ``30s`` / ``5m`` / ``1h`` (or bare seconds) into seconds."""
    value = str(raw or "").strip().lower()
    if not value:
        return default
    match = DURATION_RE.fullmatch(value)
    if not match:
        raise PollError("Invalid duration. Use for example 30s, 5m or 1h.")
    amount = int(match.group(1))
    unit = (match.group(2) or "s").lower()
    seconds = amount * {"s": 1, "m": 60, "h": 3600}[unit]
    if seconds < 5:
        raise PollError("A poll must last at least 5 seconds.")
    if seconds > maximum:
        raise PollError(f"A poll can last at most {maximum // 60} minutes (1 hour).")
    return seconds


class PollService:
    def __init__(self, config: Config, db: Supabase, bot):
        self.config = config
        self.db = db
        self.bot = bot
        self.dirty: set[str] = set()
        self.on_vote = None

    # ------------------------------------------------------------- reading

    async def get(self, poll_id: str) -> dict[str, Any] | None:
        return await self.db.select_one("polls", params={"id": f"eq.{poll_id}"})

    async def find(self, value: str) -> dict[str, Any] | None:
        raw = str(value or "").strip()
        if not raw:
            return None
        if raw.startswith("#"):
            raw = raw[1:]
        if raw.isdigit():
            return await self.db.select_one(
                "polls", params={"poll_number": f"eq.{int(raw)}"}
            )
        return await self.get(raw)

    async def get_active(self) -> dict[str, Any] | None:
        poll = await self.db.select_one("polls", params={"active": "eq.true"})
        if not poll:
            return None
        ends_at = _dt(poll.get("ends_at"))
        if ends_at is not None and ends_at <= _now():
            await self.finish(poll["id"], status="ended")
            return None
        return poll

    async def history(self, limit: int | None = None) -> list[dict[str, Any]]:
        size = limit or self.config.poll_history_size
        size = max(1, min(int(size), self.config.poll_history_size))
        return await self.db.select(
            "polls",
            params={"status": "in.(ended,cancelled)"},
            order="poll_number.desc",
            limit=size,
        )

    async def votes(self, poll_id: str) -> list[dict[str, Any]]:
        return await self.db.select(
            "poll_votes",
            params={"poll_id": f"eq.{poll_id}"},
            order="created_at.asc",
        )

    async def state(
        self,
        poll: dict[str, Any],
        *,
        voter_key: str | None = None,
        include_votes: bool = False,
    ) -> dict[str, Any]:
        status = str(poll.get("status") or "active")
        active = bool(poll.get("active")) and status == "active"
        votes: list[dict[str, Any]] = []
        if active or include_votes or voter_key:
            votes = await self.votes(poll["id"])

        if active or include_votes:
            yes = sum(1 for row in votes if row.get("vote") is True)
            no = sum(1 for row in votes if row.get("vote") is False)
        else:
            yes = int(poll.get("yes_count") or 0)
            no = int(poll.get("no_count") or 0)

        total = yes + no
        my_vote = None
        if voter_key:
            for row in votes:
                if str(row.get("voter_key")) == voter_key:
                    my_vote = bool(row.get("vote"))
                    break

        ends_at = _dt(poll.get("ends_at"))
        seconds_left = 0
        if ends_at is not None:
            seconds_left = max(0, int((ends_at - _now()).total_seconds()))

        if total == 0:
            result = "none"
        elif yes > no:
            result = "yes"
        elif no > yes:
            result = "no"
        else:
            result = "tie"

        return {
            "id": poll["id"],
            "number": poll.get("poll_number"),
            "question": poll.get("question"),
            "created_by": poll.get("created_by"),
            "source": poll.get("source"),
            "status": status,
            "active": active,
            "live_results": bool(poll.get("live_results", True)),
            "duration_seconds": poll.get("duration_seconds"),
            "yes": yes,
            "no": no,
            "total": total,
            "yes_percent": round(100 * yes / total) if total else 0,
            "no_percent": round(100 * no / total) if total else 0,
            "seconds_left": seconds_left,
            "my_vote": my_vote,
            "result": result,
            "started_at": poll.get("started_at"),
            "ends_at": poll.get("ends_at"),
            "ended_at": poll.get("ended_at"),
        }

    # ------------------------------------------------------------- writing

    async def create(
        self,
        *,
        question: str,
        duration_seconds: int,
        created_by: str,
        created_by_discord_id: int | str | None = None,
        created_by_uuid: str | None = None,
        source: str = "minecraft",
        live_results: bool = True,
    ) -> dict[str, Any]:
        question = str(question or "").strip()
        if len(question) < 3:
            raise PollError("The question is too short.")
        if len(question) > MAX_QUESTION_LENGTH:
            raise PollError(f"The question is too long (max {MAX_QUESTION_LENGTH} characters).")
        duration = max(5, min(int(duration_seconds), self.config.poll_max_seconds))

        if await self.get_active():
            raise PollError("Another poll is already running.")

        started = _now()
        row = {
            "question": question,
            "created_by": str(created_by or "Staff"),
            "created_by_discord_id": (
                str(created_by_discord_id) if created_by_discord_id else None
            ),
            "created_by_uuid": created_by_uuid,
            "source": source,
            "duration_seconds": duration,
            "live_results": bool(live_results),
            "status": "active",
            "active": True,
            "started_at": started.isoformat(),
            "ends_at": (started + timedelta(seconds=duration)).isoformat(),
        }
        try:
            rows = await self.db.insert("polls", row)
        except SupabaseError as exc:
            if exc.status in {409, 400}:
                raise PollError("Another poll is already running.") from exc
            raise
        poll = rows[0]
        await self.post_start(poll)
        return poll

    async def vote(
        self,
        poll_id: str,
        *,
        voter_key: str,
        voter_name: str,
        source: str,
        vote: bool,
    ) -> dict[str, Any]:
        poll = await self.get(poll_id)
        if not poll:
            raise PollError("That poll does not exist.")
        if str(poll.get("status")) != "active" or not poll.get("active"):
            raise PollError("This poll has already ended.")

        row = {
            "poll_id": poll_id,
            "voter_key": voter_key,
            "voter_name": str(voter_name or "Unknown")[:64],
            "source": source,
            "vote": bool(vote),
        }
        await self.db.insert(
            "poll_votes",
            row,
            upsert=True,
            on_conflict="poll_id,voter_key",
        )
        self.dirty.add(poll_id)
        return await self.state(poll, voter_key=voter_key, include_votes=True)

    async def finish(
        self, poll_id: str, *, status: str = "ended"
    ) -> dict[str, Any] | None:
        if status not in {"ended", "cancelled"}:
            raise PollError("Invalid poll result.")
        poll = await self.get(poll_id)
        if not poll or not poll.get("active"):
            return None

        state = await self.state(poll, include_votes=True)
        patch: dict[str, Any] = {
            "status": status,
            "active": False,
            "ended_at": _now().isoformat(),
            "yes_count": state["yes"],
            "no_count": state["no"],
        }
        rows = await self.db.update(
            "polls", {"id": f"eq.{poll_id}", "active": "eq.true"}, patch
        )
        if not rows:
            return None
        finished = rows[0]
        self.dirty.discard(poll_id)
        await self.post_result(finished)
        return finished

    async def finish_active(self, *, status: str = "ended") -> dict[str, Any] | None:
        poll = await self.get_active()
        if not poll:
            return None
        return await self.finish(poll["id"], status=status)

    async def end_expired(self) -> int:
        active = await self.db.select("polls", params={"active": "eq.true"})
        ended = 0
        for poll in active:
            ends_at = _dt(poll.get("ends_at"))
            if ends_at is not None and ends_at <= _now():
                if await self.finish(poll["id"], status="ended"):
                    ended += 1
        return ended

    # ------------------------------------------------------------- discord

    async def _channel(self) -> discord.abc.Messageable | None:
        channel_id = self.config.polls_channel_id or self.config.staff_chat_channel_id
        if not channel_id:
            return None
        channel = self.bot.get_channel(channel_id)
        if channel is None and getattr(self.bot, "is_ready", lambda: False)():
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                log.debug("Could not fetch poll channel %s", channel_id, exc_info=True)
        return channel

    async def post_start(self, poll: dict[str, Any]) -> None:
        try:
            channel = await self._channel()
            if channel is None:
                return
            state = await self.state(poll)
            view = ui.poll_view(poll, on_vote=self.on_vote)
            message = await channel.send(
                embed=ui.poll_embed(poll, state=state, config=self.config),
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            try:
                self.bot.add_view(view)
            except Exception:
                log.debug("Could not register persistent poll view", exc_info=True)
            await self.db.update(
                "polls",
                {"id": f"eq.{poll['id']}"},
                {
                    "discord_channel_id": str(channel.id),
                    "discord_message_id": str(message.id),
                },
            )
            poll["discord_channel_id"] = str(channel.id)
            poll["discord_message_id"] = str(message.id)
            self.dirty.add(poll["id"])
        except Exception:
            log.exception("Could not post poll %s to Discord", poll.get("id"))

    async def refresh_message(self, poll: dict[str, Any]) -> None:
        channel_id = poll.get("discord_channel_id")
        message_id = poll.get("discord_message_id")
        if not channel_id or not message_id:
            return
        channel = self.bot.get_channel(int(channel_id))
        if channel is None:
            return
        try:
            message = await channel.fetch_message(int(message_id))
        except discord.HTTPException:
            return
        state = await self.state(poll)
        view = ui.poll_view(poll, on_vote=self.on_vote)
        try:
            await message.edit(
                embed=ui.poll_embed(poll, state=state, config=self.config),
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            log.debug("Could not refresh poll message %s", message_id, exc_info=True)

    async def post_result(self, poll: dict[str, Any]) -> None:
        try:
            await self.refresh_message(poll)
            channel = await self._channel()
            if channel is None:
                return
            state = await self.state(poll, include_votes=True)
            await channel.send(
                embed=ui.poll_result_embed(poll, state=state, config=self.config),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception:
            log.exception("Could not post poll result %s to Discord", poll.get("id"))

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord

from .. import theme
from ..config import Config
from ..db import Supabase
from ..minecraft import is_valid_username
from .stats import StatsService, previous_week_start

if TYPE_CHECKING:
    from ..bot import RiftedBot

log = logging.getLogger(__name__)

CATEGORIES = ("kills", "playtime")
LABELS = {"kills": ("⚔️ Kills", "kills"), "playtime": ("⏱️ Playtime", "minutes")}
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
CHECK_SECONDS = 300


class WeeklyService:
    """Weekly finalisation and reward delivery for kills and playtime."""

    def __init__(self, config: Config, db: Supabase, bot: RiftedBot):
        self.config = config
        self.db = db
        self.bot = bot
        self.stats: StatsService = bot.stats
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        try:
            await self.bot.wait_until_ready()
        except Exception:
            log.debug("Weekly service stopped before the bot was ready", exc_info=True)
            return
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Weekly statistics tick failed")
            await asyncio.sleep(CHECK_SECONDS)

    async def tick(self, now: datetime | None = None) -> None:
        week = previous_week_start(now)
        period = await self.db.select_one(
            "weekly_periods", params={"week_start": f"eq.{week}"}
        )
        if not period:
            await self.finalize(week)
        await self.deliver_pending()

    async def finalize(self, week: date) -> dict[str, Any]:
        """Close ``week``, queue rewards and post a short summary."""
        commands = self.config.weekly_reward_commands
        summary: dict[str, list[dict[str, Any]]] = {}

        for category in CATEGORIES:
            configured = commands.get(category, {})
            max_rank = max(configured) if configured else 3
            rows = await self.stats.top(
                sort=category,
                limit=max(3, max_rank),
                weekly=True,
                week_of=week,
            )
            summary[category] = [self._summary_row(row, category) for row in rows[:3]]

            for rank, row in enumerate(rows, start=1):
                template = configured.get(rank)
                if not template:
                    continue
                name = str(row.get("player_name") or "").strip()
                if not is_valid_username(name):
                    log.warning(
                        "Skipping weekly reward for invalid player name %r", name
                    )
                    continue
                command = self._render(template, row, category, rank, week)
                await self.db.insert(
                    "weekly_rewards",
                    {
                        "week_start": str(week),
                        "category": category,
                        "rank": rank,
                        "player_uuid": str(row.get("player_uuid") or ""),
                        "player_name": name,
                        "command": command,
                    },
                    upsert=True,
                    on_conflict="week_start,category,rank",
                )

        await self.db.insert(
            "weekly_periods",
            {"week_start": str(week), "summary": summary},
            upsert=True,
            on_conflict="week_start",
        )
        await self._announce(week, summary)
        log.info("Finalised weekly statistics for %s", week)
        return summary

    def _summary_row(self, row: dict[str, Any], category: str) -> dict[str, Any]:
        if category == "playtime":
            minutes = self._number(row.get("playtime_minutes"))
            value = self._playtime_text(minutes)
        else:
            value = f"{self._number(row.get('kills')):,} kills"
        return {
            "name": str(row.get("player_name") or "?"),
            "uuid": row.get("player_uuid"),
            "value": value,
        }

    def _render(
        self,
        template: str,
        row: dict[str, Any],
        category: str,
        rank: int,
        week: date,
    ) -> str:
        minutes = self._number(row.get("playtime_minutes"))
        value = minutes if category == "playtime" else self._number(row.get("kills"))
        replacements = {
            "%player%": str(row.get("player_name") or ""),
            "%uuid%": str(row.get("player_uuid") or ""),
            "%value%": str(value),
            "%rank%": str(rank),
            "%category%": category,
            "%week%": str(week),
            "%hours%": str(minutes // 60),
            "%minutes%": str(minutes % 60),
        }
        command = template
        for key, replacement in replacements.items():
            command = command.replace(key, replacement)
        return command.strip()

    async def deliver_pending(self, uuid: str | None = None) -> int:
        """Run queued reward commands for online players."""
        if not self.config.rcon_enabled or not self.config.rcon_password:
            return 0

        params = {"delivered": "eq.false"}
        if uuid:
            params["player_uuid"] = f"eq.{uuid}"
        try:
            rows = await self.db.select(
                "weekly_rewards",
                params=params,
                order="created_at.asc",
                limit=100,
            )
        except Exception:
            log.exception("Could not read pending weekly rewards")
            return 0
        if not rows:
            return 0

        online = await self._online_names()
        if not online:
            return 0

        delivered = 0
        for row in rows:
            name = str(row.get("player_name") or "")
            if name.casefold() not in online:
                continue
            command = str(row.get("command") or "").strip()
            if not command:
                continue
            try:
                await self.bot.rcon.command(command)
            except Exception:
                log.exception("Could not deliver weekly reward to %s", name)
                continue
            try:
                await self.db.update(
                    "weekly_rewards",
                    {"id": f"eq.{row.get('id')}"},
                    {"delivered": True, "delivered_at": datetime.now(UTC).isoformat()},
                )
            except Exception:
                log.exception("Could not mark a weekly reward as delivered")
                continue
            delivered += 1
            log.info("Delivered weekly reward to %s: %s", name, command)
        return delivered

    async def deliver_for(self, uuid: str) -> int:
        return await self.deliver_pending(uuid=uuid)

    async def _online_names(self) -> set[str]:
        try:
            response = await self.bot.rcon.command("list")
        except Exception:
            log.debug("Could not read the online player list", exc_info=True)
            return set()
        if ":" not in response:
            return set()
        raw = response.split(":", 1)[1]
        return {part.strip().casefold() for part in raw.split(",") if part.strip()}

    async def _announce(self, week: date, summary: dict[str, list[dict[str, Any]]]) -> None:
        if not any(summary.values()):
            return
        channel = await self._channel(self.config.weekly_reward_channel_id)
        if channel is None:
            return

        embed = theme.embed(
            title=f"🏆 Weekly results • {week} – {week + timedelta(days=6)}",
            description="The weekly leaderboard has been reset. Rewards are being delivered.",
            config=self.config,
        )
        for category in CATEGORIES:
            rows = summary.get(category) or []
            if not rows:
                continue
            label, _ = LABELS[category]
            lines = []
            for index, row in enumerate(rows, start=1):
                medal = MEDALS.get(index, f"`#{index}`")
                lines.append(f"{medal} **{row['name']}** — {row['value']}")
            embed.add_field(name=label, value="\n".join(lines), inline=False)

        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            log.debug("Could not post the weekly results", exc_info=True)

    async def _channel(self, channel_id: int | None) -> discord.abc.Messageable | None:
        if not channel_id:
            return None
        channel = self.bot.get_channel(channel_id)
        if channel is None and self.bot.is_ready():
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                log.debug("Could not fetch weekly channel %s", channel_id, exc_info=True)
        return channel

    @staticmethod
    def _number(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _playtime_text(minutes: int) -> str:
        hours, rest = divmod(max(0, minutes), 60)
        if hours and rest:
            return f"{hours}h {rest}m"
        if hours:
            return f"{hours}h"
        return f"{rest}m"

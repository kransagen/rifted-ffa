from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ..db import Supabase, SupabaseError

log = logging.getLogger(__name__)

SORT_COLUMNS = {
    "kills": "kills",
    "deaths": "deaths",
    "kd": "kd",
}

WEEKLY_SORT_COLUMNS = {
    **SORT_COLUMNS,
    "playtime": "playtime_minutes",
}


class StatsError(RuntimeError):
    """Raised when player statistics cannot be stored."""


def current_week_start(now: datetime | None = None) -> date:
    """Return the Monday that starts the current ISO week in UTC."""
    now = now or datetime.now(UTC)
    return now.date() - timedelta(days=now.weekday())


def previous_week_start(now: datetime | None = None) -> date:
    return current_week_start(now) - timedelta(days=7)


class StatsService:
    """Kill, death, playtime and K/D statistics shared by Discord and Minecraft."""

    def __init__(self, db: Supabase):
        self.db = db

    async def record(
        self,
        *,
        victim_uuid: str,
        victim_name: str,
        killer_uuid: str | None = None,
        killer_name: str | None = None,
    ) -> None:
        """Add a kill for the killer and a death for the victim.

        The database function ignores a missing killer and never counts a
        suicide as a kill, so every death is still stored. It also mirrors the
        counters into the current weekly bucket.
        """
        try:
            await self.db.rpc(
                "record_player_stats",
                {
                    "p_killer_uuid": killer_uuid or None,
                    "p_killer_name": killer_name or None,
                    "p_victim_uuid": victim_uuid,
                    "p_victim_name": victim_name,
                },
            )
        except SupabaseError as exc:
            log.exception("Could not record stats for %s", victim_name)
            raise StatsError("The statistics could not be saved.") from exc

    async def record_playtime(
        self, *, uuid: str, name: str, total_minutes: int
    ) -> int:
        """Store a total playtime report and add the delta to this week.

        Returns the number of minutes added to the weekly leaderboard. The
        first report for a player only establishes a baseline.
        """
        try:
            result = await self.db.rpc(
                "record_player_playtime",
                {
                    "p_uuid": uuid,
                    "p_name": name,
                    "p_total_minutes": max(0, int(total_minutes)),
                },
            )
        except SupabaseError as exc:
            log.exception("Could not record playtime for %s", name)
            raise StatsError("The playtime could not be saved.") from exc
        try:
            return int(result or 0)
        except (TypeError, ValueError):
            return 0

    async def get(
        self,
        *,
        uuid: str | None = None,
        name: str | None = None,
        weekly: bool = False,
        week_of: date | None = None,
    ) -> dict[str, Any] | None:
        table = "player_stats_weekly" if weekly else "player_stats"
        base: dict[str, str] = {}
        if weekly:
            base["week_start"] = f"eq.{week_of or current_week_start()}"
        if uuid:
            row = await self.db.select_one(
                table, params={**base, "player_uuid": f"eq.{uuid}"}
            )
            if row:
                return row
        if name:
            return await self.db.select_one(
                table, params={**base, "player_name": f"ilike.{name}"}
            )
        return None

    async def top(
        self,
        *,
        sort: str = "kills",
        limit: int = 10,
        weekly: bool = False,
        week_of: date | None = None,
    ) -> list[dict[str, Any]]:
        columns = WEEKLY_SORT_COLUMNS if weekly else SORT_COLUMNS
        column = columns.get(sort, "kills")
        limit = max(1, min(25, limit))
        params: dict[str, str] = {column: "gt.0"}
        if weekly:
            params["week_start"] = f"eq.{week_of or current_week_start()}"
        return await self.db.select(
            "player_stats_weekly" if weekly else "player_stats",
            params=params,
            order=f"{column}.desc",
            limit=limit,
        )

    async def count(self) -> int:
        """Return how many players have recorded stats (best effort)."""
        rows = await self.db.select("player_stats", columns="player_uuid")
        return len(rows)

    async def playtime_top(self, *, limit: int = 10) -> list[dict[str, Any]]:
        limit = max(1, min(25, limit))
        rows = await self.db.select(
            "player_playtime", order="total_minutes.desc", limit=limit
        )
        for row in rows:
            row.setdefault("playtime_minutes", row.get("total_minutes"))
        return rows

    async def get_playtime(
        self, *, uuid: str | None = None, name: str | None = None
    ) -> dict[str, Any] | None:
        if uuid:
            row = await self.db.select_one(
                "player_playtime", params={"player_uuid": f"eq.{uuid}"}
            )
            if row:
                row.setdefault("playtime_minutes", row.get("total_minutes"))
                return row
        if name:
            row = await self.db.select_one(
                "player_playtime", params={"player_name": f"ilike.{name}"}
            )
            if row:
                row.setdefault("playtime_minutes", row.get("total_minutes"))
                return row
        return None

    async def get_state(self, key: str) -> Any:
        row = await self.db.select_one("bot_state", params={"key": f"eq.{key}"})
        return (row or {}).get("value")

    async def set_state(self, key: str, value: Any) -> None:
        await self.db.insert(
            "bot_state",
            {"key": key, "value": value},
            upsert=True,
            on_conflict="key",
        )

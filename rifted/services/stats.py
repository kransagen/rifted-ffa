from __future__ import annotations

import logging
from typing import Any

from ..db import Supabase, SupabaseError

log = logging.getLogger(__name__)

SORT_COLUMNS = {
    "kills": "kills",
    "deaths": "deaths",
    "kd": "kd",
}


class StatsError(RuntimeError):
    """Raised when player statistics cannot be stored."""


class StatsService:
    """Kill, death and K/D statistics shared by Discord and Minecraft."""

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
        suicide as a kill, so every death is still stored.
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

    async def get(
        self,
        *,
        uuid: str | None = None,
        name: str | None = None,
    ) -> dict[str, Any] | None:
        if uuid:
            row = await self.db.select_one(
                "player_stats", params={"player_uuid": f"eq.{uuid}"}
            )
            if row:
                return row
        if name:
            return await self.db.select_one(
                "player_stats", params={"player_name": f"ilike.{name}"}
            )
        return None

    async def top(self, *, sort: str = "kills", limit: int = 10) -> list[dict[str, Any]]:
        column = SORT_COLUMNS.get(sort, "kills")
        limit = max(1, min(25, limit))
        return await self.db.select(
            "player_stats", order=f"{column}.desc", limit=limit
        )

    async def count(self) -> int:
        """Return how many players have recorded stats (best effort)."""
        rows = await self.db.select("player_stats", columns="player_uuid")
        return len(rows)

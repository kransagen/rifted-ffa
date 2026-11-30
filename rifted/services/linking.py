from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from ..config import Config
from ..db import Supabase, SupabaseError
from ..minecraft import MinecraftProfile, MinecraftService, PlayerLookupError

log = logging.getLogger(__name__)

# No 0/O, 1/I/L to keep codes easy to read and type in Minecraft chat.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


class LinkError(RuntimeError):
    """A user-facing linking error."""


def generate_code(length: int = 6) -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))


@dataclass
class PendingLink:
    code: str
    profile: MinecraftProfile
    expires_at: datetime


class LinkingService:
    def __init__(self, config: Config, db: Supabase, minecraft: MinecraftService):
        self.config = config
        self.db = db
        self.minecraft = minecraft

    async def get_link(self, discord_id: int) -> dict[str, Any] | None:
        return await self.db.select_one(
            "discord_links", params={"discord_id": f"eq.{discord_id}"}
        )

    async def get_link_by_uuid(self, minecraft_uuid: str) -> dict[str, Any] | None:
        return await self.db.select_one(
            "discord_links", params={"minecraft_uuid": f"eq.{minecraft_uuid}"}
        )

    async def list_links(self) -> list[dict[str, Any]]:
        return await self.db.select("discord_links", order="created_at.asc")

    async def start(self, discord_id: int, minecraft_name: str) -> PendingLink:
        existing = await self.get_link(discord_id)
        if existing:
            raise LinkError(
                f"Your Discord account is already linked to **{existing['minecraft_name']}**. "
                "Use `/unlink` first if you want to link a different account."
            )

        try:
            profile = await self.minecraft.lookup_player(minecraft_name)
        except PlayerLookupError as exc:
            raise LinkError(str(exc)) from exc

        other = await self.get_link_by_uuid(profile.uuid)
        if other and other["discord_id"] != str(discord_id):
            raise LinkError(
                f"**{profile.name}** is already linked to another Discord account. "
                "Ask a staff member if this is a mistake."
            )

        # Remove stale codes for this user.
        await self.db.delete("link_codes", {"discord_id": f"eq.{discord_id}"})

        expires_at = datetime.now(timezone.utc) + timedelta(
            seconds=self.config.link_code_ttl_seconds
        )
        for _ in range(5):
            code = generate_code()
            try:
                await self.db.insert(
                    "link_codes",
                    {
                        "code": code,
                        "discord_id": str(discord_id),
                        "minecraft_uuid": profile.uuid,
                        "minecraft_name": profile.name,
                        "expires_at": expires_at.isoformat(),
                    },
                )
                return PendingLink(code=code, profile=profile, expires_at=expires_at)
            except SupabaseError as exc:
                if exc.status == 409:
                    continue
                raise
        raise LinkError("Could not generate a unique link code. Please try again.")

    async def confirm(self, code: str, minecraft_uuid: str, minecraft_name: str) -> dict[str, Any]:
        code = (code or "").strip().upper()
        if not code:
            raise LinkError("Missing link code.")

        row = await self.db.select_one("link_codes", params={"code": f"eq.{code}"})
        if not row:
            raise LinkError("Invalid or expired link code. Run `/link` in Discord to get a new one.")

        expires_at = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
        if expires_at < datetime.now(timezone.utc) or row.get("consumed"):
            await self.db.delete("link_codes", {"code": f"eq.{code}"})
            raise LinkError("That link code has expired. Run `/link` in Discord to get a new one.")

        if row["minecraft_uuid"] != minecraft_uuid:
            raise LinkError(
                "This code was generated for a different Minecraft account. "
                "Run `/link` in Discord with the correct username."
            )

        discord_id = row["discord_id"]
        existing = await self.get_link(int(discord_id))
        if existing:
            raise LinkError(
                f"This Discord account is already linked to **{existing['minecraft_name']}**."
            )
        other = await self.get_link_by_uuid(minecraft_uuid)
        if other:
            raise LinkError("This Minecraft account is already linked to another Discord account.")

        try:
            inserted = await self.db.insert(
                "discord_links",
                {
                    "discord_id": discord_id,
                    "minecraft_uuid": minecraft_uuid,
                    "minecraft_name": minecraft_name,
                },
            )
        except SupabaseError as exc:
            if exc.status == 409:
                raise LinkError("That account was linked a moment ago. Check `/account`.") from exc
            raise

        await self.db.delete("link_codes", {"code": f"eq.{code}"})
        return inserted[0]

    async def unlink(self, discord_id: int) -> dict[str, Any] | None:
        row = await self.get_link(discord_id)
        if not row:
            return None
        await self.db.delete("discord_links", {"discord_id": f"eq.{discord_id}"})
        return row

    async def cleanup_expired_codes(self) -> int:
        now = datetime.now(timezone.utc).isoformat()
        removed = await self.db.delete("link_codes", {"expires_at": f"lt.{now}"})
        return len(removed)

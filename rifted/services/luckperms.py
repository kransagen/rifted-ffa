from __future__ import annotations

import logging
import re
from typing import Any

import discord

from ..config import Config, RoleMapping
from ..db import Supabase, SupabaseError
from ..rcon import RconClient, RconError

log = logging.getLogger(__name__)

GROUP_RE = re.compile(r"^[a-zA-Z0-9_.\-]{1,64}$")


class LuckPermsService:
    """Keeps LuckPerms groups in sync with Discord roles over RCON."""

    def __init__(self, config: Config, rcon: RconClient, db: Supabase):
        self.config = config
        self.rcon = rcon
        self.db = db
        self._warned_disabled = False

    async def _run(self, uuid: str, group: str, action: str) -> bool:
        if not self.config.rcon_enabled:
            if not self._warned_disabled:
                log.warning("RCON is disabled - LuckPerms role sync is inactive.")
                self._warned_disabled = True
            return False
        if not GROUP_RE.fullmatch(group):
            log.error("Refusing to use invalid LuckPerms group name: %r", group)
            return False

        command = f"lp user {uuid} parent {action} {group}"
        try:
            response = await self.rcon.command(command)
            log.info("LuckPerms sync: %s -> %s %s (%s)", uuid, action, group, response.strip() or "ok")
            return True
        except RconError as exc:
            log.error("LuckPerms sync failed (%s %s %s): %s", uuid, action, group, exc)
            return False

    async def _log(
        self,
        *,
        discord_id: int,
        minecraft_name: str,
        minecraft_uuid: str,
        group: str,
        action: str,
        success: bool,
        error: str | None = None,
    ) -> None:
        try:
            await self.db.insert(
                "role_sync_log",
                {
                    "discord_id": str(discord_id),
                    "minecraft_name": minecraft_name,
                    "minecraft_uuid": minecraft_uuid,
                    "group_name": group,
                    "action": action,
                    "success": success,
                    "error": error,
                },
            )
        except SupabaseError:
            log.debug("Could not write role sync log", exc_info=True)

    async def _apply(
        self,
        member: discord.Member,
        linked: dict[str, Any],
        mapping: RoleMapping,
        *,
        add: bool,
    ) -> bool:
        action = "add" if add else "remove"
        success = await self._run(linked["minecraft_uuid"], mapping.group, action)
        await self._log(
            discord_id=member.id,
            minecraft_name=linked["minecraft_name"],
            minecraft_uuid=linked["minecraft_uuid"],
            group=mapping.group,
            action=action,
            success=success,
            error=None if success else "RCON command failed or RCON is disabled",
        )
        return success

    async def apply_changed_roles(
        self,
        member: discord.Member,
        changed_role_ids: set[int],
        linked: dict[str, Any],
    ) -> None:
        changed_groups = {
            mapping.group
            for mapping in self.config.role_mappings
            if mapping.role_id in changed_role_ids
        }
        if not changed_groups:
            return
        role_ids = {role.id for role in member.roles}
        for group in changed_groups:
            mappings = [m for m in self.config.role_mappings if m.group == group]
            desired = any(mapping.role_id in role_ids for mapping in mappings)
            await self._apply(member, linked, mappings[0], add=desired)

    async def reconcile(self, member: discord.Member, linked: dict[str, Any] | None = None) -> None:
        if linked is None:
            linked = await self.get_link(member.id)
        if not linked:
            return
        role_ids = {role.id for role in member.roles}
        groups: dict[str, list[RoleMapping]] = {}
        for mapping in self.config.role_mappings:
            groups.setdefault(mapping.group, []).append(mapping)
        for mappings in groups.values():
            desired = any(mapping.role_id in role_ids for mapping in mappings)
            await self._apply(member, linked, mappings[0], add=desired)

    async def remove_all(self, member: discord.Member, linked: dict[str, Any]) -> None:
        """Remove every bot-managed group, used when an account is unlinked."""
        seen: set[str] = set()
        for mapping in self.config.role_mappings:
            if mapping.group in seen:
                continue
            seen.add(mapping.group)
            await self._apply(member, linked, mapping, add=False)

    async def get_link(self, discord_id: int) -> dict[str, Any] | None:
        try:
            return await self.db.select_one(
                "discord_links", params={"discord_id": f"eq.{discord_id}"}
            )
        except SupabaseError:
            log.exception("Could not fetch link for %s", discord_id)
            return None

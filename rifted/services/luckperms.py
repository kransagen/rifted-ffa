from __future__ import annotations

import logging
import re
from collections.abc import Iterable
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

    async def get_mappings(self) -> list[RoleMapping]:
        """Return .env mappings merged with mappings stored in Supabase."""
        mappings = list(self.config.role_mappings)
        try:
            rows = await self.db.select("role_mappings", order="created_at.asc")
        except SupabaseError:
            log.exception("Could not load role mappings from the database")
            rows = []

        for row in rows:
            try:
                role_id = int(row.get("discord_role_id"))
            except (TypeError, ValueError):
                continue
            group = str(row.get("group_name") or "").strip()
            if group and GROUP_RE.fullmatch(group):
                mappings.append(RoleMapping(role_id, group))

        seen: set[tuple[int, str]] = set()
        result: list[RoleMapping] = []
        for mapping in mappings:
            key = (mapping.role_id, mapping.group)
            if key in seen:
                continue
            seen.add(key)
            result.append(mapping)
        return result

    async def mapping_rows(self) -> list[dict[str, Any]]:
        """Return only the mappings managed through Discord commands."""
        try:
            return await self.db.select("role_mappings", order="created_at.asc")
        except SupabaseError:
            log.exception("Could not load role mappings from the database")
            return []

    async def add_mapping(
        self, role_id: int, group: str, created_by: int | None = None
    ) -> None:
        if not GROUP_RE.fullmatch(group):
            raise ValueError("Invalid LuckPerms group name.")
        await self.db.insert(
            "role_mappings",
            {
                "discord_role_id": str(role_id),
                "group_name": group,
                "created_by": str(created_by) if created_by else None,
            },
            upsert=True,
            on_conflict="discord_role_id,group_name",
        )

    async def remove_mapping(self, role_id: int, group: str | None = None) -> list[str]:
        params = {"discord_role_id": f"eq.{role_id}"}
        if group:
            params["group_name"] = f"eq.{group}"
        rows = await self.db.select("role_mappings", params=params)
        if rows:
            await self.db.delete("role_mappings", params)
        return [
            str(row["group_name"])
            for row in rows
            if row.get("group_name") and GROUP_RE.fullmatch(str(row["group_name"]))
        ]

    def env_mappings_for_role(self, role_id: int) -> list[RoleMapping]:
        return [mapping for mapping in self.config.role_mappings if mapping.role_id == role_id]

    async def group_holder_ids(self, groups: Iterable[str]) -> set[int]:
        """Discord IDs that previously received one of the given groups."""
        valid = sorted({group for group in groups if GROUP_RE.fullmatch(group)})
        if not valid:
            return set()
        try:
            rows = await self.db.select(
                "role_sync_log",
                columns="discord_id",
                params={"group_name": f"in.({','.join(valid)})"},
            )
        except SupabaseError:
            log.exception("Could not read the role sync log")
            return set()

        ids: set[int] = set()
        for row in rows:
            try:
                ids.add(int(row["discord_id"]))
            except (KeyError, TypeError, ValueError):
                continue
        return ids

    async def _known_groups(self, discord_id: int) -> set[str]:
        try:
            rows = await self.db.select(
                "role_sync_log",
                columns="group_name",
                params={"discord_id": f"eq.{discord_id}"},
            )
        except SupabaseError:
            log.exception("Could not read the role sync log for %s", discord_id)
            return set()
        return {
            str(row["group_name"])
            for row in rows
            if row.get("group_name") and GROUP_RE.fullmatch(str(row["group_name"]))
        }

    async def apply_changed_roles(
        self,
        member: discord.Member,
        changed_role_ids: set[int],
        linked: dict[str, Any],
    ) -> None:
        mappings = await self.get_mappings()
        changed_groups = {
            mapping.group for mapping in mappings if mapping.role_id in changed_role_ids
        }
        if not changed_groups:
            return
        role_ids = {role.id for role in member.roles}
        for group in changed_groups:
            group_mappings = [mapping for mapping in mappings if mapping.group == group]
            desired = any(mapping.role_id in role_ids for mapping in group_mappings)
            await self._apply(member, linked, group_mappings[0], add=desired)

    async def reconcile(
        self, member: discord.Member, linked: dict[str, Any] | None = None
    ) -> None:
        if linked is None:
            linked = await self.get_link(member.id)
        if not linked:
            return
        role_ids = {role.id for role in member.roles}
        mappings = await self.get_mappings()
        groups: dict[str, list[RoleMapping]] = {}
        for mapping in mappings:
            groups.setdefault(mapping.group, []).append(mapping)

        desired = {
            group
            for group, group_mappings in groups.items()
            if any(mapping.role_id in role_ids for mapping in group_mappings)
        }
        known = await self._known_groups(member.id)
        for group in desired:
            await self._apply(member, linked, groups[group][0], add=True)
        for group in known - desired:
            await self._apply(member, linked, RoleMapping(0, group), add=False)

    async def reconcile_members(self, members: Iterable[discord.Member]) -> int:
        synced = 0
        for member in members:
            linked = await self.get_link(member.id)
            if not linked:
                continue
            await self.reconcile(member, linked)
            synced += 1
        return synced

    async def remove_all(self, member: discord.Member, linked: dict[str, Any]) -> None:
        """Remove every group managed by the bot, used when an account is unlinked."""
        mappings = await self.get_mappings()
        known = await self._known_groups(member.id)
        groups = {mapping.group for mapping in mappings} | known
        for group in groups:
            await self._apply(member, linked, RoleMapping(0, group), add=False)

    async def get_link(self, discord_id: int) -> dict[str, Any] | None:
        try:
            return await self.db.select_one(
                "discord_links", params={"discord_id": f"eq.{discord_id}"}
            )
        except SupabaseError:
            log.exception("Could not fetch link for %s", discord_id)
            return None

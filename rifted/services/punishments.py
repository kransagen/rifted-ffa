from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import discord

from .. import theme
from ..config import Config
from ..db import Supabase, SupabaseError
from ..minecraft import is_valid_username
from ..rcon import RconClient

log = logging.getLogger(__name__)

DURATION_RE = re.compile(r"^(\d+)\s*([smhdw])?$", re.IGNORECASE)
PERMANENT_WORDS = {"permanent", "perm", "forever", "p", "0"}

TYPE_LABELS = {
    "ban": ("Ban", "🔨", theme.DANGER),
    "mute": ("Mute", "🔇", theme.WARNING),
}

PAST_TENSE = {"ban": "banned", "mute": "muted"}


def _staff_suffix(punishment: dict[str, Any]) -> str:
    """Encodes who issued the punishment for the in-game ban screen / mute notice."""
    staff = str(punishment.get("issued_by") or "").strip()[:80]
    return f" --by={quote(staff, safe='')}" if staff else ""


class PunishmentError(RuntimeError):
    """A user-facing punishment error."""


def _now() -> datetime:
    return datetime.now(UTC)


def _dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_duration(raw: str | None, *, default: int | None = None) -> int | None:
    """Parse ``30m`` / ``12h`` / ``7d`` / ``permanent`` into seconds.

    Returns ``None`` for a permanent punishment. An empty value uses ``default``
    (``None`` = permanent).
    """
    value = str(raw or "").strip().lower()
    if not value:
        return default
    if value in PERMANENT_WORDS:
        return None
    match = DURATION_RE.fullmatch(value)
    if not match:
        raise PunishmentError(
            "Invalid duration. Use for example `30m`, `12h`, `7d`, `2w` or `permanent`."
        )
    amount = int(match.group(1))
    unit = (match.group(2) or "m").lower()
    seconds = amount * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    if seconds <= 0:
        return None
    if seconds > 10 * 365 * 86400:
        raise PunishmentError("That duration is too long.")
    return seconds


def format_duration(seconds: int | None) -> str:
    if seconds is None or seconds <= 0:
        return "Permanent"
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes and len(parts) < 2:
        parts.append(f"{minutes}m")
    if secs and not parts:
        parts.append(f"{secs}s")
    return " ".join(parts) or "0s"


def _safe_mc_name(value: Any) -> str | None:
    """Return a trimmed Minecraft username, or ``None`` when it is unsafe.

    Every RCON punishment command goes through this check so a crafted display
    name can never inject extra console commands.
    """
    name = str(value or "").strip()
    return name if is_valid_username(name) else None


class PunishmentService:
    """Bans and mutes shared by Discord and the Minecraft server."""

    def __init__(self, config: Config, db: Supabase, bot, rcon: RconClient):
        self.config = config
        self.db = db
        self.bot = bot
        self.rcon = rcon
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="rifted-punishments")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        try:
            await self.bot.wait_until_ready()
        except asyncio.CancelledError:
            return
        except Exception:
            log.debug("Punishment loop started before the bot was ready", exc_info=True)
        while True:
            try:
                await self.expire_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Could not expire punishments")
            try:
                await asyncio.sleep(self.config.punishment_check_seconds)
            except asyncio.CancelledError:
                return

    # ------------------------------------------------------------------ reading
    async def get(self, punishment_id: str) -> dict[str, Any] | None:
        return await self.db.select_one(
            "punishments", params={"id": f"eq.{punishment_id}"}
        )

    async def active(self, *, type: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, str] = {"active": "eq.true"}
        if type:
            params["type"] = f"eq.{type}"
        return await self.db.select(
            "punishments", params=params, order="created_at.desc", limit=500
        )

    async def find_active_for(
        self,
        *,
        type: str,
        mc_uuid: str | None = None,
        discord_id: str | None = None,
        name: str | None = None,
    ) -> dict[str, Any] | None:
        if mc_uuid:
            row = await self.db.select_one(
                "punishments",
                params={"active": "eq.true", "type": f"eq.{type}", "target_mc_uuid": f"eq.{mc_uuid}"},
            )
            if row:
                return row
        if discord_id:
            row = await self.db.select_one(
                "punishments",
                params={
                    "active": "eq.true",
                    "type": f"eq.{type}",
                    "target_discord_id": f"eq.{discord_id}",
                },
            )
            if row:
                return row
        if name:
            row = await self.db.select_one(
                "punishments",
                params={"active": "eq.true", "type": f"eq.{type}", "target_mc_name": f"ilike.{name}"},
            )
            if row:
                return row
        return None

    async def history_for(
        self, *, discord_id: str | None = None, mc_uuid: str | None = None, name: str | None = None
    ) -> list[dict[str, Any]]:
        if discord_id:
            return await self.db.select(
                "punishments",
                params={"target_discord_id": f"eq.{discord_id}"},
                order="created_at.desc",
                limit=25,
            )
        if mc_uuid:
            return await self.db.select(
                "punishments",
                params={"target_mc_uuid": f"eq.{mc_uuid}"},
                order="created_at.desc",
                limit=25,
            )
        if name:
            return await self.db.select(
                "punishments",
                params={"target_mc_name": f"ilike.{name}"},
                order="created_at.desc",
                limit=25,
            )
        return await self.db.select("punishments", order="created_at.desc", limit=25)

    async def active_mutes(self) -> list[dict[str, Any]]:
        """Compact list used by the Minecraft plugin to block chat."""
        rows = await self.active(type="mute")
        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "id": row.get("id"),
                    "uuid": row.get("target_mc_uuid"),
                    "name": row.get("target_mc_name"),
                    "reason": row.get("reason"),
                    "expires_at": row.get("expires_at"),
                    "staff": row.get("issued_by"),
                }
            )
        return result

    # ------------------------------------------------------------------ writing
    async def create(
        self,
        *,
        type: str,
        target_name: str,
        reason: str,
        duration_seconds: int | None,
        issued_by: str,
        issued_by_discord_id: int | str | None = None,
        target_discord_id: int | str | None = None,
        target_mc_uuid: str | None = None,
        source: str = "discord",
    ) -> dict[str, Any]:
        if type not in TYPE_LABELS:
            raise PunishmentError("Unknown punishment type.")
        target_name = (target_name or "").strip()
        if not target_name:
            raise PunishmentError("Enter a player name.")
        reason = (reason or "").strip()[:1000] or "No reason provided."

        # Resolve the linked account so Discord roles and MC commands reach the
        # right player even when only one identity was supplied.
        linked: dict[str, Any] | None = None
        if target_discord_id:
            linked = await self.bot.linking.get_link(int(target_discord_id))
        if linked is None:
            linked = await self.bot.linking.get_link_by_name(target_name)
        if linked:
            target_discord_id = target_discord_id or linked.get("discord_id")
            target_mc_uuid = target_mc_uuid or linked.get("minecraft_uuid")
            target_name = str(linked.get("minecraft_name") or target_name)

        if not is_valid_username(target_name):
            raise PunishmentError(
                "That is not a valid Minecraft username "
                "(3-16 characters, letters, numbers or underscore)."
            )

        existing = await self.find_active_for(
            type=type,
            mc_uuid=target_mc_uuid,
            discord_id=str(target_discord_id) if target_discord_id else None,
            name=None if (target_mc_uuid or target_discord_id) else target_name,
        )
        if existing:
            label = TYPE_LABELS[type][0]
            raise PunishmentError(
                f"**{target_name}** already has an active {label.lower()}. "
                "Lift it first with the matching `un...` command."
            )

        created = _now()
        expires_at = (
            (created + timedelta(seconds=duration_seconds)).isoformat()
            if duration_seconds
            else None
        )
        row = {
            "type": type,
            "target_discord_id": str(target_discord_id) if target_discord_id else None,
            "target_mc_uuid": target_mc_uuid,
            "target_mc_name": target_name[:32],
            "reason": reason,
            "issued_by": issued_by[:100],
            "issued_by_discord_id": (
                str(issued_by_discord_id) if issued_by_discord_id else None
            ),
            "source": source if source in {"discord", "minecraft", "system"} else "system",
            "active": True,
            "created_at": created.isoformat(),
            "expires_at": expires_at,
        }
        try:
            rows = await self.db.insert("punishments", row)
        except SupabaseError as exc:
            log.exception("Could not store punishment")
            raise PunishmentError("The punishment could not be saved. Check the bot logs.") from exc
        if not rows:
            raise PunishmentError("The punishment could not be saved.")
        punishment = rows[0]

        if target_discord_id:
            await self._apply_role(punishment)
        if type == "ban":
            await self._apply_mc_ban(punishment, reason)
        elif type == "mute":
            await self._apply_mc_mute(punishment, reason)
        await self._notify(punishment)
        await self._audit(
            "create",
            punishment,
            actor=issued_by,
            actor_discord_id=issued_by_discord_id,
            source=source,
            duration_seconds=duration_seconds,
        )

        label = TYPE_LABELS[type][0]
        log.info(
            "%s issued for %s by %s (%s)",
            label,
            target_name,
            issued_by,
            format_duration(duration_seconds),
        )
        return punishment

    async def lift(
        self,
        *,
        type: str,
        target_name: str | None = None,
        punishment_id: str | None = None,
        lifted_by: str,
    ) -> dict[str, Any] | None:
        if punishment_id:
            row = await self.get(punishment_id)
            if not row or not row.get("active"):
                return None
        else:
            row = await self.find_active_for(type=type, name=target_name)
            if not row:
                return None

        updated = await self.db.update(
            "punishments",
            {"id": f"eq.{row['id']}", "active": "eq.true"},
            {
                "active": False,
                "lifted_at": _now().isoformat(),
                "lifted_by": lifted_by[:100],
            },
        )
        if not updated:
            return None
        punishment = updated[0]
        await self._remove_role(punishment)
        if str(punishment.get("type")) == "ban":
            await self._lift_mc_ban(str(punishment.get("target_mc_name") or ""))
        elif str(punishment.get("type")) == "mute":
            await self._lift_mc_mute(str(punishment.get("target_mc_name") or ""))
        await self._notify_lifted(punishment, lifted_by)
        await self._audit(
            "lift",
            punishment,
            actor=lifted_by,
            duration_seconds=self._duration_seconds(punishment),
        )
        return punishment

    async def expire_due(self) -> int:
        now = _now().isoformat()
        rows = await self.db.select(
            "punishments",
            params={
                "active": "eq.true",
                "expires_at": f"lte.{now}",
            },
            order="expires_at.asc",
            limit=200,
        )
        expired = 0
        for row in rows:
            updated = await self.db.update(
                "punishments",
                {"id": f"eq.{row['id']}", "active": "eq.true"},
                {
                    "active": False,
                    "lifted_at": _now().isoformat(),
                    "lifted_by": "expiry",
                },
            )
            if not updated:
                continue
            punishment = updated[0]
            await self._remove_role(punishment)
            if str(punishment.get("type")) == "ban":
                await self._lift_mc_ban(str(punishment.get("target_mc_name") or ""))
            elif str(punishment.get("type")) == "mute":
                await self._lift_mc_mute(str(punishment.get("target_mc_name") or ""))
            await self._notify_lifted(punishment, "expiry")
            await self._audit(
                "expire",
                punishment,
                actor="system",
                source="system",
                duration_seconds=self._duration_seconds(punishment),
            )
            expired += 1
        if expired:
            log.info("Expired %s punishment(s)", expired)
        return expired

    # ------------------------------------------------------------------ roles
    async def _role_id(self, punishment: dict[str, Any]) -> int | None:
        # Mutes are enforced only in Minecraft (the plugin cancels chat), so
        # they intentionally never touch the player's Discord account.
        if str(punishment.get("type")) != "ban":
            return None
        return self.config.ban_role_id

    async def _apply_role(self, punishment: dict[str, Any]) -> None:
        role_id = await self._role_id(punishment)
        raw_user = punishment.get("target_discord_id")
        if not role_id or not raw_user:
            return
        guild = self.bot.guild
        if guild is None:
            return
        try:
            member = guild.get_member(int(raw_user)) or await guild.fetch_member(int(raw_user))
        except (discord.HTTPException, ValueError):
            log.debug("Could not find member %s for punishment role", raw_user)
            return
        role = guild.get_role(role_id)
        if role is None:
            log.warning("Punishment role %s does not exist in the server", role_id)
            return
        try:
            await member.add_roles(role, reason=f"{punishment.get('type')}: {punishment.get('reason')}")
        except discord.HTTPException:
            log.exception("Could not give punishment role to %s", member.id)
            return
        try:
            await self.db.update(
                "punishments", {"id": f"eq.{punishment['id']}"}, {"discord_role_id": str(role.id)}
            )
        except SupabaseError:
            log.debug("Could not store punishment role id", exc_info=True)

    async def _remove_role(self, punishment: dict[str, Any]) -> None:
        raw_user = punishment.get("target_discord_id")
        role_id = await self._role_id(punishment)
        if not raw_user or not role_id:
            return
        guild = self.bot.guild
        if guild is None:
            return
        try:
            member = guild.get_member(int(raw_user)) or await guild.fetch_member(int(raw_user))
        except (discord.HTTPException, ValueError):
            return
        role = guild.get_role(role_id)
        if role is None or role not in getattr(member, "roles", []):
            return
        try:
            await member.remove_roles(role, reason=f"{punishment.get('type')} lifted")
        except discord.HTTPException:
            log.exception("Could not remove punishment role from %s", member.id)

    async def _apply_mc_ban(self, punishment: dict[str, Any], reason: str) -> None:
        """Ban through the plugin so the player sees the custom ban screen."""
        name = _safe_mc_name(punishment.get("target_mc_name"))
        if not name:
            log.warning(
                "Refusing to run riftedban with an invalid username: %r",
                punishment.get("target_mc_name"),
            )
            return
        expiry_millis = 0
        expires = _dt(punishment.get("expires_at"))
        if expires is not None:
            expiry_millis = max(0, int(expires.timestamp() * 1000))
        safe_reason = re.sub(r"\s+", " ", reason or "No reason provided.").strip()
        safe_reason = safe_reason[:200] or "No reason provided."
        suffix = _staff_suffix(punishment)
        await self._mc_command(f"riftedban {name} {expiry_millis} {safe_reason}{suffix}")

    async def _lift_mc_ban(self, name: str) -> None:
        safe_name = _safe_mc_name(name)
        if not safe_name:
            log.warning("Refusing to lift a ban for an invalid username: %r", name)
            return
        # riftedunban clears the plugin cache immediately; pardon is a fallback
        # for setups where the plugin is not installed or was just updated.
        await self._mc_command(f"riftedunban {safe_name}")
        await self._mc_command(f"pardon {safe_name}")

    async def _apply_mc_mute(self, punishment: dict[str, Any], reason: str) -> None:
        """Mute through the plugin so only Minecraft chat is blocked."""
        name = _safe_mc_name(punishment.get("target_mc_name"))
        if not name:
            log.warning(
                "Refusing to run riftedmute with an invalid username: %r",
                punishment.get("target_mc_name"),
            )
            return
        expiry_millis = 0
        expires = _dt(punishment.get("expires_at"))
        if expires is not None:
            expiry_millis = max(0, int(expires.timestamp() * 1000))
        safe_reason = re.sub(r"\s+", " ", reason or "No reason provided.").strip()
        safe_reason = safe_reason[:200] or "No reason provided."
        suffix = _staff_suffix(punishment)
        await self._mc_command(f"riftedmute {name} {expiry_millis} {safe_reason}{suffix}")

    async def _lift_mc_mute(self, name: str) -> None:
        safe_name = _safe_mc_name(name)
        if not safe_name:
            log.warning("Refusing to lift a mute for an invalid username: %r", name)
            return
        await self._mc_command(f"riftedunmute {safe_name}")

    async def _mc_command(self, command: str) -> None:
        if not self.config.rcon_enabled or not self.config.rcon_password:
            log.debug("Skipping Minecraft command %r - RCON is disabled", command)
            return
        try:
            response = await self.rcon.command(command)
            log.info("RCON %s -> %s", command.split(" ", 1)[0], (response or "").strip()[:200])
        except Exception:
            log.warning("Could not run Minecraft command %r", command, exc_info=True)

    # ------------------------------------------------------------------ notify
    async def _notify(self, punishment: dict[str, Any]) -> None:
        raw_user = punishment.get("target_discord_id")
        if not raw_user:
            return
        label, emoji, color = TYPE_LABELS.get(str(punishment.get("type")), ("Punishment", "⚠️", theme.WARNING))
        e = theme.embed(
            title=f"{emoji} You were {PAST_TENSE.get(str(punishment.get('type')), 'punished')}",
            description=(
                f"**Server:** {self.config.bot_name}\n"
                f"**Reason:** {punishment.get('reason', '—')}\n"
                f"**Duration:** {self._row_duration(punishment)}"
            ),
            color=color,
            config=self.config,
        )
        e.add_field(name="Player", value=str(punishment.get("target_mc_name") or "—"), inline=True)
        e.add_field(name="Issued by", value=str(punishment.get("issued_by") or "—"), inline=True)
        try:
            user = self.bot.get_user(int(raw_user)) or await self.bot.fetch_user(int(raw_user))
            await user.send(embed=e)
        except Exception:
            log.debug("Could not DM punishment to %s", raw_user, exc_info=True)

    async def _notify_lifted(self, punishment: dict[str, Any], lifted_by: str) -> None:
        raw_user = punishment.get("target_discord_id")
        if not raw_user:
            return
        label = TYPE_LABELS.get(str(punishment.get("type")), ("Punishment",))[0]
        e = theme.success(
            f"Your **{label.lower()}** on {self.config.bot_name} was lifted.\n"
            f"**Player:** {punishment.get('target_mc_name', '—')}\n"
            f"**Lifted by:** {lifted_by}",
            title=f"{label} lifted",
            config=self.config,
        )
        try:
            user = self.bot.get_user(int(raw_user)) or await self.bot.fetch_user(int(raw_user))
            await user.send(embed=e)
        except Exception:
            log.debug("Could not DM lifted punishment to %s", raw_user, exc_info=True)

    async def _audit(
        self,
        action: str,
        punishment: dict[str, Any],
        *,
        actor: str,
        actor_discord_id: int | str | None = None,
        source: str | None = None,
        duration_seconds: int | None = None,
    ) -> None:
        audit = getattr(self.bot, "audit", None)
        if audit is None:
            return
        try:
            await audit.record(
                action=action,
                punishment_type=str(punishment.get("type") or "unknown"),
                punishment_id=punishment.get("id"),
                target_name=str(punishment.get("target_mc_name") or "?"),
                target_discord_id=punishment.get("target_discord_id"),
                target_mc_uuid=punishment.get("target_mc_uuid"),
                reason=punishment.get("reason"),
                duration_seconds=duration_seconds,
                expires_at=punishment.get("expires_at"),
                actor=actor,
                actor_discord_id=actor_discord_id,
                source=source or str(punishment.get("source") or "discord"),
            )
        except Exception:
            log.debug("Could not write the punishment audit entry", exc_info=True)

    @staticmethod
    def _duration_seconds(punishment: dict[str, Any]) -> int | None:
        expires = _dt(punishment.get("expires_at"))
        created = _dt(punishment.get("created_at"))
        if expires is None or created is None:
            return None
        return max(0, int((expires - created).total_seconds()))

    @staticmethod
    def _row_duration(punishment: dict[str, Any]) -> str:
        expires = _dt(punishment.get("expires_at"))
        created = _dt(punishment.get("created_at"))
        if expires is None:
            return "Permanent"
        if created is None:
            return format_duration(int((expires - _now()).total_seconds()))
        return format_duration(int((expires - created).total_seconds()))

    @staticmethod
    def remaining(punishment: dict[str, Any]) -> str:
        expires = _dt(punishment.get("expires_at"))
        if expires is None:
            return "Permanent"
        return format_duration(max(0, int((expires - _now()).total_seconds())))

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ConfigError(RuntimeError):
    """Raised when the environment configuration is invalid."""


def _str(name: str, default: str | None = None, *, required: bool = False) -> str:
    value = os.getenv(name)
    if value is None or not value.strip():
        if required:
            raise ConfigError(f"Missing required environment variable: {name}")
        return default or ""
    return value.strip()


def _int(name: str, default: int | None = None, *, required: bool = False) -> int | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        if required:
            raise ConfigError(f"Missing required environment variable: {name}")
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got: {raw!r}") from exc


def _ids(name: str) -> list[int]:
    raw = os.getenv(name, "")
    result: list[int] = []
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            result.append(int(chunk))
        except ValueError as exc:
            raise ConfigError(f"{name} contains a non-numeric id: {chunk!r}") from exc
    return result


def _category_ids(name: str) -> dict[str, int]:
    """Parse CATEGORY:CHANNEL_ID pairs such as general:123,player:456."""
    raw = os.getenv(name, "")
    result: dict[str, int] = {}
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" not in chunk:
            raise ConfigError(
                f"{name} must look like general:123456789012345678,player:123456789012345678"
            )
        key, value = chunk.split(":", 1)
        key = key.strip().lower()
        if not key:
            raise ConfigError(f"{name} contains an empty category name in: {chunk!r}")
        try:
            result[key] = int(value.strip())
        except ValueError as exc:
            raise ConfigError(
                f"{name} contains a non-numeric id for {key!r}: {value!r}"
            ) from exc
    return result


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _reward_commands() -> dict[str, dict[int, str]]:
    """Read WEEKLY_REWARD_<CATEGORY>_<RANK> command templates from the environment."""
    result: dict[str, dict[int, str]] = {}
    for category in ("kills", "playtime"):
        ranks: dict[int, str] = {}
        for rank in range(1, 11):
            command = _str(f"WEEKLY_REWARD_{category.upper()}_{rank}")
            if command:
                ranks[rank] = command
        if ranks:
            result[category] = ranks
    return result


def _color(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    raw = raw.lstrip("#")
    try:
        return int(raw, 16)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a hex color like #8B5CF6") from exc


@dataclass(frozen=True)
class RoleMapping:
    role_id: int
    group: str


@dataclass
class Config:
    token: str
    client_id: int | None
    guild_id: int | None

    bot_name: str
    brand_color: int
    mc_host: str
    mc_port: int
    mc_online_mode: bool
    discord_invite: str

    supabase_url: str
    supabase_key: str
    supabase_db_url: str

    rcon_enabled: bool
    rcon_host: str
    rcon_port: int
    rcon_password: str

    staff_role_id: int | None
    linked_role_id: int | None
    ban_role_id: int | None = None
    mod_role_ids: list[int] = field(default_factory=list)
    mod_group: str = "mod"
    role_mappings: list[RoleMapping] = field(default_factory=list)

    reports_channel_id: int | None = None
    audit_log_channel_id: int | None = None
    ticket_category_id: int | None = None
    ticket_category_ids: dict[str, int] = field(default_factory=dict)
    ticket_transcripts_channel_id: int | None = None
    stats_players_channel_id: int | None = None
    stats_status_channel_id: int | None = None
    stats_update_seconds: int = 300

    leaderboard_channel_id: int | None = None
    leaderboard_update_seconds: int = 600
    weekly_reward_channel_id: int | None = None
    weekly_reward_commands: dict[str, dict[int, str]] = field(default_factory=dict)

    link_reminder_enabled: bool = True
    link_reminder_channel_id: int | None = None
    link_reminder_seconds: int = 3600
    link_reminder_text: str = ""

    staff_chat_channel_id: int | None = None
    polls_channel_id: int | None = None
    giveaway_channel_id: int | None = None
    poll_default_seconds: int = 60
    poll_max_seconds: int = 3600
    poll_history_size: int = 27

    api_host: str = "127.0.0.1"
    api_port: int = 8080
    api_key: str = ""
    api_public_url: str = ""

    link_code_ttl_seconds: int = 900
    report_cooldown_seconds: int = 300
    report_archive_keep_days: int = 14

    default_mute_seconds: int = 3600
    default_ban_seconds: int = 0
    punishment_check_seconds: int = 60

    data_dir: Path = PROJECT_ROOT / "data"
    log_level: str = "INFO"

    @property
    def mc_address(self) -> str:
        if self.mc_port and self.mc_port != 25565:
            return f"{self.mc_host}:{self.mc_port}"
        return self.mc_host

    def ticket_category_for(self, category: str) -> int | None:
        """Return the Discord category id for a ticket type, with a shared fallback."""
        return self.ticket_category_ids.get(category) or self.ticket_category_id

    @classmethod
    def load(cls) -> Config:
        load_dotenv(PROJECT_ROOT / ".env")

        token = _str("DISCORD_TOKEN", required=True)
        supabase_url = _str("SUPABASE_URL", required=True).rstrip("/")
        supabase_key = _str("SUPABASE_SERVICE_KEY", required=True)
        supabase_db_url = _str("SUPABASE_DB_URL")
        if supabase_db_url and not supabase_db_url.startswith(("postgres://", "postgresql://")):
            raise ConfigError(
                "SUPABASE_DB_URL must be a Postgres connection string "
                "(postgresql://user:password@host:5432/postgres)."
            )
        api_key = _str("API_KEY", required=True)
        mc_host = _str("MC_HOST", required=True)

        if api_key in {"change-me", "changeme", "secret", "generate-a-long-random-secret"}:
            raise ConfigError("API_KEY must not be the example value. Generate a long random secret.")

        mod_role_ids = _ids("MOD_ROLE_IDS") or _ids("MOD_ROLE_ID")
        mod_group = _str("MOD_GROUP", "mod") or "mod"

        mappings: list[RoleMapping] = []
        seen: set[int] = set()

        raw_mappings = _str("ROLE_MAPPINGS")
        for chunk in raw_mappings.replace(";", ",").split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            if ":" not in chunk:
                raise ConfigError(
                    "ROLE_MAPPINGS must look like 123456789012345678:mod,987654321098765432:vip"
                )
            role_raw, group = chunk.split(":", 1)
            try:
                role_id = int(role_raw.strip())
            except ValueError as exc:
                raise ConfigError(f"Invalid role id in ROLE_MAPPINGS: {role_raw!r}") from exc
            group = group.strip()
            if not group:
                raise ConfigError(f"Missing LuckPerms group for role {role_id}")
            mappings.append(RoleMapping(role_id, group))
            seen.add(role_id)

        for role_id in mod_role_ids:
            if role_id not in seen:
                mappings.append(RoleMapping(role_id, mod_group))
                seen.add(role_id)

        data_dir = Path(_str("DATA_DIR", str(PROJECT_ROOT / "data"))).expanduser()
        ticket_category_ids = _category_ids("TICKET_CATEGORY_IDS")

        return cls(
            token=token,
            client_id=_int("DISCORD_CLIENT_ID"),
            guild_id=_int("DISCORD_GUILD_ID"),
            bot_name=_str("BOT_NAME", "RIFTED FFA") or "RIFTED FFA",
            brand_color=_color("BOT_COLOR", 0x8B5CF6),
            mc_host=mc_host,
            mc_port=_int("MC_PORT", 25565) or 25565,
            mc_online_mode=_bool("MC_ONLINE_MODE", True),
            discord_invite=_str("DISCORD_INVITE", "https://discord.gg/6Bfuw66JGF"),
            supabase_url=supabase_url,
            supabase_key=supabase_key,
            supabase_db_url=supabase_db_url,
            rcon_enabled=_bool("RCON_ENABLED", True),
            rcon_host=_str("RCON_HOST", "127.0.0.1") or "127.0.0.1",
            rcon_port=_int("RCON_PORT", 25575) or 25575,
            rcon_password=_str("RCON_PASSWORD"),
            staff_role_id=_int("STAFF_ROLE_ID"),
            linked_role_id=_int("LINKED_ROLE_ID"),
            ban_role_id=_int("BAN_ROLE_ID"),
            mod_role_ids=mod_role_ids,
            mod_group=mod_group,
            role_mappings=mappings,
            reports_channel_id=_int("REPORTS_CHANNEL_ID"),
            audit_log_channel_id=_int("AUDIT_LOG_CHANNEL_ID"),
            ticket_category_id=_int("TICKET_CATEGORY_ID"),
            ticket_category_ids=ticket_category_ids,
            ticket_transcripts_channel_id=_int("TICKET_TRANSCRIPTS_CHANNEL_ID"),
            stats_players_channel_id=_int("STATS_PLAYERS_CHANNEL_ID"),
            stats_status_channel_id=_int("STATS_STATUS_CHANNEL_ID"),
            stats_update_seconds=max(240, _int("STATS_UPDATE_SECONDS", 300) or 300),
            leaderboard_channel_id=_int("LEADERBOARD_CHANNEL_ID"),
            leaderboard_update_seconds=max(
                60, _int("LEADERBOARD_UPDATE_SECONDS", 600) or 600
            ),
            weekly_reward_channel_id=(
                _int("WEEKLY_REWARD_CHANNEL_ID") or _int("LEADERBOARD_CHANNEL_ID")
            ),
            weekly_reward_commands=_reward_commands(),
            link_reminder_enabled=_bool("LINK_REMINDER_ENABLED", True),
            link_reminder_channel_id=(
                _int("LINK_REMINDER_CHANNEL_ID") or _int("LEADERBOARD_CHANNEL_ID")
            ),
            link_reminder_seconds=max(
                300, _int("LINK_REMINDER_SECONDS", 3600) or 3600
            ),
            link_reminder_text=_str("LINK_REMINDER_TEXT"),
            staff_chat_channel_id=_int("STAFF_CHAT_CHANNEL_ID"),
            polls_channel_id=_int("POLLS_CHANNEL_ID"),
            giveaway_channel_id=_int("GIVEAWAY_CHANNEL_ID"),
            poll_default_seconds=max(5, _int("POLL_DEFAULT_SECONDS", 60) or 60),
            poll_max_seconds=min(3600, max(60, _int("POLL_MAX_SECONDS", 3600) or 3600)),
            poll_history_size=max(1, _int("POLL_HISTORY_SIZE", 27) or 27),
            api_host=_str("API_HOST", "127.0.0.1") or "127.0.0.1",
            api_port=_int("API_PORT", 8080) or 8080,
            api_key=api_key,
            api_public_url=_str("API_PUBLIC_URL").rstrip("/"),
            link_code_ttl_seconds=max(60, _int("LINK_CODE_TTL_SECONDS", 900) or 900),
            report_cooldown_seconds=max(0, _int("REPORT_COOLDOWN_SECONDS", 300) or 0),
            report_archive_keep_days=max(
                0, _int("REPORT_ARCHIVE_KEEP_DAYS", 14) or 0
            ),
            default_mute_seconds=max(
                0, _int("DEFAULT_MUTE_SECONDS", 3600) or 0
            ),
            default_ban_seconds=max(
                0, _int("DEFAULT_BAN_SECONDS", 0) or 0
            ),
            punishment_check_seconds=max(
                15, _int("PUNISHMENT_CHECK_SECONDS", 60) or 60
            ),
            data_dir=data_dir,
            log_level=_str("LOG_LEVEL", "INFO").upper() or "INFO",
        )

    def validate_for_features(self) -> list[str]:
        """Return a list of human readable warnings for optional features."""
        warnings: list[str] = []
        if not self.supabase_db_url:
            warnings.append(
                "SUPABASE_DB_URL is not set - automatic database setup is disabled. "
                "Run rifted/sql/schema.sql once in the Supabase SQL editor."
            )
        if self.rcon_enabled and not self.rcon_password:
            warnings.append("RCON_ENABLED is true but RCON_PASSWORD is empty - LuckPerms sync will fail.")
        if not self.role_mappings:
            warnings.append(
                "No role mappings in .env - use /rolesync add in Discord or set "
                "ROLE_MAPPINGS/MOD_ROLE_IDS."
            )
        if self.staff_role_id is None:
            warnings.append("STAFF_ROLE_ID is not set - staff-only commands fall back to Discord permissions.")
        if self.reports_channel_id is None:
            warnings.append("REPORTS_CHANNEL_ID is not set - reports will not be posted to Discord.")
        if self.ticket_category_id is None and not self.ticket_category_ids:
            warnings.append(
                "TICKET_CATEGORY_ID / TICKET_CATEGORY_IDS is not set - the ticket system is disabled."
            )
        if self.ticket_transcripts_channel_id is None:
            warnings.append("TICKET_TRANSCRIPTS_CHANNEL_ID is not set - transcripts will only be saved locally.")
        if self.linked_role_id is None:
            warnings.append("LINKED_ROLE_ID is not set - linked players will not get a Discord role.")
        if self.ban_role_id is None:
            warnings.append("BAN_ROLE_ID is not set - banned players will not get a Discord ban role.")
        if self.staff_chat_channel_id is None:
            warnings.append("STAFF_CHAT_CHANNEL_ID is not set - the staff chat bridge is disabled.")
        if self.polls_channel_id is None and self.staff_chat_channel_id is None:
            warnings.append("POLLS_CHANNEL_ID is not set - polls will run in game without Discord messages.")
        if self.giveaway_channel_id is None and self.polls_channel_id is None and self.staff_chat_channel_id is None:
            warnings.append("GIVEAWAY_CHANNEL_ID is not set - giveaway results will not reach Discord.")
        if self.leaderboard_channel_id is None:
            warnings.append("LEADERBOARD_CHANNEL_ID is not set - the auto-updating leaderboard is disabled.")
        if self.link_reminder_enabled and self.link_reminder_channel_id is None:
            warnings.append("LINK_REMINDER_CHANNEL_ID is not set - the link reminder is disabled.")
        if self.weekly_reward_commands and not self.rcon_enabled:
            warnings.append("Weekly rewards are configured but RCON_ENABLED is false - they cannot be delivered.")
        return warnings

    def init_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "transcripts").mkdir(parents=True, exist_ok=True)

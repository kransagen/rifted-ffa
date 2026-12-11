from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import discord
from discord import app_commands

from .. import theme

log = logging.getLogger(__name__)

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "staff_commands_fallback.json"

SNAPSHOT_KEY = "staff_commands_snapshot"

# Commands that are internal bridges or player-only noise. They are never
# useful in an A-team reference.
HIDDEN_COMMAND_NAMES = {
    "scmsg",
    "riftedban",
    "riftedunban",
    "riftedmute",
    "riftedunmute",
    "yes",
    "no",
    "icanhasbukkit",
}

# Plugin names that are never useful for staff commands.
SERVER_PLUGIN_NAMES = {
    "Server",
    "Paper",
    "Bukkit",
    "Minecraft",
    "CraftBukkit",
    "Spigot",
}

# Bukkit reports commands that are not registered as a PluginCommand with the
# plugin name "Server". The live snapshot still carries the permission node or
# the command name, so that is enough to recover the real owner.
PERMISSION_PLUGIN_PREFIXES: dict[str, str] = {
    "@mv": "Multiverse-Core",
    "worldedit": "FastAsyncWorldEdit",
    "fawe": "FastAsyncWorldEdit",
    "worldguard": "WorldGuard",
    "multiverse": "Multiverse-Core",
    "spark": "Spark",
    "fancyholograms": "FancyHolograms",
    "fancynpcs": "FancyNpcs",
    "voicechat": "voicechat",
    "lpcpro": "LPC-Pro",
    "skinsrestorer": "SkinsRestorer",
    "grim": "GrimAC",
    "authme": "AuthMe",
    "knockbacksync": "KnockbackSync",
    "axcalendar": "AxCalendar",
    "skbee": "SkBee",
    "minimotd": "MiniMOTD",
    "axinventoryrestore": "AxInventoryRestore",
    "protocol": "ProtocolLib",
    "plugman": "PlugManX",
    "maintenance": "Maintenance",
    "chocasrooms": "ChocasRooms",
    "pvpmanager": "PvPManager",
    "customenderchest": "CustomEnderChest",
}

# Commands that are registered without a permission node and need a name-based
# owner lookup. These are all part of the live RIFTED FFA server.
NAME_PLUGIN_GUESSES: dict[str, str] = {
    "region": "WorldGuard",
    "regions": "WorldGuard",
    "mv": "Multiverse-Core",
    "mvtp": "Multiverse-Core",
    "mvsetspawn": "Multiverse-Core",
    "mvp": "Multiverse-Portals",
    "spawn": "RiftedFFA",
    "find": "RiftedFFA",
    "ec": "RiftedFFA",
    "setlaunch": "RiftedFFA",
    "setspawn": "RiftedFFA",
    "atcommands": "RiftedFFA",
    "atcmd": "RiftedFFA",
    "god": "Skript",
    "ungod": "Skript",
    "slay": "Skript",
    "heal": "Skript",
    "sr": "SkinsRestorer",
    "fancynpcs": "FancyNpcs",
    "npc": "FancyNpcs",
    "npcconvert": "FancyNpcs",
    "buy": "Tebex",
    "protocol": "ProtocolLib",
    "packet": "ProtocolLib",
    "filter": "ProtocolLib",
    "packet_filter": "ProtocolLib",
    "packetlog": "ProtocolLib",
    "plugman": "PlugManX",
    "plm": "PlugManX",
    "gl": "RiftedGlint",
    "grimac": "GrimAC",
    "grim": "GrimAC",
    "authme": "AuthMe",
    "kbsync": "KnockbackSync",
    "knockbacksync": "KnockbackSync",
    "kbs": "KnockbackSync",
    "adventcalendar": "AxCalendar",
    "axcalendar": "AxCalendar",
    "calendar": "AxCalendar",
    "axadventcalendar": "AxCalendar",
    "skbee": "SkBee",
    "minimotd": "MiniMOTD",
    "invrestore": "AxInventoryRestore",
    "axir": "AxInventoryRestore",
    "axinvrestore": "AxInventoryRestore",
    "axinventoryrestore": "AxInventoryRestore",
    "inventoryrestore": "AxInventoryRestore",
    "axaz": "AxAFKZone",
    "afkzone": "AxAFKZone",
    "axafkzone": "AxAFKZone",
    "axiompaperdebug": "AxiomPaper",
    "axiompapermigrateconfig": "AxiomPaper",
    "bptest": "BlockProtect",
    "customenderchest": "CustomEnderChest",
}

# Shorter aliases are worth surfacing in the reference. Only the curated ones
# are shown so that internal aliases such as WorldEdit's "/cc" do not collide
# with player-facing commands.
DISPLAY_ALIASES: dict[str, tuple[str, ...]] = {
    "region": ("rg",),
    "worldguard": ("wg",),
    "luckperms": ("lp",),
    "chocascrates": ("cc",),
    "worldedit": ("we",),
    "axafkzone": ("afkzone", "axaz"),
    "atcommands": ("atcmd",),
    "version": ("ver",),
    "plugins": ("pl",),
    "skinsrestorer": ("sr",),
    "grimac": ("grim",),
    "knockbacksync": ("kbsync", "kbs"),
    "axcalendar": ("calendar",),
    "axinventoryrestore": ("invrestore", "axir"),
    "fancynpcs": ("npc",),
}

# Alias commands that the server registers as separate entries. They collapse
# into one line so the reference does not repeat the same command several times.
ALIAS_CANONICAL: dict[str, str] = {
    "afkzone": "axafkzone",
    "axaz": "axafkzone",
    "calendar": "axcalendar",
    "adventcalendar": "axcalendar",
    "axadventcalendar": "axcalendar",
    "axinvrestore": "axinventoryrestore",
    "axir": "axinventoryrestore",
    "invrestore": "axinventoryrestore",
    "inventoryrestore": "axinventoryrestore",
    "grim": "grimac",
    "kbsync": "knockbacksync",
    "kbs": "knockbacksync",
    "npc": "fancynpcs",
    "packet_filter": "filter",
}

# Permission substrings that mark a command as staff/admin facing. This is a
# fallback for plugins that are not in STAFF_PLUGINS below.
STAFF_PERMISSION_HINTS = (
    "staff",
    "admin",
    "mod.",
    "ban",
    "mute",
    "freeze",
    "voice",
    "spy",
    "announce",
    "countdown",
    "clearchat",
    "kick",
    "warn",
    "vanish",
    "find.",
    "spawn.",
    "launch.",
    "ec.",
    "atcommands",
    "anketa",
    "losovani",
    "ostatni",
    "riftedffa",
    "worldedit",
    "worldguard",
    "multiverse",
    "luckperms",
    "skript",
    "maintenance",
    "chunky",
    "spark",
    "placeholderapi",
    "chocascrates",
    "axafkzone",
    "pvpmanager",
    "grim",
    "invseeplusplus",
    "customenderchest",
    "fancyholograms",
    "fancynpcs",
    "mythicmobs",
    "itemsadder",
    "libsdisguises",
    "shopkeeper",
    "plugman",
    "tab",
    "authme",
    "tebex",
    "sudo",
    "gamemode",
    "give",
    "teleport",
    "tp.",
    "heal",
    "feed",
    "fly",
    "speed",
    "god",
    "weather",
    "time",
    "enchant",
    "repair",
    "exp",
    "xp",
    "clear",
    "kill",
    "whois",
    "seen",
    "near",
    "nick",
)

# Commands that are staff-facing even when their permission node is empty.
# These mirror the curated list in plugin/skript/atcommands.sk.
STAFF_COMMAND_NAMES = {
    "atcommands",
    "find",
    "spawn",
    "setspawn",
    "setlaunch",
    "ec",
    "vanish",
    "commands",
    "freeze",
    "unfreeze",
    "voicemute",
    "voiceunmute",
    "voiceinfo",
    "staffchat",
    "socialspy",
    "countdown",
    "clearchat",
    "announce",
    "poll",
    "giveaway",
    "ban",
    "unban",
    "mute",
    "unmute",
}

RIFTED_STAFF_COMMANDS = {
    "ban",
    "unban",
    "mute",
    "unmute",
    "freeze",
    "unfreeze",
    "voicemute",
    "voiceunmute",
    "voiceinfo",
    "staffchat",
    "socialspy",
    "countdown",
    "clearchat",
    "announce",
    "poll",
    "giveaway",
    "atcommands",
    "find",
    "spawn",
    "setspawn",
    "setlaunch",
    "ec",
    "vanish",
    "commands",
    "rifted",
    "linkreward",
}

RIFTED_PUNISHMENTS = {
    "ban",
    "unban",
    "mute",
    "unmute",
    "freeze",
    "unfreeze",
    "voicemute",
    "voiceunmute",
    "voiceinfo",
    "riftedban",
    "riftedunban",
    "riftedmute",
    "riftedunmute",
}

RIFTED_COMMUNICATION = {
    "staffchat",
    "socialspy",
    "announce",
    "countdown",
    "clearchat",
    "poll",
    "giveaway",
}

# Plugins whose commands are almost always staff/admin facing.
STAFF_PLUGINS = {
    "RiftedFFA",
    "FastAsyncWorldEdit",
    "WorldEdit",
    "WorldGuard",
    "Multiverse-Core",
    "Multiverse-Portals",
    "LuckPerms",
    "Skript",
    "skript-reflect",
    "SkBee",
    "Maintenance",
    "PlaceholderAPI",
    "Chunky",
    "Spark",
    "PlugManX",
    "ProtocolLib",
    "ViaVersion",
    "ViaBackwards",
    "SuperVanish",
    "InvSeePlusPlus",
    "CustomEnderChest",
    "FancyHolograms",
    "FancyNpcs",
    "MythicMobs",
    "ItemsAdder",
    "LibsDisguises",
    "Shopkeepers",
    "AxAFKZone",
    "ChocasCrates",
    "PvPManager",
    "GrimAC",
    "AuthMe",
    "TAB",
    "AxiomPaper",
    "LaunchPads",
    "FastArenas",
    "VoidGen",
    "voicechat",
    "KnockbackSync",
    "AxCalendar",
    "AxInventoryRestore",
    "MiniMOTD",
}

# For gameplay plugins only a few commands are useful to staff. Keys are
# lower-case plugin names, values are command name prefixes.
PLAYER_PLUGIN_COMMAND_ALLOWLIST: dict[str, tuple[str, ...]] = {
    "ChocasCrates": ("cc", "crate", "crates", "key", "keys", "chocascrates"),
    "AxAFKZone": ("axafkzone", "afkzone", "axaz"),
    "ChocasKits": ("kit", "kits", "ckit", "chocaskits"),
    "ChocasWheel": ("wheel", "chocaswheel"),
    "ChocasKilltokens": ("tokens", "killtokens", "kt", "chocaskilltokens"),
    "ChocasReroller": ("reroll", "reroller", "chocasreroller"),
    "ChocasRooms": ("rooms", "room", "chocasrooms"),
    "ChocasStuns": ("stun", "stuns", "chocasstuns"),
    "ChocasKillEffects": ("killeffect", "killeffects", "chocaskilleffects"),
    "ChocasWeapons": ("weapons", "weapon", "chocasweapons"),
    "ChocasZones": ("zone", "zones", "chocaszones"),
    "BoardGames": ("boardgames", "boardgame", "chess", "checkers", "connect4", "tictactoe"),
    "LibsDisguises": ("disguise", "undisguise", "disguiseradius", "disguiseviewself"),
    "ItemsAdder": (
        "ia",
        "iagive",
        "iaget",
        "iadrop",
        "iareload",
        "iazip",
        "iacleancache",
        "iainfo",
        "iadebug",
        "iatexture",
        "iacustommodeldata",
        "iaplayerstat",
    ),
    "Shopkeepers": ("shopkeeper", "shopkeepers", "sk"),
    "AuthMe": ("authme", "auth"),
    "TAB": ("tab", "tablist"),
    "LuckFoods": ("luckfoods", "luckfood"),
    "RiftedGlint": ("gl", "glint", "riftedglint"),
    "CustomEnderChest": ("ec", "enderchest", "ecsee", "ecview", "customenderchest"),
    "SkinsRestorer": ("sr", "skinsrestorer"),
    "BlockProtect": ("blockprotect", "bp", "bptest"),
}

# Category metadata: key -> (title, emoji, colour)
SECTION_META: dict[str, tuple[str, str, int]] = {
    "punishments": ("Punishments", "🔨", 0xEF4444),
    "communication": ("Staff communication", "📣", 0x8B5CF6),
    "staff": ("Staff tools", "🛠️", 0xA855F7),
    "world": ("World & building", "🧱", 0x6D28D9),
    "regions": ("World & regions", "🛡️", 0x7C3AED),
    "permissions": ("Permissions & scripts", "🔑", 0x8B5CF6),
    "server": ("Server administration", "🖥️", 0x6B7280),
    "crates": ("Crates & AFK", "🎁", 0xF59E0B),
    "gameplay": ("Gameplay plugins", "🎮", 0x22C55E),
    "inventory": ("Inventory tools", "🎒", 0xA855F7),
    "discord_staff": ("Discord • Staff", "🛡️", 0x5865F2),
    "discord_public": ("Discord • Community", "💬", 0x5865F2),
    "other": ("Other plugins", "📦", 0x6B7280),
}

SECTION_ORDER = tuple(SECTION_META)

PLUGIN_SECTIONS: dict[str, str] = {
    "RiftedFFA": "staff",
    "FastAsyncWorldEdit": "world",
    "WorldEdit": "world",
    "AxiomPaper": "world",
    "WorldGuard": "regions",
    "Multiverse-Core": "regions",
    "Multiverse-Portals": "regions",
    "LuckPerms": "permissions",
    "Skript": "permissions",
    "skript-reflect": "permissions",
    "SkBee": "permissions",
    "Maintenance": "server",
    "PlaceholderAPI": "server",
    "Chunky": "server",
    "Spark": "server",
    "PlugManX": "server",
    "ProtocolLib": "server",
    "ViaVersion": "server",
    "ViaBackwards": "server",
    "MiniMOTD": "server",
    "TAB": "server",
    "AuthMe": "server",
    "ChocasCrates": "crates",
    "AxAFKZone": "crates",
    "InvSeePlusPlus": "inventory",
    "CustomEnderChest": "inventory",
    "FancyHolograms": "gameplay",
    "FancyNpcs": "gameplay",
    "MythicMobs": "gameplay",
    "ItemsAdder": "gameplay",
    "LibsDisguises": "gameplay",
    "Shopkeepers": "gameplay",
    "PvPManager": "gameplay",
    "GrimAC": "server",
    "voicechat": "communication",
    "KnockbackSync": "server",
    "AxCalendar": "server",
    "AxInventoryRestore": "inventory",
    "BlockProtect": "server",
    "SkinsRestorer": "server",
    "ChocasKits": "gameplay",
    "ChocasWheel": "gameplay",
    "ChocasKilltokens": "gameplay",
    "ChocasReroller": "gameplay",
    "ChocasRooms": "gameplay",
    "ChocasStuns": "gameplay",
    "ChocasKillEffects": "gameplay",
    "ChocasWeapons": "gameplay",
    "ChocasZones": "gameplay",
    "BoardGames": "gameplay",
    "LaunchPads": "gameplay",
    "FastArenas": "gameplay",
    "VoidGen": "gameplay",
    "LuckFoods": "gameplay",
    "RiftedGlint": "gameplay",
    "SuperVanish": "staff",
}

DISCORD_STAFF_COMMANDS = {
    "rolesync",
    "linkinfo",
    "rifted",
    "audit",
    "punishments",
    "reports",
    "ticket",
    "poll",
    "giveaway",
}

# Commands whose true plugin cannot be inferred from the snapshot, but that are
# clearly staff tools. They are placed by name before the plugin fallback.
NAME_SECTIONS: dict[str, str] = {
    "god": "staff",
    "ungod": "staff",
    "slay": "staff",
    "heal": "staff",
    "spawn": "staff",
    "find": "staff",
    "setlaunch": "staff",
    "setspawn": "staff",
    "ec": "staff",
    "atcommands": "staff",
    "commands": "staff",
    "vanish": "staff",
    "supervanish": "staff",
    "vanish-show": "staff",
    "vanish-list": "staff",
}


@dataclass(frozen=True)
class CommandEntry:
    name: str
    usage: str
    description: str
    permission: str = ""
    plugin: str = ""
    category: str = ""
    aliases: tuple[str, ...] = ()
    discord: bool = False


@dataclass
class Section:
    key: str
    title: str
    emoji: str
    color: int
    lines: list[str] = field(default_factory=list)


def _text(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit]


def _infer_plugin(name: str, permission: str, plugin: str) -> str:
    """Recover the owning plugin when Bukkit only reports ``Server``."""
    plugin = plugin.strip()
    if plugin and plugin not in SERVER_PLUGIN_NAMES:
        return plugin

    for token in permission.split(";"):
        prefix = token.strip().lower().split(".", 1)[0]
        if not prefix:
            continue
        for known, canonical in PERMISSION_PLUGIN_PREFIXES.items():
            if prefix.startswith(known):
                return canonical

    return NAME_PLUGIN_GUESSES.get(name, plugin or "Server")


_USAGE_PREFIX = re.compile(r"^/?\s*usage\s*:\s*", re.IGNORECASE)
_USAGE_COMMAND = re.compile(r"<\s*command\s*>", re.IGNORECASE)
_USAGE_WITHOUT_NAME = re.compile(r"^/(?=[\[<])")
_USAGE_PLACEHOLDER_ONLY = re.compile(r"^/{1,2}[\s/]*$")
_USAGE_OPTIONAL_NESTED = re.compile(r"\[\s*<([^>]+)>\s*\]")
_USAGE_BROKEN = re.compile(r"invalid command syntax|unknown command|command syntax", re.IGNORECASE)


def _normalize_usage(name: str, usage: Any) -> str:
    """Turn the many Bukkit usage formats into one readable line."""
    lines = [line.strip() for line in str(usage or "").splitlines() if line.strip()]
    text = lines[0] if lines else ""
    if not text or _USAGE_BROKEN.search(text):
        return f"/{name}"

    text = " ".join(text.split())
    text = _USAGE_PREFIX.sub("", text)
    text = _USAGE_COMMAND.sub(name, text)
    text = _USAGE_OPTIONAL_NESTED.sub(r"[\1]", text)

    # WorldGuard and Skript sometimes publish usage without the command token,
    # for example "/[<world>]" or "/[player]".
    if _USAGE_WITHOUT_NAME.match(text):
        text = f"/{name} " + text[1:].lstrip()

    if not text.startswith("/"):
        text = "/" + text
    if _USAGE_PLACEHOLDER_ONLY.match(text):
        text = f"/{name}"
    return text


def _normalize_aliases(raw_aliases: Any) -> tuple[str, ...]:
    aliases: list[str] = []
    if not isinstance(raw_aliases, list):
        return ()
    for alias in raw_aliases[:20]:
        text = _text(alias, 64).lower().lstrip("/")
        if text and text not in aliases:
            aliases.append(text)
    return tuple(aliases)


def _normalize_command(raw: dict[str, Any]) -> CommandEntry | None:
    name = _text(raw.get("name"), 128).lower()
    if name.startswith("/"):
        # Keep WorldEdit's //commands distinct from /commands.
        name = name[1:]
    if not name:
        return None
    permission = _text(raw.get("permission"), 128)
    plugin = _infer_plugin(name, permission, _text(raw.get("plugin"), 64))
    category = _text(raw.get("category"), 64).lower()
    return CommandEntry(
        name=name,
        usage=_normalize_usage(name, raw.get("usage")),
        description=_text(raw.get("description"), 512),
        permission=permission,
        plugin=plugin,
        category=category,
        aliases=_normalize_aliases(raw.get("aliases")),
    )


def normalize_snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Sanitize a catalog payload sent by the Paper plugin."""
    plugins: list[dict[str, str]] = []
    raw_plugins = data.get("plugins") or []
    if isinstance(raw_plugins, list):
        for raw in raw_plugins[:300]:
            if not isinstance(raw, dict):
                continue
            name = _text(raw.get("name"), 64)
            if not name:
                continue
            plugins.append(
                {
                    "name": name,
                    "version": _text(raw.get("version"), 64),
                    "enabled": bool(raw.get("enabled", True)),
                }
            )

    commands: list[dict[str, Any]] = []
    raw_commands = data.get("commands") or []
    if isinstance(raw_commands, list):
        for raw in raw_commands[:5000]:
            if not isinstance(raw, dict):
                continue
            entry = _normalize_command(raw)
            if entry is None:
                continue
            commands.append(
                {
                    "name": entry.name,
                    "usage": entry.usage,
                    "description": entry.description,
                    "permission": entry.permission,
                    "plugin": entry.plugin,
                    "aliases": list(entry.aliases),
                }
            )

    return {
        "server": _text(data.get("server"), 64) or "RIFTED FFA",
        "plugins": plugins,
        "commands": commands,
        "received_at": datetime.now(UTC).isoformat(),
    }


def load_fallback_entries() -> list[CommandEntry]:
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.exception("Could not read the bundled staff command fallback list")
        return []
    entries: list[CommandEntry] = []
    if not isinstance(raw, list):
        return entries
    for item in raw:
        if isinstance(item, dict):
            entry = _normalize_command(item)
            if entry is not None:
                entries.append(entry)
    return entries


def is_staff_command(name: str, permission: str, plugin: str) -> bool:
    name = name.lower()
    plugin = plugin.strip()
    permission = permission.strip().lower()

    if name in HIDDEN_COMMAND_NAMES:
        return False
    if permission.startswith(("minecraft.command.", "bukkit.command.")):
        return False
    if name in STAFF_COMMAND_NAMES:
        return True
    if plugin in SERVER_PLUGIN_NAMES:
        return bool(
            permission
            and any(hint in permission for hint in STAFF_PERMISSION_HINTS)
        )
    if plugin == "RiftedFFA":
        return name in RIFTED_STAFF_COMMANDS
    if plugin in PLAYER_PLUGIN_COMMAND_ALLOWLIST:
        return any(
            name == prefix or (len(prefix) > 2 and name.startswith(prefix))
            for prefix in PLAYER_PLUGIN_COMMAND_ALLOWLIST[plugin]
        )
    if plugin in STAFF_PLUGINS:
        return True
    if permission and any(hint in permission for hint in STAFF_PERMISSION_HINTS):
        return True
    return False


def live_entries(snapshot: dict[str, Any] | None) -> list[CommandEntry]:
    if not snapshot or not isinstance(snapshot.get("commands"), list):
        return []
    chosen: dict[str, CommandEntry] = {}
    for raw in snapshot["commands"]:
        if not isinstance(raw, dict):
            continue
        entry = _normalize_command(raw)
        if entry is None:
            continue
        if not is_staff_command(entry.name, entry.permission, entry.plugin):
            continue
        canonical = ALIAS_CANONICAL.get(entry.name, entry.name)
        current = chosen.get(canonical)
        # Prefer the primary command name over one of its aliases.
        if current is None or (entry.name == canonical and current.name != canonical):
            chosen[canonical] = entry
    return list(chosen.values())


def category_for(entry: CommandEntry) -> str:
    if entry.category in SECTION_META:
        return entry.category
    if entry.name in RIFTED_PUNISHMENTS:
        return "punishments"
    if entry.name in RIFTED_COMMUNICATION:
        return "communication"
    if entry.name in NAME_SECTIONS:
        return NAME_SECTIONS[entry.name]
    if entry.plugin == "RiftedFFA":
        return "staff"
    return PLUGIN_SECTIONS.get(entry.plugin, "other")


def _discord_usage(command: app_commands.Command) -> str:
    parts: list[str] = []
    for parameter in command.parameters:
        name = parameter.name
        parts.append(f"<{name}>" if parameter.required else f"[{name}]")
    usage = f"/{command.qualified_name}"
    if parts:
        usage += " " + " ".join(parts)
    return usage


def discord_entries(tree: app_commands.CommandTree) -> list[CommandEntry]:
    entries: list[CommandEntry] = []
    for command in tree.walk_commands():
        if isinstance(command, (app_commands.Group, app_commands.ContextMenu)):
            # Groups are containers; context menus are not slash commands.
            continue
        top_level = command.qualified_name.split()[0].lower()
        category = "discord_staff" if top_level in DISCORD_STAFF_COMMANDS else "discord_public"
        entries.append(
            CommandEntry(
                name=command.name,
                usage=_discord_usage(command),
                description=_text(command.description, 512) or "No description.",
                plugin="Discord",
                category=category,
                discord=True,
            )
        )
    entries.sort(key=lambda item: item.usage.lower())
    return entries


def _format_line(entry: CommandEntry) -> str:
    description = " ".join(entry.description.split())
    if len(description) > 180:
        description = description[:177].rstrip() + "…"
    line = f"`{entry.usage}`"
    aliases = DISPLAY_ALIASES.get(entry.name, ())
    if aliases:
        line += " · " + " ".join(f"`/{alias}`" for alias in aliases)
    if description:
        line += f" — {description}"
    if entry.permission:
        line += f" · `{entry.permission}`"
    return line


def build_sections(entries: list[CommandEntry]) -> list[Section]:
    grouped: dict[str, list[CommandEntry]] = {}
    for entry in entries:
        grouped.setdefault(category_for(entry), []).append(entry)

    sections: list[Section] = []
    for key in SECTION_ORDER:
        items = grouped.get(key)
        if not items:
            continue
        items.sort(key=lambda item: (item.usage.lower(), item.name.lower()))
        title, emoji, color = SECTION_META[key]
        sections.append(
            Section(
                key=key,
                title=title,
                emoji=emoji,
                color=color,
                lines=[_format_line(item) for item in items],
            )
        )
    return sections


def _chunk_lines(lines: list[str], limit: int = 3500) -> list[list[str]]:
    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for line in lines:
        length = len(line) + 1
        if current and size + length > limit:
            chunks.append(current)
            current = []
            size = 0
        current.append(line)
        size += length
    if current:
        chunks.append(current)
    return chunks or [[]]


def _snapshot_age(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return "unknown"
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return "unknown"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return theme.ts_relative(moment)


def build_embeds(
    sections: list[Section],
    snapshot: dict[str, Any] | None,
    *,
    config,
) -> list[discord.Embed]:
    discord_keys = {"discord_staff", "discord_public"}
    minecraft_count = sum(
        len(section.lines) for section in sections if section.key not in discord_keys
    )
    discord_count = sum(
        len(section.lines) for section in sections if section.key in discord_keys
    )

    if snapshot and snapshot.get("commands"):
        source = f"Live Minecraft snapshot · updated {_snapshot_age(snapshot.get('received_at'))}"
    else:
        source = "Bundled fallback list · waiting for the Minecraft server to publish its catalog"

    header = theme.embed(
        title="🛡️ RIFTED FFA • A-team command reference",
        description=(
            "Every Minecraft and Discord command the A-team can use.\n"
            "The message edits itself automatically when plugins or bot commands change."
        ),
        config=config,
    )
    header.add_field(name="Minecraft commands", value=str(minecraft_count), inline=True)
    header.add_field(name="Discord commands", value=str(discord_count), inline=True)
    header.add_field(name="Source", value=source, inline=True)

    versions: dict[str, str] = {}
    if snapshot:
        for plugin in snapshot.get("plugins") or []:
            if not isinstance(plugin, dict):
                continue
            name = str(plugin.get("name") or "").strip()
            version = str(plugin.get("version") or "").strip()
            if name and version:
                versions[name] = version
    # Show versions for the plugins that actually contribute staff commands.
    tracked_plugins = sorted(name for name in versions if name in STAFF_PLUGINS)
    tracked = " • ".join(f"{name} {versions[name]}" for name in tracked_plugins)
    if tracked:
        header.add_field(
            name=f"Staff plugin versions · {len(tracked_plugins)} tracked",
            value=tracked[:1024],
            inline=False,
        )

    embeds: list[discord.Embed] = [header]
    for section in sections:
        chunks = _chunk_lines(section.lines)
        for index, chunk in enumerate(chunks, start=1):
            suffix = f" ({index}/{len(chunks)})" if len(chunks) > 1 else ""
            embed = theme.embed(
                title=f"{section.emoji} {section.title}{suffix}",
                description="\n".join(chunk),
                color=section.color,
                config=config,
            )
            embeds.append(embed)

    total = len(embeds)
    for index, embed in enumerate(embeds, start=1):
        embed.set_footer(
            text=f"{theme.footer(config)} • A-team commands • {index}/{total}"
        )
    return embeds


def chunk_embeds(
    embeds: list[discord.Embed],
    *,
    max_embeds: int = 10,
    max_chars: int = 5500,
) -> list[list[discord.Embed]]:
    chunks: list[list[discord.Embed]] = []
    current: list[discord.Embed] = []
    size = 0
    for embed in embeds:
        length = len(embed)
        if current and (len(current) >= max_embeds or size + length > max_chars):
            chunks.append(current)
            current = []
            size = 0
        current.append(embed)
        size += length
    if current:
        chunks.append(current)
    return chunks


class StaffCommandsService:
    """Stores the live Paper command catalog and renders the Discord reference."""

    def __init__(self, bot):
        self.bot = bot
        self.on_update: Callable[[], Awaitable[None]] | None = None

    async def snapshot(self) -> dict[str, Any] | None:
        try:
            value = await self.bot.stats.get_state(SNAPSHOT_KEY)
        except Exception:
            log.debug("Could not read the staff command snapshot", exc_info=True)
            return None
        return value if isinstance(value, dict) else None

    async def save_snapshot(self, data: dict[str, Any]) -> tuple[int, int]:
        normalized = normalize_snapshot(data)
        await self.bot.stats.set_state(SNAPSHOT_KEY, normalized)
        log.info(
            "Received Minecraft command catalog: %s commands, %s plugins",
            len(normalized["commands"]),
            len(normalized["plugins"]),
        )
        if self.on_update is not None:
            try:
                asyncio.create_task(self.on_update())
            except Exception:
                log.debug("Could not schedule a command reference refresh", exc_info=True)
        return len(normalized["commands"]), len(normalized["plugins"])

    async def build_embeds(self) -> list[discord.Embed]:
        snapshot = await self.snapshot()
        entries = live_entries(snapshot)
        if not entries:
            entries = load_fallback_entries()
        entries.extend(discord_entries(self.bot.tree))
        sections = build_sections(entries)
        return build_embeds(sections, snapshot, config=self.bot.config)

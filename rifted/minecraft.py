from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import re
import time
import uuid
from dataclasses import dataclass, field

import aiohttp
from mcstatus import JavaServer

log = logging.getLogger(__name__)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")


class PlayerLookupError(RuntimeError):
    def __init__(self, message: str, *, not_found: bool = False):
        super().__init__(message)
        self.not_found = not_found


def is_valid_username(name: str) -> bool:
    return bool(USERNAME_RE.fullmatch(name or ""))


def normalize_uuid(value: str) -> str:
    """Return a canonical dashed lowercase UUID or raise ValueError."""
    raw = (value or "").strip().replace("-", "").lower()
    if len(raw) != 32:
        raise ValueError("UUID must contain 32 hexadecimal characters")
    return str(uuid.UUID(raw))


def offline_uuid(name: str) -> str:
    """Return the UUID a vanilla server uses for ``name`` with online-mode=false.

    This mirrors Java's ``UUID.nameUUIDFromBytes("OfflinePlayer:" + name)``:
    MD5 based, version 3, IETF variant. The name is case-sensitive, exactly
    like the server.
    """
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode("utf-8")).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


@dataclass
class MinecraftProfile:
    uuid: str
    name: str


@dataclass
class ServerStatus:
    online: bool
    host: str
    port: int
    players_online: int = 0
    players_max: int = 0
    player_names: list[str] = field(default_factory=list)
    version: str | None = None
    motd: str | None = None
    latency_ms: float | None = None
    icon_data_uri: str | None = None
    error: str | None = None

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}" if self.port != 25565 else self.host

    @property
    def player_ratio(self) -> str:
        return f"{self.players_online}/{self.players_max}"

    def icon_bytes(self) -> bytes | None:
        if not self.icon_data_uri or "," not in self.icon_data_uri:
            return None
        try:
            return base64.b64decode(self.icon_data_uri.split(",", 1)[1])
        except Exception:
            return None


class MinecraftService:
    def __init__(
        self,
        host: str,
        port: int = 25565,
        *,
        session: aiohttp.ClientSession,
        online_mode: bool = True,
        cache_seconds: int = 30,
    ):
        self.host = host
        self.port = port
        self.session = session
        self.online_mode = online_mode
        self.cache_seconds = cache_seconds
        self._cached: ServerStatus | None = None
        self._cached_at = 0.0
        self._lock = asyncio.Lock()

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}" if self.port != 25565 else self.host

    async def status(self, *, force: bool = False) -> ServerStatus:
        async with self._lock:
            now = time.monotonic()
            if not force and self._cached and now - self._cached_at < self.cache_seconds:
                return self._cached
            status = await self._fetch()
            self._cached = status
            self._cached_at = now
            return status

    async def _fetch(self) -> ServerStatus:
        try:
            server = await asyncio.wait_for(
                JavaServer.async_lookup(self.address, timeout=4), timeout=6
            )
            response = await asyncio.wait_for(server.async_status(tries=2), timeout=8)
        except Exception as exc:
            log.warning("Minecraft server %s is unreachable: %s", self.address, exc)
            return ServerStatus(
                online=False,
                host=self.host,
                port=self.port,
                error=str(exc),
            )

        sample = response.players.sample or []
        return ServerStatus(
            online=True,
            host=self.host,
            port=self.port,
            players_online=response.players.online,
            players_max=response.players.max,
            player_names=[player.name for player in sample],
            version=response.version.name if response.version else None,
            motd=response.motd.to_plain().strip() if response.motd else None,
            latency_ms=response.latency,
            icon_data_uri=response.icon,
        )

    async def lookup_player(self, name: str) -> MinecraftProfile:
        """Resolve a Minecraft username to its canonical name and UUID."""
        name = (name or "").strip()
        if not is_valid_username(name):
            raise PlayerLookupError(
                "That is not a valid Minecraft username (3-16 characters, letters, numbers or underscore).",
                not_found=True,
            )

        if not self.online_mode:
            return MinecraftProfile(uuid=offline_uuid(name), name=name)

        # Mojang first.
        try:
            async with self.session.get(
                f"https://api.mojang.com/users/profiles/minecraft/{name}",
                timeout=aiohttp.ClientTimeout(total=8),
            ) as response:
                if response.status == 200:
                    data = await response.json(content_type=None)
                    if data and data.get("id"):
                        return MinecraftProfile(
                            uuid=normalize_uuid(data["id"]),
                            name=data.get("name") or name,
                        )
                elif response.status in {204, 404}:
                    raise PlayerLookupError(
                        f"No Minecraft account called **{name}** exists.", not_found=True
                    )
        except PlayerLookupError:
            raise
        except Exception as exc:
            log.warning("Mojang lookup failed for %s: %s", name, exc)

        # Fallback API (handles Mojang rate limits).
        try:
            async with self.session.get(
                f"https://playerdb.co/api/player/minecraft/{name}",
                timeout=aiohttp.ClientTimeout(total=8),
            ) as response:
                data = await response.json(content_type=None)
                if response.status == 200 and data.get("success"):
                    player = data["data"]["player"]
                    return MinecraftProfile(
                        uuid=normalize_uuid(player["raw_id"]),
                        name=player.get("username") or name,
                    )
                if response.status in {400, 404}:
                    raise PlayerLookupError(
                        f"No Minecraft account called **{name}** exists.", not_found=True
                    )
        except PlayerLookupError:
            raise
        except Exception as exc:
            log.warning("PlayerDB lookup failed for %s: %s", name, exc)

        raise PlayerLookupError(
            "Could not reach the Minecraft account lookup services. Please try again in a minute."
        )

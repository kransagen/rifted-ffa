from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import struct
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
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode()).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _frame(packet_id: int, payload: bytes = b"") -> bytes:
    body = _varint(packet_id) + payload
    return _varint(len(body)) + body


async def _read_varint(reader: asyncio.StreamReader) -> int:
    value = 0
    shift = 0
    while True:
        byte = (await reader.readexactly(1))[0]
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value
        shift += 7
        if shift > 35:
            raise ValueError("VarInt is too long")


def _read_varint_bytes(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7
        if shift > 35:
            raise ValueError("VarInt is too long")


def _as_int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _strip_codes(text: str) -> str:
    return re.sub(r"\u00a7.", "", text or "")


def _is_maintenance(version_name: str | None) -> bool:
    return bool(version_name) and "maintenance" in version_name.lower()


def _plain_text(component: object) -> str:
    """Flatten a Minecraft chat component (dict/list/str) to plain text."""
    if isinstance(component, str):
        return _strip_codes(component)
    if isinstance(component, list):
        return "".join(_plain_text(part) for part in component)
    if isinstance(component, dict):
        text = _plain_text(component.get("text", ""))
        for extra in component.get("extra") or []:
            text += _plain_text(extra)
        return text
    return ""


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
    maintenance: bool = False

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
            return await self._fetch_mcstatus()
        except Exception as exc:
            raw = await self._fetch_raw()
            if raw is not None:
                return raw
            log.warning("Minecraft server %s is unreachable: %s", self.address, exc)
            return ServerStatus(
                online=False,
                host=self.host,
                port=self.port,
                error=str(exc),
            )

    async def _fetch_mcstatus(self) -> ServerStatus:
        server = await asyncio.wait_for(
            JavaServer.async_lookup(self.address, timeout=4), timeout=6
        )
        response = await asyncio.wait_for(server.async_status(tries=2), timeout=8)
        sample = response.players.sample or []
        version_name = response.version.name if response.version else None
        return ServerStatus(
            online=True,
            host=self.host,
            port=self.port,
            players_online=response.players.online,
            players_max=response.players.max,
            player_names=[player.name for player in sample],
            version=version_name,
            motd=response.motd.to_plain().strip() if response.motd else None,
            latency_ms=response.latency,
            icon_data_uri=response.icon,
            maintenance=_is_maintenance(version_name),
        )

    async def _fetch_raw(self) -> ServerStatus | None:
        """Lenient Server List Ping parser.

        Some plugins (Maintenance, MOTD plugins) return a valid status response
        with ``players: null`` and protocol ``-1``. mcstatus rejects that as an
        invalid response, which used to make the bot report a running server as
        offline. Reading the JSON directly keeps the real state visible.
        """
        writer = None
        try:
            started = time.monotonic()
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=6
            )
            host = self.host.encode()
            handshake = (
                _varint(769)
                + _varint(len(host))
                + host
                + struct.pack(">H", self.port)
                + b"\x01"
            )
            writer.write(_frame(0, handshake) + _frame(0, b""))
            await writer.drain()

            length = await asyncio.wait_for(_read_varint(reader), timeout=8)
            if length <= 0 or length > 1_048_576:
                return None
            body = await asyncio.wait_for(reader.readexactly(length), timeout=8)

            packet_id, offset = _read_varint_bytes(body, 0)
            if packet_id != 0:
                return None
            json_length, offset = _read_varint_bytes(body, offset)
            raw = json.loads(body[offset : offset + json_length].decode("utf-8", "replace"))

            players = raw.get("players") or {}
            version = raw.get("version") or {}
            version_name = _strip_codes(str(version.get("name") or "")) or None
            protocol = version.get("protocol")
            maintenance = protocol == -1 or _is_maintenance(version_name)
            sample = players.get("sample") or []
            names = [
                str(entry.get("name"))
                for entry in sample
                if isinstance(entry, dict) and entry.get("name")
            ]
            return ServerStatus(
                online=True,
                host=self.host,
                port=self.port,
                players_online=_as_int(players.get("online")),
                players_max=_as_int(players.get("max")),
                player_names=names,
                version=version_name,
                motd=_plain_text(raw.get("description")).strip() or None,
                latency_ms=(time.monotonic() - started) * 1000,
                icon_data_uri=raw.get("favicon"),
                maintenance=maintenance,
            )
        except Exception:
            log.debug("Raw status ping failed for %s", self.address, exc_info=True)
            return None
        finally:
            if writer is not None:
                writer.close()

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

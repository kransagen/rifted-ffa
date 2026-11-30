from __future__ import annotations

import asyncio
import logging
import struct

log = logging.getLogger(__name__)

SERVERDATA_AUTH = 3
SERVERDATA_AUTH_RESPONSE = 2
SERVERDATA_EXECCOMMAND = 2
SERVERDATA_RESPONSE_VALUE = 0

MAX_PACKET_SIZE = 1024 * 1024


class RconError(RuntimeError):
    pass


def encode_packet(request_id: int, packet_type: int, body: str) -> bytes:
    payload = body.encode("utf-8") + b"\x00\x00"
    return struct.pack("<iii", len(payload) + 8, request_id, packet_type) + payload


class RconClient:
    """Minimal Source RCON client.

    A new connection is opened for every command. This is slower than a pooled
    connection but it cannot go stale when the Minecraft server restarts.
    """

    def __init__(self, host: str, port: int, password: str, *, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.password = password
        self.timeout = timeout
        self._lock = asyncio.Lock()

    async def command(self, command: str) -> str:
        async with self._lock:
            return await self._command(command)

    async def _command(self, command: str) -> str:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=self.timeout
            )
        except (OSError, asyncio.TimeoutError) as exc:
            raise RconError(f"Could not connect to RCON at {self.host}:{self.port}") from exc

        try:
            writer.write(encode_packet(1, SERVERDATA_AUTH, self.password))
            await asyncio.wait_for(writer.drain(), timeout=self.timeout)
            authenticated = False
            for _ in range(4):
                auth_id, auth_type, _auth_body = await self._read_packet(reader)
                if auth_id == -1:
                    raise RconError("RCON authentication failed - check RCON_PASSWORD")
                if auth_type == SERVERDATA_AUTH_RESPONSE or (
                    auth_id == 1 and auth_type != SERVERDATA_RESPONSE_VALUE
                ):
                    authenticated = True
                    break
            if not authenticated:
                raise RconError("RCON server did not confirm authentication")

            writer.write(encode_packet(2, SERVERDATA_EXECCOMMAND, command))
            await asyncio.wait_for(writer.drain(), timeout=self.timeout)
            for _ in range(8):
                response_id, _response_type, body = await self._read_packet(reader)
                if response_id == -1:
                    raise RconError("RCON rejected the command")
                if response_id == 2:
                    return body
            return ""
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _read_packet(self, reader: asyncio.StreamReader) -> tuple[int, int, str]:
        try:
            raw_length = await asyncio.wait_for(reader.readexactly(4), timeout=self.timeout)
            length = struct.unpack("<i", raw_length)[0]
            if length < 10 or length > MAX_PACKET_SIZE:
                raise RconError(f"Invalid RCON packet length: {length}")
            data = await asyncio.wait_for(reader.readexactly(length), timeout=self.timeout)
        except asyncio.IncompleteReadError as exc:
            raise RconError("RCON connection closed unexpectedly") from exc
        except asyncio.TimeoutError as exc:
            raise RconError("RCON server did not respond in time") from exc

        request_id, packet_type = struct.unpack("<ii", data[:8])
        body = data[8:-2].decode("utf-8", errors="replace")
        return request_id, packet_type, body

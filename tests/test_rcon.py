from __future__ import annotations

import asyncio
import struct

import pytest

from rifted.rcon import (
    MAX_PACKET_SIZE,
    SERVERDATA_AUTH,
    RconClient,
    RconError,
    encode_packet,
)


class FakeReader:
    """Minimal StreamReader stand-in that replays a fixed byte buffer."""

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    async def readexactly(self, count: int) -> bytes:
        chunk = self.data[self.pos : self.pos + count]
        if len(chunk) != count:
            raise asyncio.IncompleteReadError(chunk, count)
        self.pos += count
        return chunk


def test_encode_packet_has_the_source_rcon_layout():
    packet = encode_packet(7, SERVERDATA_AUTH, "secret")

    length, request_id, packet_type = struct.unpack("<iii", packet[:12])
    assert length == len(packet) - 4
    assert request_id == 7
    assert packet_type == SERVERDATA_AUTH
    assert packet[12:] == b"secret\x00\x00"


def test_encode_packet_handles_unicode():
    packet = encode_packet(1, SERVERDATA_AUTH, "heslo-č")

    length = struct.unpack("<i", packet[:4])[0]
    assert length == len(packet) - 4
    assert packet[12:].endswith(b"\x00\x00")


@pytest.mark.asyncio
@pytest.mark.parametrize("length", [0, 9, MAX_PACKET_SIZE + 1])
async def test_read_packet_rejects_invalid_lengths(length):
    client = RconClient("127.0.0.1", 25575, "password", timeout=0.1)
    reader = FakeReader(struct.pack("<i", length))

    with pytest.raises(RconError, match="Invalid RCON packet length"):
        await client._read_packet(reader)


@pytest.mark.asyncio
async def test_read_packet_rejects_a_truncated_body():
    client = RconClient("127.0.0.1", 25575, "password", timeout=0.1)
    reader = FakeReader(struct.pack("<i", 20) + b"\x00\x00\x00\x00")

    with pytest.raises(RconError, match="closed unexpectedly"):
        await client._read_packet(reader)

from __future__ import annotations

import struct

import pytest

from rifted.minecraft import MinecraftService, normalize_uuid, offline_uuid
from rifted.rcon import SERVERDATA_EXECCOMMAND, encode_packet
from rifted.services.linking import generate_code


def test_generate_code_uses_safe_alphabet():
    code = generate_code(10)
    assert len(code) == 10
    assert set(code) <= set("ABCDEFGHJKMNPQRSTUVWXYZ23456789")


def test_normalize_uuid_accepts_both_formats():
    raw = "069a79f444e94726a5befca90e38aaf5"
    assert normalize_uuid(raw) == "069a79f4-44e9-4726-a5be-fca90e38aaf5"
    assert normalize_uuid("069a79f4-44e9-4726-a5be-fca90e38aaf5") == "069a79f4-44e9-4726-a5be-fca90e38aaf5"


def test_normalize_uuid_rejects_garbage():
    with pytest.raises(ValueError):
        normalize_uuid("not-a-uuid")


def test_offline_uuid_matches_java_offline_player_uuid():
    assert offline_uuid("Notch") == "b50ad385-829d-3141-a216-7e7d7539ba7f"
    assert offline_uuid("Player_1") == "914e9094-dd43-376a-a052-b63bf94389aa"
    assert offline_uuid("Notch") != offline_uuid("notch")


@pytest.mark.asyncio
async def test_offline_lookup_does_not_call_mojang():
    service = MinecraftService("localhost", session=None, online_mode=False)
    profile = await service.lookup_player("Notch")
    assert profile.uuid == offline_uuid("Notch")
    assert profile.name == "Notch"


def test_rcon_packet_layout():
    packet = encode_packet(7, SERVERDATA_EXECCOMMAND, "lp user test parent add mod")
    length, request_id, packet_type = struct.unpack("<iii", packet[:12])
    assert length == len(packet) - 4
    assert request_id == 7
    assert packet_type == SERVERDATA_EXECCOMMAND
    assert packet[12:-2].decode() == "lp user test parent add mod"
    assert packet[-2:] == b"\x00\x00"

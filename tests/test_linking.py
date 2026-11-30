from __future__ import annotations

import struct

import pytest

from rifted.services.linking import generate_code
from rifted.minecraft import normalize_uuid
from rifted.rcon import SERVERDATA_EXECCOMMAND, encode_packet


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


def test_rcon_packet_layout():
    packet = encode_packet(7, SERVERDATA_EXECCOMMAND, "lp user test parent add mod")
    length, request_id, packet_type = struct.unpack("<iii", packet[:12])
    assert length == len(packet) - 4
    assert request_id == 7
    assert packet_type == SERVERDATA_EXECCOMMAND
    assert packet[12:-2].decode() == "lp user test parent add mod"
    assert packet[-2:] == b"\x00\x00"

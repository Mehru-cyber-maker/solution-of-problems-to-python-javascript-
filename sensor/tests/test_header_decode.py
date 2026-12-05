"""Header parsing and decoding (FR-2, FR-3) on hand-built frames and the recorded fixture."""

from __future__ import annotations

from typing import Any

import pytest
from pymavlink.generator.mavcrc import x25crc

from dronenet_common import Direction, MavMessage
from dronenet_common.schemas import validate
from sensor.decode import Decoder, RawPacket
from sensor.header import parse_header, sender_sys_ids, split_frames
from tests.conftest import command_long, heartbeat

SRC, DST = ("127.0.0.1", 14580), ("127.0.0.1", 14550)


def packet(data: bytes, direction: Direction = Direction.DRONE_TO_GCS) -> RawPacket:
    return RawPacket(data, 1764756000.5, 0.0, 1, SRC, DST, direction)


def v1_heartbeat(sys_id: int = 3, seq: int = 9) -> bytes:
    # MAVLink 1: FE len seq sys comp msgid payload crc; HEARTBEAT crc_extra = 50
    payload = (65536).to_bytes(4, "little") + bytes([2, 12, 81, 3, 3])
    header = bytes([0xFE, len(payload), seq, sys_id, 1, 0])
    crc = x25crc(header[1:] + payload)
    crc.accumulate(bytes([50]))
    return header + payload + crc.crc.to_bytes(2, "little")


def test_v2_header_fields() -> None:
    h = parse_header(heartbeat(sys_id=7, comp_id=2, seq=200))
    assert h is not None
    assert (h.version, h.length, h.seq, h.sys_id, h.comp_id, h.msg_id) == (2, 9, 200, 7, 2, 0)
    assert h.signed is False
    assert h.frame_len == 10 + 9 + 2  # header + payload + crc


def test_signed_flag_and_signature_length() -> None:
    frame = command_long(signed=True)
    h = parse_header(frame)
    assert h is not None
    assert h.signed
    assert h.msg_id == 76
    assert h.frame_len == len(frame) == 10 + h.length + 2 + 13


def test_v1_header() -> None:
    h = parse_header(v1_heartbeat())
    assert h is not None
    assert (h.version, h.sys_id, h.seq, h.msg_id, h.frame_len) == (1, 3, 9, 0, 6 + 9 + 2)


def test_split_multiple_frames_and_stop_at_garbage() -> None:
    data = heartbeat(seq=1) + command_long() + b"\x00\x01junk"
    frames = split_frames(data)
    assert [h.msg_id for h, _ in frames] == [0, 76]
    assert sender_sys_ids(data) == {1, 42}


@pytest.mark.parametrize("data", [b"", b"\xfd", b"hello", heartbeat()[:-3]])
def test_incomplete_or_foreign_data_has_no_header(data: bytes) -> None:
    assert parse_header(data) is None
    assert split_frames(data) == []


def test_decode_heartbeat_fields() -> None:
    [msg] = Decoder().decode(packet(heartbeat(sys_id=1, seq=42)))
    assert (msg.msg_type, msg.msg_id, msg.sys_id, msg.comp_id, msg.seq) == (
        "HEARTBEAT",
        0,
        1,
        1,
        42,
    )
    assert msg.payload == {
        "type": 2,
        "autopilot": 12,
        "base_mode": 81,
        "custom_mode": 65536,
        "system_status": 3,
        "mavlink_version": 3,
    }
    assert (msg.src_ip, msg.src_port, msg.dst_port, msg.drone_id) == ("127.0.0.1", 14580, 14550, 1)
    assert msg.direction == Direction.DRONE_TO_GCS
    assert msg.raw_hex == heartbeat(sys_id=1, seq=42).hex()


def test_decode_signed_command_from_attacker() -> None:
    [msg] = Decoder().decode(packet(command_long(signed=True), Direction.GCS_TO_DRONE))
    assert msg.msg_type == "COMMAND_LONG"
    assert msg.signed is True
    assert msg.payload["command"] == 400
    assert msg.payload["param2"] == 21196.0
    assert msg.sys_id == 42


def test_decode_mavlink1() -> None:
    [msg] = Decoder().decode(packet(v1_heartbeat()))
    assert msg.msg_type == "HEARTBEAT"
    assert msg.sys_id == 3
    assert msg.seq == 9


def test_bad_crc_becomes_bad_data_but_keeps_header() -> None:
    frame = bytearray(heartbeat(seq=5))
    frame[-1] ^= 0xFF
    [msg] = Decoder().decode(packet(bytes(frame)))
    assert msg.msg_type == "BAD_DATA"
    assert msg.payload["reason"] == "decode_error"
    assert (msg.sys_id, msg.seq, msg.msg_id) == (1, 5, 0)


def test_non_mavlink_datagram_is_published_as_bad_data() -> None:
    [msg] = Decoder().decode(packet(b"GET / HTTP/1.1\r\n"))
    assert msg.msg_type == "BAD_DATA"
    assert msg.payload == {"reason": "no_mavlink_frame", "bytes": 16}
    assert msg.sys_id == 0
    assert msg.length == 16


def test_unknown_message_id_is_kept() -> None:
    payload = b"\x01\x02"
    header = bytes([0xFD, len(payload), 0, 0, 7, 1, 1]) + (60000).to_bytes(3, "little")
    crc = x25crc(header[1:] + payload)
    [msg] = Decoder().decode(packet(header + payload + crc.crc.to_bytes(2, "little")))
    assert msg.msg_type == "UNKNOWN_60000"
    assert msg.msg_id == 60000


def test_two_frames_in_one_datagram_give_two_messages() -> None:
    msgs = Decoder().decode(packet(heartbeat(seq=1) + heartbeat(seq=2)))
    assert [m.seq for m in msgs] == [1, 2]


def test_raw_hex_can_be_disabled() -> None:
    [msg] = Decoder(include_raw_hex=False).decode(packet(heartbeat()))
    assert msg.raw_hex is None


def test_every_decoded_message_is_contract_valid(lines: list[dict[str, Any]]) -> None:
    decoder = Decoder()
    samples = [heartbeat(), command_long(signed=True), b"junk", v1_heartbeat()]
    for data in samples:
        for msg in decoder.decode(packet(data)):
            validate("mav_message", msg.to_json_dict())
    for line in lines:
        validate("mav_message", line["msg"])


def test_fixture_frames_decode_to_the_recorded_messages(lines: list[dict[str, Any]]) -> None:
    """Re-decoding every recorded raw frame reproduces the recorded entry (decoder is
    deterministic)."""
    decoder = Decoder()
    for line in lines:
        recorded = MavMessage.model_validate(line["msg"])
        src = (recorded.src_ip, recorded.src_port)
        pkt = RawPacket(
            bytes.fromhex(recorded.raw_hex or ""),
            recorded.ts,
            0.0,
            recorded.drone_id,
            src,
            ("127.0.0.1", recorded.dst_port),
            recorded.direction,
        )
        [decoded] = decoder.decode(pkt)
        assert decoded == recorded

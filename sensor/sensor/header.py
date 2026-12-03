"""Fast MAVLink header parsing (no pymavlink) for the forwarding hot path.

MAVLink 2: 0xFD len incompat compat seq sysid compid msgid(3, LE) payload crc(2) [signature(13)]
MAVLink 1: 0xFE len seq sysid compid msgid payload crc(2)
"""

from __future__ import annotations

from dataclasses import dataclass

MAGIC_V2 = 0xFD
MAGIC_V1 = 0xFE
SIGNED_FLAG = 0x01
SIGNATURE_LEN = 13


@dataclass(frozen=True, slots=True)
class FrameHeader:
    version: int
    length: int
    seq: int
    sys_id: int
    comp_id: int
    msg_id: int
    signed: bool
    frame_len: int


def parse_header(buf: bytes, offset: int = 0) -> FrameHeader | None:
    """Header of the frame starting at ``offset``, or None if it is not a complete frame."""
    avail = len(buf) - offset
    if avail < 1:
        return None
    magic = buf[offset]
    if magic == MAGIC_V2 and avail >= 10:
        length, incompat = buf[offset + 1], buf[offset + 2]
        signed = bool(incompat & SIGNED_FLAG)
        frame_len = 10 + length + 2 + (SIGNATURE_LEN if signed else 0)
        if avail < frame_len:
            return None
        msg_id = buf[offset + 7] | (buf[offset + 8] << 8) | (buf[offset + 9] << 16)
        return FrameHeader(
            2, length, buf[offset + 4], buf[offset + 5], buf[offset + 6], msg_id, signed, frame_len
        )
    if magic == MAGIC_V1 and avail >= 6:
        length = buf[offset + 1]
        frame_len = 6 + length + 2
        if avail < frame_len:
            return None
        return FrameHeader(
            1,
            length,
            buf[offset + 2],
            buf[offset + 3],
            buf[offset + 4],
            buf[offset + 5],
            False,
            frame_len,
        )
    return None


def split_frames(datagram: bytes) -> list[tuple[FrameHeader, bytes]]:
    """All complete frames in a datagram, in order; stops at the first byte that starts none."""
    frames: list[tuple[FrameHeader, bytes]] = []
    offset = 0
    while offset < len(datagram):
        header = parse_header(datagram, offset)
        if header is None:
            break
        frames.append((header, datagram[offset : offset + header.frame_len]))
        offset += header.frame_len
    return frames


def sender_sys_ids(datagram: bytes) -> set[int]:
    """sys_ids of the frames in a datagram (used for block matching)."""
    return {h.sys_id for h, _ in split_frames(datagram)}

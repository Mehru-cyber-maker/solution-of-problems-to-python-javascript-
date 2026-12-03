"""Decode a UDP datagram into contract-valid ``mav:messages`` entries (off the forwarding path)."""

from __future__ import annotations

from dataclasses import dataclass

from pymavlink.dialects.v20 import common as mavlink

from dronenet_common import Direction, MavMessage
from dronenet_common.jsonsafe import jsonsafe
from sensor.header import split_frames

MAX_RAW_BYTES = 280  # longest MAVLink 2 frame: 10 + 255 + 2 + 13


@dataclass(frozen=True, slots=True)
class RawPacket:
    """One datagram seen by the proxy, queued for decoding and publishing."""

    data: bytes
    ts: float
    recv_mono: float
    drone_id: int
    src: tuple[str, int]
    dst: tuple[str, int]
    direction: Direction


class Decoder:
    def __init__(self, include_raw_hex: bool = True) -> None:
        self._parser = mavlink.MAVLink(None)
        self._include_raw_hex = include_raw_hex

    def decode(self, pkt: RawPacket) -> list[MavMessage]:
        frames = split_frames(pkt.data)
        if not frames:
            return [self._bad_datagram(pkt)]
        out: list[MavMessage] = []
        for header, frame in frames:
            msg_type = "BAD_DATA"
            payload: dict[str, object]
            try:
                decoded = self._parser.decode(bytearray(frame))
                msg_type = decoded.get_type()
                fields = decoded.to_dict()
                fields.pop("mavpackettype", None)
                payload = jsonsafe(fields)
            except Exception as exc:  # bad CRC / malformed frame: publish as BAD_DATA
                payload = {"reason": "decode_error", "error": str(exc)[:200]}
            out.append(
                self._message(
                    pkt,
                    sys_id=header.sys_id,
                    comp_id=header.comp_id,
                    seq=header.seq,
                    msg_id=header.msg_id,
                    msg_type=msg_type,
                    length=header.length,
                    signed=header.signed,
                    payload=payload,
                    raw=frame,
                )
            )
        return out

    def _bad_datagram(self, pkt: RawPacket) -> MavMessage:
        return self._message(
            pkt,
            sys_id=0,
            comp_id=0,
            seq=0,
            msg_id=0,
            msg_type="BAD_DATA",
            length=min(len(pkt.data), 255),
            signed=False,
            payload={"reason": "no_mavlink_frame", "bytes": len(pkt.data)},
            raw=pkt.data[:MAX_RAW_BYTES],
        )

    def _message(self, pkt: RawPacket, *, raw: bytes, **fields: object) -> MavMessage:
        return MavMessage.model_validate(
            {
                "schema_version": 1,
                "ts": pkt.ts,
                "drone_id": pkt.drone_id,
                "src_ip": pkt.src[0],
                "src_port": pkt.src[1],
                "dst_port": pkt.dst[1],
                "direction": pkt.direction,
                "raw_hex": raw.hex() if self._include_raw_hex and raw else None,
                **fields,
            }
        )

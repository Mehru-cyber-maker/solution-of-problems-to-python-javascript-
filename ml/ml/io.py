"""Load ``mav:messages`` / ``mav:labels`` from recordings, synthetic files, or Redis directly.

Files use the format of ``scripts/record_fixture.py``: one JSON object per line,
``{"id": "<stream id>", "msg": {...}}`` for messages and ``{"id": "<stream id>", "label": {...}}``
for labels; ``.gz`` files are read transparently. Every entry is validated against its contract
model, so the dataset builder never trains on malformed data.

:class:`Msg` is the in-memory message: the contract fields plus the Redis stream ID (the message's
identity, used for ``evidence_msg_ids``). It satisfies ``dronenet_common.features.MessageLike``,
so training and inference feed the same object type to the single feature implementation.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dronenet_common import Label, MavMessage, streams


@dataclass(slots=True)
class Msg:
    stream_id: str
    ts: float
    drone_id: int
    src_ip: str
    src_port: int
    dst_port: int
    sys_id: int
    comp_id: int
    seq: int
    msg_id: int
    msg_type: str
    length: int
    signed: bool
    payload: dict[str, Any]
    direction: str
    raw_hex: str | None

    @property
    def endpoint(self) -> tuple[str, int]:
        return (self.src_ip, self.src_port)

    @classmethod
    def from_model(cls, stream_id: str, m: MavMessage) -> Msg:
        return cls(
            stream_id=stream_id,
            ts=m.ts,
            drone_id=m.drone_id,
            src_ip=m.src_ip,
            src_port=m.src_port,
            dst_port=m.dst_port,
            sys_id=m.sys_id,
            comp_id=m.comp_id,
            seq=m.seq,
            msg_id=m.msg_id,
            msg_type=m.msg_type,
            length=m.length,
            signed=m.signed,
            payload=dict(m.payload),
            direction=m.direction.value,
            raw_hex=m.raw_hex,
        )

    @classmethod
    def from_entry(cls, stream_id: str, entry: dict[str, Any]) -> Msg:
        return cls.from_model(stream_id, MavMessage.model_validate(entry))


def stream_id_key(stream_id: str) -> tuple[int, int]:
    ms, _, seq = stream_id.partition("-")
    return int(ms), int(seq or 0)


def _open_text(path: Path) -> io.TextIOBase:
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")  # type: ignore[return-value]
    return path.open("r", encoding="utf-8")  # type: ignore[return-value]


def iter_jsonl(path: str | Path) -> Iterator[dict[str, Any]]:
    with _open_text(Path(path)) as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{n}: invalid JSON: {exc}") from exc


def sort_messages(msgs: list[Msg]) -> list[Msg]:
    """Capture-time order (ties by stream ID): what the feature windows require."""
    msgs.sort(key=lambda m: (m.ts, stream_id_key(m.stream_id)))
    return msgs


def load_messages(path: str | Path) -> list[Msg]:
    """``{"id", "msg"}`` lines -> validated, time-ordered messages."""
    out = []
    for row in iter_jsonl(path):
        out.append(Msg.from_entry(str(row["id"]), row["msg"]))
    return sort_messages(out)


def load_labels(path: str | Path) -> list[Label]:
    """``{"id", "label"}`` lines (or bare label objects) -> validated labels, by time."""
    out = [Label.model_validate(row.get("label", row)) for row in iter_jsonl(path)]
    out.sort(key=lambda lbl: lbl.ts)
    return out


def _xrange_all(client: Any, stream: str, count: int) -> Iterator[tuple[str, dict[Any, Any]]]:
    start = "-"
    while True:
        batch = client.xrange(stream, min=start, max="+", count=count)
        if not batch:
            return
        for entry_id, fields in batch:
            sid = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
            yield sid, fields
        last = batch[-1][0]
        last = last.decode() if isinstance(last, bytes) else str(last)
        start = "(" + last  # exclusive range (Redis >= 6.2)
        if len(batch) < count:
            return


def load_messages_redis(client: Any, *, count: int = 10_000) -> list[Msg]:
    """Every entry currently in ``mav:messages`` (the stream is capped at ~1,000,000)."""
    out = [
        Msg.from_model(sid, streams.decode_entry(MavMessage, fields))
        for sid, fields in _xrange_all(client, streams.MESSAGES, count)
    ]
    return sort_messages(out)


def load_labels_redis(client: Any, *, count: int = 10_000) -> list[Label]:
    out = [
        streams.decode_entry(Label, fields)
        for _sid, fields in _xrange_all(client, streams.LABELS, count)
    ]
    out.sort(key=lambda lbl: lbl.ts)
    return out


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    if p.suffix == ".gz":
        with p.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
            gz.write(text.encode())
    else:
        p.write_text(text, encoding="utf-8")


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

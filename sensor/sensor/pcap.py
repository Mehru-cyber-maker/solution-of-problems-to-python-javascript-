"""Rolling PCAP files (Scapy), written by a worker thread and uploaded to MinIO.

Each forwarded datagram is written as IP/UDP with its original endpoints and capture time (link type
LINKTYPE_RAW). The IP and UDP headers are packed with ``struct``: building a Scapy packet object per
datagram costs ~300 µs of GIL time, which stalled the proxy's event loop at 3x design load (NFR-6).
Files rotate every ``rotate_s`` seconds or ``rotate_bytes`` bytes. A closed file is uploaded with
metadata; if the upload fails it stays in the local spool and is retried after the next rotation.
The spool keeps at most ``max_local_files`` files (oldest deleted first), so a MinIO outage cannot
fill the disk.
"""

from __future__ import annotations

import hashlib
import logging
import queue
import socket
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from scapy.utils import RawPcapWriter

from sensor.metrics import Metrics

log = logging.getLogger("sensor.pcap")

RECORD_OVERHEAD = 16 + 28  # pcap record header + IPv4/UDP headers
LINKTYPE_RAW = 101  # packets start with the IP header (v4 or v6)
Uploader = Callable[[Path, dict[str, str]], None]
_IPV4 = struct.Struct("!BBHHHBBH4s4s")
_IPV6 = struct.Struct("!IHBB16s16s")
_UDP = struct.Struct("!HHHH")


def _checksum(data: bytes) -> int:
    """RFC 1071 internet checksum."""
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


@lru_cache(maxsize=256)
def _addr(ip: str) -> tuple[int, bytes]:
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return family, socket.inet_pton(family, ip)


def ip_udp_packet(data: bytes, src: tuple[str, int], dst: tuple[str, int]) -> bytes:
    """An IPv4 or IPv6 packet carrying ``data`` in UDP from ``src`` to ``dst`` (valid checksums)."""
    fam_s, src_ip = _addr(src[0])
    fam_d, dst_ip = _addr(dst[0])
    udp_len = 8 + len(data)
    if fam_s == fam_d == socket.AF_INET:
        # UDP checksum 0 = "not computed", allowed over IPv4 (RFC 768); the IP checksum is set.
        udp = _UDP.pack(src[1], dst[1], udp_len, 0)
        header = _IPV4.pack(0x45, 0, 20 + udp_len, 0, 0x4000, 64, 17, 0, src_ip, dst_ip)
        header = header[:10] + struct.pack("!H", _checksum(header)) + header[12:]
        return header + udp + data
    # IPv6 (an IPv4 endpoint talking to an IPv6 one only happens with mapped addresses: map it)
    if fam_s == socket.AF_INET:
        src_ip = b"\0" * 10 + b"\xff\xff" + src_ip
    if fam_d == socket.AF_INET:
        dst_ip = b"\0" * 10 + b"\xff\xff" + dst_ip
    pseudo = src_ip + dst_ip + struct.pack("!I3xB", udp_len, 17)
    udp = _UDP.pack(src[1], dst[1], udp_len, 0)
    csum = _checksum(pseudo + udp + data) or 0xFFFF  # 0 is not allowed for UDP over IPv6
    udp = _UDP.pack(src[1], dst[1], udp_len, csum)
    return _IPV6.pack(6 << 28, udp_len, 17, 64, src_ip, dst_ip) + udp + data


@dataclass(frozen=True, slots=True)
class PcapItem:
    data: bytes
    ts: float
    src: tuple[str, int]
    dst: tuple[str, int]


class PcapRecorder:
    def __init__(
        self,
        directory: str | Path,
        metrics: Metrics,
        uploader: Uploader | None,
        *,
        rotate_s: float = 60.0,
        rotate_bytes: int = 50 * 1024 * 1024,
        max_local_files: int = 20,
        queue_max: int = 50_000,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.metrics = metrics
        self.uploader = uploader
        self.rotate_s = rotate_s
        self.rotate_bytes = rotate_bytes
        self.max_local_files = max_local_files
        self.clock = clock
        self._queue: queue.Queue[PcapItem | None] = queue.Queue(maxsize=queue_max)
        self._thread: threading.Thread | None = None
        self._writer: RawPcapWriter | None = None
        self._path: Path | None = None
        self._start_ts = 0.0
        self._end_ts = 0.0
        self._packets = 0
        self._bytes = 0
        self._file_no = 0
        self.pending: list[tuple[Path, dict[str, str]]] = []

    # ── producer side (event loop) ─────────────────────────────────────────────
    def offer(self, data: bytes, ts: float, src: tuple[str, int], dst: tuple[str, int]) -> None:
        try:
            self._queue.put_nowait(PcapItem(data, ts, src, dst))
        except queue.Full:
            self.metrics.inc("pcap_dropped_total")

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="pcap-writer", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        if self._thread is None:
            return
        self._queue.put(None)
        self._thread.join(timeout)
        self._thread = None

    # ── worker thread ─────────────────────────────────────────────────────────
    def _run(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                if self._writer and self.clock() - self._start_ts >= self.rotate_s:
                    self.rotate()
                continue
            if item is None:
                self.rotate()
                return
            self.write(item)

    def write(self, item: PcapItem) -> None:
        if self._writer is None:
            self._open(item.ts)
        elif item.ts - self._start_ts >= self.rotate_s or self._bytes >= self.rotate_bytes:
            self.rotate()
            self._open(item.ts)
        sec = int(item.ts)
        usec = min(round((item.ts - sec) * 1_000_000), 999_999)
        packet = ip_udp_packet(item.data, item.src, item.dst)
        if self._writer is None:  # opened above; keeps type checkers and -O runs honest
            raise RuntimeError("PCAP writer is not open")
        self._writer.write_packet(packet, sec=sec, usec=usec)
        self._packets += 1
        self._bytes += len(item.data) + RECORD_OVERHEAD
        self._end_ts = item.ts
        self.metrics.inc("pcap_packets_total")

    def _open(self, ts: float) -> None:
        self._file_no += 1
        stamp = datetime.fromtimestamp(ts, tz=UTC).strftime("%Y%m%dT%H%M%S")
        self._path = self.dir / f"sentinel-{stamp}-{self._file_no:05d}.pcap"
        self._writer = RawPcapWriter(
            str(self._path), linktype=LINKTYPE_RAW, append=False, sync=False
        )
        self._writer.write_header(None)  # write_packet() does not emit the global header itself
        self._start_ts = self._end_ts = ts
        self._packets = self._bytes = 0

    def rotate(self) -> None:
        """Close the current file (if any), then try to upload everything in the spool."""
        if self._writer is not None and self._path is not None:
            self._writer.close()
            meta = {
                "start-ts": f"{self._start_ts:.6f}",
                "end-ts": f"{self._end_ts:.6f}",
                "packets": str(self._packets),
                "bytes": str(self._path.stat().st_size),
                "sha256": hashlib.sha256(self._path.read_bytes()).hexdigest(),
                "source": "dronenet-sensor",
            }
            self.pending.append((self._path, meta))
            self._writer = None
            self._path = None
        self._upload_pending()
        self._enforce_spool_limit()

    def _upload_pending(self) -> None:
        if self.uploader is None:
            return
        while self.pending:
            path, meta = self.pending[0]
            try:
                self.uploader(path, meta)
            except Exception as exc:  # any upload failure: keep the file, retry later
                self.metrics.inc("pcap_upload_failures_total")
                log.warning(
                    "PCAP upload failed, kept for retry",
                    extra={"file": path.name, "error": str(exc)[:200]},
                )
                return
            path.unlink(missing_ok=True)
            self.pending.pop(0)
            self.metrics.inc("pcap_files_uploaded_total")
            log.info("PCAP uploaded", extra={"file": path.name, **meta})

    def _enforce_spool_limit(self) -> None:
        while len(self.pending) > self.max_local_files:
            path, _meta = self.pending.pop(0)
            path.unlink(missing_ok=True)
            self.metrics.inc("pcap_files_discarded_total")
            log.error("PCAP spool full: oldest file deleted", extra={"file": path.name})


def minio_uploader(endpoint: str, access_key: str, secret_key: str, bucket: str) -> Uploader:
    """Uploader for MinIO: objects are stored as pcaps/<YYYY>/<MM>/<DD>/<file> with metadata."""
    from urllib.parse import urlparse

    from minio import Minio

    url = urlparse(endpoint if "://" in endpoint else f"http://{endpoint}")
    client = Minio(
        url.netloc, access_key=access_key, secret_key=secret_key, secure=url.scheme == "https"
    )

    def upload(path: Path, meta: dict[str, str]) -> None:
        day = datetime.fromtimestamp(float(meta["start-ts"]), tz=UTC).strftime("%Y/%m/%d")
        client.fput_object(
            bucket,
            f"{day}/{path.name}",
            str(path),
            content_type="application/vnd.tcpdump.pcap",
            metadata=meta,
        )

    return upload

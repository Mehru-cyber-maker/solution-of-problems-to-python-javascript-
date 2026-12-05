"""Rolling PCAPs (FR-7): content, rotation by time and size, upload metadata, spool limit."""

from __future__ import annotations

import hashlib
from pathlib import Path

from scapy.layers.inet import IP, UDP
from scapy.layers.inet6 import IPv6
from scapy.packet import Raw
from scapy.utils import rdpcap

from sensor.metrics import Metrics
from sensor.pcap import PcapItem, PcapRecorder, ip_udp_packet
from tests.conftest import heartbeat

DRONE, GCS = ("127.0.0.1", 14580), ("127.0.0.1", 14550)


class FakeUploader:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.uploads: list[tuple[str, dict[str, str], bytes]] = []

    def __call__(self, path: Path, meta: dict[str, str]) -> None:
        if self.fail:
            raise ConnectionError("MinIO down")
        self.uploads.append((path.name, meta, path.read_bytes()))


def recorder(tmp_path: Path, uploader: FakeUploader | None, **kw: float) -> PcapRecorder:
    return PcapRecorder(tmp_path, Metrics(), uploader, **kw)  # type: ignore[arg-type]


def test_packets_are_written_with_endpoints_payload_and_time(tmp_path: Path) -> None:
    up = FakeUploader()
    rec = recorder(tmp_path, up)
    frame = heartbeat(seq=3)
    rec.write(PcapItem(frame, 1000.25, DRONE, GCS))
    rec.write(PcapItem(frame, 1000.5, GCS, DRONE))
    rec.rotate()
    [(name, meta, content)] = up.uploads
    path = tmp_path / "check.pcap"
    path.write_bytes(content)
    first, second = rdpcap(str(path))
    assert first[IP].src == "127.0.0.1"
    assert first[UDP].sport == 14580
    assert first[UDP].dport == 14550
    assert bytes(first[Raw].load) == frame
    assert float(first.time) == 1000.25
    assert second[UDP].sport == 14550
    assert meta["packets"] == "2"
    assert meta["start-ts"] == "1000.250000"
    assert meta["end-ts"] == "1000.500000"
    assert meta["sha256"] == hashlib.sha256(content).hexdigest()
    assert name.startswith("sentinel-")
    assert name.endswith(".pcap")
    assert not list(tmp_path.glob("sentinel-*"))  # uploaded files are removed from the spool


def test_rotates_every_rotate_s_seconds(tmp_path: Path) -> None:
    up = FakeUploader()
    rec = recorder(tmp_path, up, rotate_s=60)
    for ts in (0.0, 30.0, 59.9, 60.0, 90.0, 120.0):
        rec.write(PcapItem(heartbeat(), 1000 + ts, DRONE, GCS))
    rec.rotate()
    # files: [0, 30, 59.9], [60, 90], [120]
    assert [m["packets"] for _, m, _ in up.uploads] == ["3", "2", "1"]


def test_rotates_by_size(tmp_path: Path) -> None:
    up = FakeUploader()
    size = len(heartbeat()) + 44  # payload + record header + IP/UDP headers
    rec = recorder(tmp_path, up, rotate_bytes=size * 2)
    for i in range(5):
        rec.write(PcapItem(heartbeat(seq=i), 1000 + i * 0.1, DRONE, GCS))
    rec.rotate()
    assert [m["packets"] for _, m, _ in up.uploads] == ["2", "2", "1"]


def test_failed_uploads_stay_in_the_spool_and_are_retried(tmp_path: Path) -> None:
    up = FakeUploader(fail=True)
    rec = recorder(tmp_path, up)
    rec.write(PcapItem(heartbeat(), 1000.0, DRONE, GCS))
    rec.rotate()
    assert len(rec.pending) == 1
    assert rec.metrics.counters["pcap_upload_failures_total"] == 1
    up.fail = False
    rec.write(PcapItem(heartbeat(), 1001.0, DRONE, GCS))
    rec.rotate()
    assert len(up.uploads) == 2
    assert rec.pending == []


def test_spool_limit_deletes_oldest_files(tmp_path: Path) -> None:
    rec = recorder(tmp_path, FakeUploader(fail=True), max_local_files=2)
    for i in range(4):
        rec.write(PcapItem(heartbeat(), 1000.0 + i * 100, DRONE, GCS))
        rec.rotate()
    assert len(rec.pending) == 2
    assert len(list(tmp_path.glob("sentinel-*.pcap"))) == 2
    assert rec.metrics.counters["pcap_files_discarded_total"] == 2


def test_worker_thread_and_full_queue(tmp_path: Path) -> None:
    up = FakeUploader()
    rec = PcapRecorder(tmp_path, Metrics(), up, queue_max=3)
    for i in range(5):  # thread not started: queue holds 3
        rec.offer(heartbeat(seq=i), 1000.0 + i, DRONE, GCS)
    assert rec.metrics.counters["pcap_dropped_total"] == 2
    rec.start()
    rec.stop()
    assert [m["packets"] for _, m, _ in up.uploads] == ["3"]


def test_ipv6_endpoints(tmp_path: Path) -> None:
    up = FakeUploader()
    rec = recorder(tmp_path, up)
    rec.write(PcapItem(heartbeat(), 1000.0, ("::1", 14580), ("::1", 14550)))
    rec.rotate()
    path = tmp_path / "v6.pcap"
    path.write_bytes(up.uploads[0][2])
    assert rdpcap(str(path))[0][UDP].dport == 14550


def _scapy_checksums_agree(pkt: IP | IPv6) -> bool:
    """Scapy recomputes deleted checksum fields on build; they must equal the ones we wrote."""
    rebuilt = pkt.copy()
    if IP in pkt:
        del rebuilt[IP].chksum
    if pkt[UDP].chksum != 0:  # 0 = "not computed" (IPv4 only); Scapy would fill it in
        del rebuilt[UDP].chksum
    else:
        assert IP in pkt
    return bytes(rebuilt) == bytes(pkt)


def test_ip_udp_headers_are_valid_v4_and_v6() -> None:
    data = heartbeat(seq=7) + b"x"  # odd length exercises checksum padding
    v4 = IP(ip_udp_packet(data, ("127.0.0.1", 14580), ("10.1.2.3", 14550)))
    assert v4.src == "127.0.0.1"
    assert v4.dst == "10.1.2.3"
    assert v4.len == 20 + 8 + len(data)
    assert v4[UDP].sport == 14580
    assert v4[UDP].dport == 14550
    assert bytes(v4[Raw].load) == data
    assert _scapy_checksums_agree(v4)
    v6 = IPv6(ip_udp_packet(data, ("::1", 14580), ("fe80::1", 14550)))
    assert v6.src == "::1"
    assert v6.dst == "fe80::1"
    assert v6.plen == 8 + len(data)
    assert v6[UDP].chksum != 0
    assert _scapy_checksums_agree(v6)
    mixed = IPv6(ip_udp_packet(data, ("127.0.0.1", 1), ("::1", 2)))
    assert mixed.src == "::ffff:127.0.0.1"
    assert _scapy_checksums_agree(mixed)


def test_microsecond_rounding_never_overflows(tmp_path: Path) -> None:
    up = FakeUploader()
    rec = recorder(tmp_path, up)
    rec.write(PcapItem(heartbeat(), 1000.9999997, DRONE, GCS))
    rec.rotate()
    path = tmp_path / "r.pcap"
    path.write_bytes(up.uploads[0][2])
    assert 1000.99999 < float(rdpcap(str(path))[0].time) < 1001.0

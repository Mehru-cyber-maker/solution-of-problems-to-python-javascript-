"""PCAP access through short-lived pre-signed MinIO URLs only (FR-36, CLAUDE.md security baseline).

The sensor uploads rolling captures as ``<YYYY>/<MM>/<DD>/<file>.pcap`` with metadata. The API lists
them and hands out a GET URL that expires after ``MINIO_PRESIGN_TTL_S`` (default 300 s, at most
1 h); it never streams capture bytes itself and never exposes MinIO credentials.

Signing is local: the client for signing is configured with the endpoint the *browser* reaches
(``MINIO_PUBLIC_ENDPOINT``) and a fixed region, so no request to MinIO is needed to sign.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Protocol
from urllib.parse import urlparse

from app.config import BackendConfig

OBJECT_NAME = re.compile(r"^[0-9]{4}/[0-9]{2}/[0-9]{2}/[A-Za-z0-9._-]{1,200}\.pcap(ng)?$")
PREFIX = re.compile(r"^[0-9]{4}(/[0-9]{2}(/[0-9]{2})?)?/?$")


@dataclass(frozen=True)
class PcapObject:
    object_name: str
    size: int
    last_modified: float | None
    metadata: dict[str, str] = field(default_factory=dict)


class PcapStore(Protocol):
    def list(self, prefix: str, limit: int) -> list[PcapObject]: ...
    def presign(self, object_name: str, ttl_s: int) -> str: ...


def _client(endpoint: str, cfg: BackendConfig):  # type: ignore[no-untyped-def]
    from minio import Minio

    url = urlparse(endpoint if "://" in endpoint else f"http://{endpoint}")
    return Minio(
        url.netloc,
        access_key=cfg.minio_access_key,
        secret_key=cfg.minio_secret_key,
        secure=url.scheme == "https",
        region=cfg.minio_region,
    )


class MinioPcapStore:
    def __init__(self, cfg: BackendConfig) -> None:
        self.bucket = cfg.minio_bucket_pcaps
        self._internal = _client(cfg.minio_endpoint, cfg)
        self._public = _client(cfg.minio_public_endpoint or cfg.minio_endpoint, cfg)

    def list(self, prefix: str, limit: int) -> list[PcapObject]:
        out: list[PcapObject] = []
        for obj in self._internal.list_objects(
            self.bucket, prefix=prefix or None, recursive=True, include_user_meta=True
        ):
            if obj.object_name is None or not OBJECT_NAME.match(obj.object_name):
                continue
            meta = {
                k.lower().removeprefix("x-amz-meta-"): str(v)
                for k, v in (obj.metadata or {}).items()
                if k.lower().startswith("x-amz-meta-")
            }
            out.append(
                PcapObject(
                    object_name=obj.object_name,
                    size=int(obj.size or 0),
                    last_modified=obj.last_modified.timestamp() if obj.last_modified else None,
                    metadata=meta,
                )
            )
            if len(out) >= limit:
                break
        return out

    def presign(self, object_name: str, ttl_s: int) -> str:
        return str(
            self._public.presigned_get_object(
                self.bucket, object_name, expires=timedelta(seconds=ttl_s)
            )
        )


def make_store(cfg: BackendConfig) -> PcapStore | None:
    """None (endpoints answer 503) when MinIO credentials are not configured."""
    if not cfg.minio_access_key or not cfg.minio_secret_key:
        return None
    return MinioPcapStore(cfg)

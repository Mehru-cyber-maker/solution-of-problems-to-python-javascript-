"""Incident embeddings for similarity search (FR-37).

``HashingEmbedder`` is deterministic and offline (no model download, no API): lower-cased word
unigrams and bigrams are hashed (BLAKE2b) into 384 signed buckets and L2-normalised, so cosine
similarity measures shared vocabulary such as attack type, message types, sys_ids and endpoints.
Tests get identical vectors on every machine.

384 dimensions match common local sentence-embedding models (e.g. all-MiniLM-L6-v2), so a semantic
embedder can replace it behind ``Embedder`` without a schema change; ``embedding_model`` records
which one produced each row, and rows are re-embedded when it changes.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import re
from typing import Protocol

DIM = 384
_TOKEN = re.compile(r"[a-z0-9_]+(?:[.:][a-z0-9_]+)*")


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, text: str) -> list[float]: ...


class HashingEmbedder:
    name = "hashing-v1"
    dim = DIM

    def embed(self, text: str) -> list[float]:
        tokens = _TOKEN.findall(text.lower())
        features = tokens + [f"{a} {b}" for a, b in itertools.pairwise(tokens)]
        vec = [0.0] * self.dim
        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % self.dim
            vec[index] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            # Empty text: a fixed unit vector (cosine distance is undefined for the zero vector).
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]


def incident_text(
    title: str, summary: str, attack_type: str | None, notes: str, drone_id: int | None = None
) -> str:
    """What an incident is embedded from (the same fields search queries are compared against)."""
    parts = [title, attack_type or "", f"drone {drone_id}" if drone_id else "", summary, notes]
    return "\n".join(p for p in parts if p)

"""Content-addressed cache for document embeddings.

Rebuilding a knowledge base re-embeds every chunk, and the embedding API calls
are what make a rebuild slow. A chunk whose text has not changed gets the same
vector, so the vector is kept here, keyed by the embedding model and a hash of
the exact text sent to it. Rebuilding after one lesson changed then only calls
the API for that lesson's new or edited chunks.

Only document embeddings are cached (``search_document``); queries are not.
The key covers every setting that changes the vector (binding, model,
dimension, endpoint), so switching models simply misses the cache.
"""

from __future__ import annotations

from array import array
import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import closing
import hashlib
import logging
import os
from pathlib import Path
import sqlite3
import threading
from typing import Any

logger = logging.getLogger(__name__)

Vector = list[float]
Compute = Callable[[list[str]], Awaitable[list[Vector]]]

_lock = threading.Lock()
_override_path: Path | None = None


def cache_path() -> Path:
    if _override_path is not None:
        return _override_path
    from deeptutor.services.path_service import get_path_service

    return get_path_service().workspace_root / "embedding_cache" / "coco.sqlite3"


def set_cache_path(path: Path | None) -> None:
    """Point the cache somewhere else (tests); ``None`` restores the default."""
    global _override_path
    _override_path = path


def _enabled() -> bool:
    # Test suites embed with fake vectors; keep them out of the real cache.
    return _override_path is not None or "PYTEST_CURRENT_TEST" not in os.environ


def model_key(fingerprint: Any) -> str:
    return hashlib.sha256(repr(fingerprint).encode("utf-8")).hexdigest()[:16]


def text_key(model: str, text: str) -> str:
    return hashlib.sha256(f"{model}\0{text}".encode()).hexdigest()


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector BLOB NOT NULL)")
    return conn


def _pack(vector: Sequence[float]) -> bytes:
    return array("d", vector).tobytes()


def _unpack(blob: bytes) -> Vector:
    values = array("d")
    values.frombytes(blob)
    return values.tolist()


def lookup(model: str, texts: Sequence[str]) -> list[Vector | None]:
    keys = [text_key(model, t) for t in texts]
    found: dict[str, Vector] = {}
    with _lock, closing(_connect(cache_path())) as conn, conn:
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            marks = ",".join("?" * len(chunk))
            rows = conn.execute(f"SELECT key, vector FROM vectors WHERE key IN ({marks})", chunk)  # nosec B608 - placeholders only
            found.update((key, _unpack(blob)) for key, blob in rows)
    return [found.get(k) for k in keys]


def store(model: str, texts: Sequence[str], vectors: Sequence[Sequence[float]]) -> None:
    rows = [(text_key(model, t), _pack(v)) for t, v in zip(texts, vectors, strict=True)]
    with _lock, closing(_connect(cache_path())) as conn, conn:
        conn.executemany("INSERT OR REPLACE INTO vectors (key, vector) VALUES (?, ?)", rows)


async def embed_with_cache(fingerprint: Any, texts: list[str], compute: Compute) -> list[Vector]:
    """Return vectors for ``texts``; only the cache misses go to ``compute``.

    A broken cache never blocks indexing: any cache error falls back to
    embedding everything.
    """
    if fingerprint is None or not texts or not _enabled():
        return await compute(texts)
    model = model_key(fingerprint)
    try:
        cached = await asyncio.to_thread(lookup, model, texts)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("Embedding cache unavailable, embedding all %d chunks: %s", len(texts), exc)
        return await compute(texts)
    missing = [i for i, v in enumerate(cached) if v is None]
    if missing:
        fresh = await compute([texts[i] for i in missing])
        try:
            await asyncio.to_thread(store, model, [texts[i] for i in missing], fresh)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Could not save %d embeddings to the cache: %s", len(fresh), exc)
        for i, vector in zip(missing, fresh, strict=True):
            cached[i] = vector
    logger.info("Embedding cache: %d reused, %d computed", len(texts) - len(missing), len(missing))
    return [v for v in cached if v is not None]

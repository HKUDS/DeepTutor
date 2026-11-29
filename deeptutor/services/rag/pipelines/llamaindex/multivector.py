"""Multi-vector (late-interaction) retrieval for the LlamaIndex pipeline.

OmniEVIE (tencent/OmniEVIE-4B) is a late-interaction retriever: a document is
a set of vectors (at most 128 of 64 dims) and a query scores it by MaxSim,
each query token taking its best-matching document vector. One pooled vector
per chunk, which is all LlamaIndex's vector store holds, throws that away.

So when the active embedding provider is flagged ``multi_vector`` (the
``omnievie`` provider):

* every published index version also stores its nodes' document vectors, in
  ``multivector.npz`` beside the docstore, fetched from the server's
  ``/v1/multivector`` (docs-for-dev/MULTI_VECTOR_EMBEDDING.md). A server can
  cache what it encoded for ``/v1/embeddings``, so this need not cost a second
  pass over the corpus.
* the dense leg of retrieval, hybrid or vector-only, scoped or not, scores
  every searchable node by OmniEVIE's MaxSim (Tencent's
  ``ThreeStageIndex._noise_floor_maxsim``: the query gate's token weights and
  a boost past the noise floor) instead of asking the vector store for its
  nearest vectors. BM25 fusion and the optional reranker are unchanged.

Every node is scored: a node is ~8 KiB of int8, so an exact scan of a
knowledge base takes a fraction of a second, and Tencent's own index scans
exactly below 5000 records. An index version without the file (another
embedding provider, or one built before this module) keeps the stock
retrievers.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
from pathlib import Path
import threading
from typing import Any

import httpx
from llama_index.core.retrievers import BaseRetriever
from llama_index.core.schema import MetadataMode, NodeWithScore, QueryBundle
import numpy as np

logger = logging.getLogger(__name__)

STORE_FILENAME = "multivector.npz"
DIM = 64
SCALE = 127.0
NOISE_THETA = 0.38  # omnievie/index.py
NOISE_BETA = 2.5
_SCORE_MAX = 1.0 + NOISE_BETA * (1.0 - NOISE_THETA)  # a token's boosted best at cosine 1
_NODES_PER_SCAN = 2048
# A CPU server can take several seconds a chunk, and a cold one loads its model first.
_REQUEST_TIMEOUT = 600


def service_root(config: Any = None) -> str | None:
    """The multi-vector server behind the active embedding profile, or None
    when its provider is not flagged ``multi_vector``."""
    from deeptutor.services.config.provider_runtime import EMBEDDING_PROVIDERS

    try:
        if config is None:
            from deeptutor.services.embedding import get_embedding_config

            config = get_embedding_config()
    except Exception:
        return None
    spec = EMBEDDING_PROVIDERS.get(str(getattr(config, "binding", "") or ""))
    if spec is None or not spec.multi_vector:
        return None
    url = str(getattr(config, "effective_url", None) or getattr(config, "base_url", None) or "")
    url = url.rstrip("/")
    for suffix in ("/embeddings", "/v1"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    return url or None


def _post(root: str, kind: str, texts: list[str]) -> list[dict]:
    from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled

    timeout = httpx.Timeout(connect=10.0, read=_REQUEST_TIMEOUT, write=10.0, pool=10.0)
    with httpx.Client(timeout=timeout, verify=not disable_ssl_verify_enabled()) as client:
        response = client.post(f"{root}/v1/multivector", json={"input": texts, "kind": kind})
    if response.status_code != 200:
        detail = response.text[:300]
        raise RuntimeError(f"Multi-vector server answered {response.status_code}: {detail}")
    return response.json()["data"]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _searchable(node: Any) -> bool:
    metadata = getattr(node, "metadata", None) or {}
    return metadata.get("page_status") in (None, "searchable")


# ── the store ─────────────────────────────────────────────────────────────


class _Store:
    """Node ids, their vectors' row ranges and the int8 vectors of one version."""

    def __init__(
        self, ids: np.ndarray, digests: np.ndarray, offsets: np.ndarray, codes: np.ndarray
    ):
        self.ids = [str(i) for i in ids]
        self.digests = [str(d) for d in digests]
        self.offsets = offsets.astype(np.int64)
        self.codes = codes
        self.position = {node_id: i for i, node_id in enumerate(self.ids)}

    def by_digest(self) -> dict[str, np.ndarray]:
        return {
            d: self.codes[self.offsets[i] : self.offsets[i + 1]] for i, d in enumerate(self.digests)
        }


_STORES: dict[str, tuple[int, _Store]] = {}
_STORES_LOCK = threading.Lock()


def load_store(storage_dir: Path | str | None) -> _Store | None:
    if storage_dir is None:
        return None
    path = Path(storage_dir) / STORE_FILENAME
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    key = str(path)
    with _STORES_LOCK:
        hit = _STORES.get(key)
        if hit is not None and hit[0] == stamp:
            return hit[1]
    with np.load(path, allow_pickle=False) as blob:
        store = _Store(blob["ids"], blob["digests"], blob["offsets"], blob["codes"])
    with _STORES_LOCK:
        _STORES[key] = (stamp, store)
        while len(_STORES) > 4:
            _STORES.pop(next(iter(_STORES)))
    return store


def build_store(storage_dir: Path, *, previous: Path | None = None) -> int:
    """Write the version's document vectors; returns how many nodes it holds.

    Vectors already in this version's store or in ``previous`` (the version an
    add copied) are reused by their text; the rest come from the server.
    Nothing happens unless the active embedding provider is ``multi_vector``.
    """
    root = service_root()
    if root is None:
        return 0
    from .vector_store import load_index

    storage_dir = Path(storage_dir)
    known: dict[str, np.ndarray] = {}
    for source in (previous, storage_dir):
        store = load_store(source) if source is not None else None
        if store is not None:
            known.update(store.by_digest())

    index = load_index(storage_dir)
    ids, digests, parts = [], [], []
    for node_id, node in index.docstore.docs.items():
        if not _searchable(node):
            continue
        text = node.get_content(metadata_mode=MetadataMode.EMBED)
        digest = _digest(text)
        codes = known.get(digest)
        if codes is None:
            item = _post(root, "document", [text])[0]
            codes = np.frombuffer(base64.b64decode(item["codes"]), np.int8).reshape(
                item["count"], DIM
            )
            known[digest] = codes
        ids.append(node_id)
        digests.append(digest)
        parts.append(codes)
    if not ids:
        raise ValueError("No searchable nodes to store multi-vector embeddings for.")
    offsets = np.zeros(len(parts) + 1, np.int64)
    np.cumsum([p.shape[0] for p in parts], out=offsets[1:])
    path = storage_dir / STORE_FILENAME
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "wb") as handle:
        np.savez(
            handle,
            ids=np.array(ids),
            digests=np.array(digests),
            offsets=offsets,
            codes=np.concatenate(parts).astype(np.int8),
        )
    os.replace(tmp, path)
    logger.info(
        "Multi-vector embeddings for %d nodes (%d vectors) in %s", len(ids), int(offsets[-1]), path
    )
    return len(ids)


# ── retrieval ─────────────────────────────────────────────────────────────


def _encode_query(root: str, query: str) -> tuple[np.ndarray, np.ndarray]:
    item = _post(root, "query", [query])[0]
    vectors = np.frombuffer(base64.b64decode(item["vectors"]), np.float32).reshape(
        item["count"], DIM
    )
    weights = np.frombuffer(base64.b64decode(item["weights"]), np.float32)
    return vectors, weights


def maxsim_scores(
    store: _Store, vectors: np.ndarray, weights: np.ndarray, positions: np.ndarray
) -> np.ndarray:
    """OmniEVIE's noise-floor MaxSim of one query against the nodes at ``positions``."""
    scores = np.empty(len(positions), np.float32)
    query = vectors / SCALE
    for start in range(0, len(positions), _NODES_PER_SCAN):
        chunk = positions[start : start + _NODES_PER_SCAN]
        lo, hi = store.offsets[chunk], store.offsets[chunk + 1]
        rows = np.concatenate([np.arange(a, b) for a, b in zip(lo, hi)])
        sim = query @ store.codes[rows].astype(np.float32).T  # [L, rows]
        starts = np.concatenate(([0], np.cumsum(hi - lo)[:-1]))
        best = np.maximum.reduceat(sim, starts, axis=1)  # [L, nodes]
        boosted = best + NOISE_BETA * np.maximum(best - NOISE_THETA, 0.0)
        scores[start : start + len(chunk)] = weights @ boosted
    return scores


class MaxSimRetriever(BaseRetriever):
    """The ``top_k`` nodes by MaxSim, from ``index``'s docstore (a scoped index's
    holds only the nodes in scope)."""

    def __init__(
        self, index: Any, store: _Store, root: str, top_k: int, node_ids: set[str] | None = None
    ):
        super().__init__()
        self._index = index
        self._store = store
        self._root = root
        self._top_k = max(1, int(top_k))
        wanted = (
            [store.position[n] for n in node_ids if n in store.position]
            if node_ids is not None
            else range(len(store.ids))
        )
        self._positions = np.fromiter(wanted, np.int64)

    def _retrieve(self, query_bundle: QueryBundle) -> list[NodeWithScore]:
        if not self._positions.size or not query_bundle.query_str.strip():
            return []
        vectors, weights = _encode_query(self._root, query_bundle.query_str)
        scores = maxsim_scores(self._store, vectors, weights, self._positions)
        top = np.argsort(-scores)[: self._top_k]
        norm = max(float(weights.sum()) * _SCORE_MAX, 1e-6)
        hits = []
        docstore = self._index.docstore
        for j in top:
            node = docstore.get_node(self._store.ids[int(self._positions[j])], raise_error=False)
            if node is not None:
                hits.append(NodeWithScore(node=node, score=float(scores[j]) / norm))
        return hits


def retriever(
    index: Any, storage_dir: Path | str | None, top_k: int, node_ids: set[str] | None = None
):
    """A MaxSim retriever for this version when it stores multi-vector embeddings, else None."""
    root = service_root()
    store = load_store(storage_dir) if root is not None else None
    if store is None:
        return None
    return MaxSimRetriever(index, store, root, top_k, node_ids=node_ids)


__all__ = [
    "STORE_FILENAME",
    "build_store",
    "load_store",
    "maxsim_scores",
    "retriever",
    "service_root",
]

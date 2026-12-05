"""Retriever composition for the LlamaIndex RAG pipeline."""

from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import logging
from pathlib import Path
import shutil
from typing import Any

from llama_index.core.llms.mock import MockLLM
from llama_index.core.retrievers import BaseRetriever, QueryFusionRetriever
from llama_index.core.retrievers.fusion_retriever import FUSION_MODES
from llama_index.core.vector_stores.utils import node_to_metadata_dict

from .config import (
    HYBRID_PROFILE,
    VECTOR_PROFILE,
    RetrievalConfig,
    normalize_retrieval_profile,
    retrieval_config_from_settings,
)
from .rerank import rerank_nodes

logger = logging.getLogger(__name__)

BM25_PERSIST_DIRNAME = "bm25_retriever"
_BM25_TOKEN_PATTERN_FILENAME = "token_pattern.txt"
_BM25_SNAPSHOT_FILENAME = "snapshot.json"
# Split word runs before adjacent dotted numbers, retaining single-character terms.
# Check for an identifier only at the start of a digit run to avoid quadratic scans.
BM25_TOKEN_PATTERN = r"(?u)\b[vV]\d+(?:\.\d+)+|\d+(?:\.\d+)+|(?:(?!(?<!\d)\d+\.\d)\w)+"


class _MatchedOnlyRetriever(BaseRetriever):
    """Pass on only BM25 hits that matched a query term (score > 0).

    When no query term matches (e.g. a Japanese or Chinese query, which the
    whitespace tokenizer keeps as one long token) BM25 still returns top-k
    nodes at score 0, and reciprocal-rank fusion ranks them like real hits.
    """

    def __init__(self, inner: Any) -> None:
        super().__init__()
        self._inner = inner

    def _retrieve(self, query_bundle: Any) -> list[Any]:
        return [hit for hit in self._inner.retrieve(query_bundle) if (hit.score or 0) > 0]


def _import_bm25_retriever():
    try:
        from llama_index.retrievers.bm25 import BM25Retriever

        return BM25Retriever
    except ImportError:
        return None


def _bm25_persist_dir(storage_dir: Path) -> Path:
    return storage_dir / BM25_PERSIST_DIRNAME


def _uses_current_bm25_tokens(persist_dir: Path) -> bool:
    pattern = persist_dir / _BM25_TOKEN_PATTERN_FILENAME
    return pattern.is_file() and pattern.read_text(encoding="utf-8") == BM25_TOKEN_PATTERN


def _bm25_snapshot(storage_dir: Path, persist_dir: Path) -> dict[str, Any]:
    with (storage_dir / "docstore.json").open("rb") as docstore:
        docstore_digest = hashlib.file_digest(docstore, "sha256").hexdigest()
    return {
        "docstore_sha256": docstore_digest,
        "files": {
            path.name: path.stat().st_size
            for path in persist_dir.iterdir()
            if path.name != _BM25_SNAPSHOT_FILENAME and path.is_file()
        },
    }


def record_bm25_snapshot(storage_dir: Path, staged_dir: Path) -> None:
    """Bind the staged sidecar to its persisted docstore before publishing it."""
    snapshot = _bm25_snapshot(storage_dir, staged_dir)
    (staged_dir / _BM25_SNAPSHOT_FILENAME).write_text(json.dumps(snapshot), encoding="utf-8")


def has_complete_bm25_sidecar(index: Any, storage_dir: Path) -> bool:
    """Reuse a sidecar only when it belongs to the resumed docstore."""
    persist_dir = _bm25_persist_dir(storage_dir)
    try:
        if not _uses_current_bm25_tokens(persist_dir):
            return False
        snapshot_path = persist_dir / _BM25_SNAPSHOT_FILENAME
        if snapshot_path.exists():
            return json.loads(snapshot_path.read_text(encoding="utf-8")) == _bm25_snapshot(
                storage_dir, persist_dir
            )
        # Older sidecars have no snapshot record. Load them without copying the
        # corpus into memory and verify the saved nodes against the docstore.
        bm25_cls = _import_bm25_retriever()
        if bm25_cls is None:
            return False
        corpus = bm25_cls.from_persist_dir(str(persist_dir), mmap=True).corpus
        nodes = dict(index.docstore.docs)
        for row in corpus:
            node = nodes.pop(row["node_id"], None)
            if node is None or row != (node_to_metadata_dict(node) | {"node_id": node.node_id}):
                return False
        return not nodes
    except Exception as exc:  # noqa: BLE001 - unreadable accelerators can be rebuilt
        logger.debug("Cannot reuse BM25 sidecar from %s: %s", persist_dir, exc)
        return False


def _set_similarity_top_k(retriever: Any, top_k: int) -> Any:
    if hasattr(retriever, "similarity_top_k"):
        retriever.similarity_top_k = top_k
    return retriever


def _corpus_size(index: Any) -> int | None:
    """Best-effort count of indexed nodes (the BM25 corpus size)."""
    docstore = getattr(index, "docstore", None)
    docs = getattr(docstore, "docs", None)
    if isinstance(docs, dict):
        return len(docs)
    return None


def bm25_available() -> bool:
    """Whether LlamaIndex's BM25 retriever package is importable.

    Exposed so status surfaces can distinguish the *configured* retrieval
    profile from the *effective* one: on Python 3.14 the BM25 dependency is
    marker-excluded, and a deployment configured for hybrid then runs
    vector-only without any signal otherwise (#1792).
    """
    return _import_bm25_retriever() is not None


def effective_retrieval_profile(profile: str | None) -> str:
    """The retrieval profile that would actually run, given BM25 availability.

    A hybrid configuration degrades to vector-only when the BM25 package is
    missing; vector-only configurations are unaffected.
    """
    normalized = normalize_retrieval_profile(profile)
    if normalized == HYBRID_PROFILE and not bm25_available():
        return VECTOR_PROFILE
    return normalized


@lru_cache(maxsize=4)
def _rebuilt_bm25_retriever(bm25_cls: Any, index: Any, top_k: int) -> Any:
    """Reuse a rebuild for this loaded index; published versions load new identities."""
    return bm25_cls.from_defaults(
        index=index, similarity_top_k=top_k, token_pattern=BM25_TOKEN_PATTERN
    )


def build_bm25_retriever(index: Any, storage_dir: Path, *, top_k: int) -> Any | None:
    """Build or load LlamaIndex's official BM25 retriever if available."""
    top_k = max(1, int(top_k))
    # BM25 raises ("k of N is larger than the number of available scores") when
    # similarity_top_k exceeds the corpus size — so a small knowledge base (e.g. a
    # single short document) would crash hybrid retrieval at query time. Clamp to
    # the node count so it returns what it has instead of erroring.
    corpus_size = _corpus_size(index)
    if corpus_size:
        top_k = min(top_k, corpus_size)
    bm25_cls = _import_bm25_retriever()
    if bm25_cls is None:
        # #1792: an INFO line was invisible in normal runs, so deployments on
        # Python 3.14 (where the BM25 dependency is marker-excluded) ran
        # vector-only without ever knowing. The configured profile is not the
        # effective one — say so at warning level.
        logger.warning(
            "LlamaIndex BM25 retriever package is not installed; configured "
            "retrieval profile will run vector-only. Install "
            "'llama-index-retrievers-bm25' to restore hybrid retrieval."
        )
        return None

    persist_dir = _bm25_persist_dir(storage_dir)
    if persist_dir.exists():
        try:
            if _uses_current_bm25_tokens(persist_dir):
                retriever = bm25_cls.from_persist_dir(str(persist_dir))
                # The upstream adapter does not persist its token_pattern.
                retriever.token_pattern = BM25_TOKEN_PATTERN
                return _set_similarity_top_k(retriever, top_k)
            logger.info("Using document-based BM25 for outdated persisted tokenization")
        except Exception as exc:
            logger.warning("Failed to load persisted BM25 retriever from %s: %s", persist_dir, exc)

    try:
        return _rebuilt_bm25_retriever(bm25_cls, index, top_k)
    except Exception as exc:
        logger.warning("Failed to build BM25 retriever; falling back to vector retrieval: %s", exc)
        return None


def persist_bm25_retriever(index: Any, storage_dir: Path, *, top_k: int) -> bool:
    """Persist BM25 sidecar index for faster hybrid retrieval.

    Missing optional dependencies are non-fatal because hybrid retrieval can
    still be enabled in deployments that install ``llama-index-retrievers-bm25``.
    """
    top_k = max(1, int(top_k))
    bm25_cls = _import_bm25_retriever()
    if bm25_cls is None:
        return False

    persist_dir = _bm25_persist_dir(storage_dir)
    if persist_dir.exists():
        shutil.rmtree(persist_dir, ignore_errors=True)

    try:
        retriever = bm25_cls.from_defaults(
            index=index, similarity_top_k=top_k, token_pattern=BM25_TOKEN_PATTERN
        )
    except Exception as exc:
        logger.warning("Failed to build BM25 retriever for persistence: %s", exc)
        return False

    if not hasattr(retriever, "persist"):
        return False

    persist_dir.mkdir(parents=True, exist_ok=True)
    try:
        retriever.persist(str(persist_dir))
        (persist_dir / _BM25_TOKEN_PATTERN_FILENAME).write_text(
            BM25_TOKEN_PATTERN, encoding="utf-8"
        )
        return True
    except Exception as exc:
        logger.warning("Failed to persist BM25 retriever to %s: %s", persist_dir, exc)
        return False


def _dense_retriever(
    index: Any, storage_dir: Path | None, top_k: int, node_ids: set[str] | None = None
) -> Any:
    """The dense leg: MaxSim where the version stores multi-vector embeddings
    (multivector.py), else the vector store's nearest neighbours."""
    from . import multivector

    try:
        found = multivector.retriever(index, storage_dir, top_k, node_ids=node_ids)
    except Exception:
        logger.exception("Multi-vector store unreadable in %s; using the vector store", storage_dir)
        found = None
    return found if found is not None else index.as_retriever(similarity_top_k=top_k)


def build_retriever(
    index: Any,
    storage_dir: Path,
    *,
    top_k: int = 5,
    config: RetrievalConfig | None = None,
) -> Any:
    """Compose the retrieval stack from official LlamaIndex retrievers."""
    top_k = max(1, int(top_k))
    retrieval_config = config or retrieval_config_from_settings()
    if retrieval_config.profile == VECTOR_PROFILE:
        return _dense_retriever(index, storage_dir, top_k)

    bm25_top_k = retrieval_config.candidate_top_k(top_k, retrieval_config.bm25_top_k_multiplier)
    bm25_retriever = build_bm25_retriever(index, storage_dir, top_k=bm25_top_k)
    if bm25_retriever is None:
        # Only reachable for non-vector profiles: the configured stack
        # degrades to vector-only here, and the operator must know (#1792).
        logger.warning(
            "Retrieval profile %r requires BM25 but it is unavailable; "
            "running vector-only. Install 'llama-index-retrievers-bm25' "
            "or switch the profile to 'vector'.",
            retrieval_config.profile,
        )
        return _dense_retriever(index, storage_dir, top_k)

    if retrieval_config.profile == HYBRID_PROFILE:
        vector_top_k = retrieval_config.candidate_top_k(
            top_k, retrieval_config.vector_top_k_multiplier
        )
        vector_retriever = _dense_retriever(index, storage_dir, vector_top_k)
        return QueryFusionRetriever(
            [vector_retriever, _MatchedOnlyRetriever(bm25_retriever)],
            llm=MockLLM(),
            mode=FUSION_MODES.RECIPROCAL_RANK,
            similarity_top_k=top_k,
            num_queries=retrieval_config.fusion_num_queries,
            use_async=False,
        )

    return _dense_retriever(index, storage_dir, top_k)


def retrieve_nodes(
    index: Any,
    storage_dir: Path,
    query: str,
    *,
    top_k: int = 5,
) -> list[Any]:
    """Run first-stage retrieval and the optional cross-encoder reranker."""
    config = retrieval_config_from_settings()
    candidate_top_k = config.rerank_candidate_top_k(top_k)
    retriever = build_retriever(
        index,
        storage_dir,
        top_k=candidate_top_k,
        config=config,
    )
    candidates = retriever.retrieve(query)
    if not config.reranker_model:
        return candidates[: max(1, int(top_k))]

    return rerank_nodes(
        query,
        candidates,
        top_k=top_k,
        model_name=config.reranker_model,
    )


def _scope_key(value: str) -> str:
    """Normalise a path-ish document identity for exact, case-sensitive comparison."""
    return value.replace("\\", "/").strip("/")


def _scope_matcher(document_keys: tuple[str, ...], raw_root: Path | None) -> Any:
    """Membership test for one KB's document keys against its loaded nodes.

    Source-schema nodes carry ``document_key`` (the path relative to the KB's
    ``raw`` directory). Plain-text documents are ingested with only a
    ``file_path`` (#2374) — the absolute location under that same ``raw``
    directory — so those match by raw-relative position instead. A same-named
    file in another folder is a different document and never matches, and
    neither does one whose path differs only by case.
    """
    keys = {_scope_key(key) for key in document_keys if str(key).strip()}
    raw_resolved = raw_root.resolve() if raw_root is not None else None

    def node_in_scope(node: Any) -> bool:
        metadata = getattr(node, "metadata", None)
        metadata = metadata if isinstance(metadata, dict) else {}
        key = metadata.get("document_key")
        if isinstance(key, str) and _scope_key(key) in keys:
            return True
        file_path = str(metadata.get("file_path") or "")
        if not file_path:
            return False
        if _scope_key(file_path) in keys:
            return True
        if raw_resolved is None:
            return False
        try:
            relative = Path(file_path).resolve().relative_to(raw_resolved)
        except (OSError, ValueError):
            return False
        return _scope_key(relative.as_posix()) in keys

    return node_in_scope


@lru_cache(maxsize=4)
def _scoped_index(index: Any, document_keys: tuple[str, ...], raw_root: str = "") -> Any:
    """Reuse stored vectors in an isolated corpus; FAISS ignores node_ids filters.

    This never embeds the documents again. The small LRU dies with the loaded
    index identity, so a newly published index cannot reuse an old corpus.
    """
    from llama_index.core import VectorStoreIndex

    from .vector_store import storage_context_for_nodes

    in_scope = _scope_matcher(document_keys, Path(raw_root) if raw_root else None)
    # .docs reconstructs all nodes on every access; never call it per vector.
    documents = index.docstore.docs
    store = index.vector_store
    data = getattr(getattr(store, "data", None), "embedding_dict", None)
    faiss_index = getattr(store, "_faiss_index", None)
    if isinstance(data, dict):
        by_node = data
    elif faiss_index is not None:
        by_node = {
            node_id: faiss_index.reconstruct(int(vector_id)).tolist()
            for vector_id, node_id in index.index_struct.nodes_dict.items()
            if in_scope(documents[node_id])
        }
    else:
        raise ValueError("This vector backend cannot enforce selected-document retrieval scope.")
    nodes = []
    for node in documents.values():
        if (
            not in_scope(node)
            or node.metadata.get("page_status") not in (None, "searchable")
            or node.node_id not in by_node
        ):
            continue
        copy = node.model_copy(deep=True)
        copy.embedding = by_node[node.node_id]
        nodes.append(copy)
    if not nodes:
        return None
    return VectorStoreIndex(
        nodes=nodes,
        embed_model=index._embed_model,
        storage_context=storage_context_for_nodes(nodes),
    )


def retrieve_scoped_nodes(
    index: Any,
    query: str,
    document_keys: list[str],
    *,
    top_k: int = 8,
    raw_root: Path | None = None,
    storage_dir: Path | None = None,
) -> list[Any]:
    """Restrict the corpus before retrieval, including the BM25 component."""
    index = _scoped_index(
        index, tuple(sorted(set(document_keys))), str(raw_root) if raw_root else ""
    )
    if index is None:
        return []
    nodes = list(index.docstore.docs.values())
    ids = {node.node_id for node in nodes}
    count = min(top_k, len(nodes))
    vector = _dense_retriever(index, storage_dir, count, node_ids=ids)
    bm25_cls = _import_bm25_retriever()
    if bm25_cls is not None:
        lexical = bm25_cls.from_defaults(
            nodes=nodes, similarity_top_k=count, token_pattern=BM25_TOKEN_PATTERN
        )
        retriever = QueryFusionRetriever(
            [vector, _MatchedOnlyRetriever(lexical)],
            llm=MockLLM(),
            mode=FUSION_MODES.RECIPROCAL_RANK,
            similarity_top_k=count,
            num_queries=1,
            use_async=False,
        )
    else:
        retriever = vector
    return [hit for hit in retriever.retrieve(query) if hit.node.node_id in ids][:count]


class _UnstemmedPageRetriever:
    """Use BM25S directly when the optional stemming integration is unavailable.

    Python 3.14 cannot install the PyStemmer version pinned by LlamaIndex's
    adapter. Legacy page lookup still needs lexical retrieval without building
    new embeddings; retain the same engine and skip optional stemming only.
    """

    def __init__(self, nodes: list[Any]) -> None:
        import bm25s
        from llama_index.core.schema import MetadataMode

        self.nodes = nodes
        self.engine = bm25s.BM25()
        corpus = [node.get_content(metadata_mode=MetadataMode.EMBED) for node in nodes]
        self.engine.index(self._tokenize(corpus), show_progress=False)

    @staticmethod
    def _tokenize(text):
        import bm25s

        return bm25s.tokenize(
            text,
            stopwords="en",
            stemmer=None,
            token_pattern=BM25_TOKEN_PATTERN,
            show_progress=False,
        )

    def retrieve(self, query: str) -> list[Any]:
        from llama_index.core.schema import NodeWithScore

        if not query.strip():
            return []
        indexes, scores = self.engine.retrieve(
            self._tokenize(query), k=min(8, len(self.nodes)), show_progress=False
        )
        return [
            NodeWithScore(node=self.nodes[int(index)], score=float(score))
            for index, score in zip(indexes[0], scores[0])
        ]


@lru_cache(maxsize=4)
def _legacy_page_retriever(directory: Path) -> Any:
    from llama_index.core.storage.docstore import SimpleDocumentStore

    nodes = list(
        SimpleDocumentStore.from_persist_path(str(directory / "docstore.json")).docs.values()
    )
    cls = _import_bm25_retriever()
    if cls is None:
        return _UnstemmedPageRetriever(nodes)
    return cls.from_defaults(
        nodes=nodes, similarity_top_k=min(8, len(nodes)), token_pattern=BM25_TOKEN_PATTERN
    )


def retrieve_legacy_pages(directory: Path, query: str, *, top_k: int = 8) -> list[Any]:
    # The sidecar directory's content-addressed identity already includes the
    # selected files. Never merge in nodes from another source or workspace.
    return _legacy_page_retriever(directory).retrieve(query)[:top_k]


__all__ = [
    "BM25_PERSIST_DIRNAME",
    "bm25_available",
    "build_bm25_retriever",
    "has_complete_bm25_sidecar",
    "build_retriever",
    "effective_retrieval_profile",
    "persist_bm25_retriever",
    "retrieve_nodes",
]

"""Retriever composition for the LlamaIndex RAG pipeline."""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache, wraps
import hashlib
import json
import logging
from pathlib import Path
import shutil
from threading import Lock
from typing import Any, NamedTuple
from weakref import ReferenceType, WeakKeyDictionary, ref

from llama_index.core.llms.mock import MockLLM
from llama_index.core.retrievers import BaseRetriever, QueryFusionRetriever
from llama_index.core.retrievers.fusion_retriever import FUSION_MODES
from llama_index.core.schema import MetadataMode
from llama_index.core.vector_stores.utils import node_to_metadata_dict

from deeptutor.services.rag.source_pages import raw_document_key

from .config import (
    HYBRID_PROFILE,
    VECTOR_PROFILE,
    RetrievalConfig,
    retrieval_config_from_settings,
)
from .jina_rerank import rerank_with_jina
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


# The storage layer owns index lifetimes (LRU, idle expiry, workspace and
# embedding binding). Derived corpora must never keep their owner alive.
_index_caches: WeakKeyDictionary[Any, Callable] = WeakKeyDictionary()
_index_caches_lock = Lock()
_build_locks = tuple(Lock() for _ in range(32))


def _new_index_cache(owner: ReferenceType) -> Callable:
    @lru_cache(maxsize=4)
    def cached(build: Callable, args: tuple) -> Any:
        return build(owner(), *args)

    return cached


def _cache_index_build(build: Callable) -> Callable:
    @wraps(build)
    def get(index: Any, *args: Any) -> Any:
        # WeakKeyDictionary follows the key's equality; only identity keys can
        # safely bind a corpus to a particular loaded index and workspace.
        if type(index).__eq__ is not object.__eq__:
            return build(index, *args)
        try:
            owner = ref(index)
            hash(owner)
        except TypeError:
            return build(index, *args)
        with _index_caches_lock:
            cached = _index_caches.get(index)
            if cached is None:
                cached = _index_caches[index] = _new_index_cache(owner)
        # Serialize only colliding builds. Retrieval runs outside these locks.
        with _build_locks[hash((owner, build, args)) % len(_build_locks)]:
            return cached(build, args)

    return get


def bm25_available() -> bool:
    """Whether the BM25 retriever can be imported at retrieval time."""
    return _import_bm25_retriever() is not None


@_cache_index_build
def _lexical_index(
    index: Any, bm25_cls: Any, token_pattern: str, persist_dir: Path | None, revision: tuple
) -> Any:
    # The loaded index identity binds this corpus to its version and workspace.
    # A sidecar may also be replaced independently of the vector index.
    if persist_dir is not None:
        loaded = bm25_cls.from_persist_dir(str(persist_dir))
        if _sidecar_revision(persist_dir) != revision or not _uses_current_bm25_tokens(persist_dir):
            raise ValueError("BM25 sidecar changed during loading")
        return loaded
    return bm25_cls.from_defaults(index=index, similarity_top_k=1, token_pattern=token_pattern)


def _sidecar_revision(directory: Path) -> tuple:
    files = []
    for path in directory.iterdir():
        info = path.stat()
        files.append((path.name, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    return tuple(sorted(files))


def _bm25_query(template: Any, top_k: int) -> Any:
    # Each request owns its tokenizer, callback manager and top-k. Only corpus
    # data and the read-only BM25 scores are shared, even across concurrent calls.
    retriever = type(template)(
        existing_bm25=template.bm25,
        similarity_top_k=min(top_k, len(template.corpus)),
        token_pattern=BM25_TOKEN_PATTERN,
        skip_stemming=template.skip_stemming,
        corpus_weight_mask=template.corpus_weight_mask,
        verbose=template._verbose,
    )
    # from_defaults holds the node records on the adapter; a loaded sidecar
    # holds them on its engine as well. Keep the same records in both cases.
    retriever.corpus = template.corpus
    return retriever


def build_bm25_retriever(index: Any, storage_dir: Path, *, top_k: int) -> Any | None:
    """Build or load LlamaIndex's official BM25 retriever if available."""
    top_k = max(1, int(top_k))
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
                template = _lexical_index(
                    index, bm25_cls, BM25_TOKEN_PATTERN, persist_dir, _sidecar_revision(persist_dir)
                )
                return _bm25_query(template, top_k)
            logger.info("Using document-based BM25 for outdated persisted tokenization")
        except Exception as exc:
            logger.warning("Failed to load persisted BM25 retriever from %s: %s", persist_dir, exc)

    try:
        template = _lexical_index(index, bm25_cls, BM25_TOKEN_PATTERN, None, ())
        return _bm25_query(template, top_k)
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
        import bm25s
        import Stemmer

        nodes = index.docstore.docs.values()
        stemmer = Stemmer.Stemmer("english")
        # Match the LlamaIndex adapter's tokenization. Stream the input text and
        # serialize each corpus row during save, after the scoring buffers are released.
        engine = bm25s.BM25(
            corpus=(node_to_metadata_dict(node) | {"node_id": node.node_id} for node in nodes)
        )
        engine.index(
            bm25s.tokenize(
                (node.get_content(metadata_mode=MetadataMode.EMBED) for node in nodes),
                stopwords="en",
                stemmer=stemmer,
                token_pattern=BM25_TOKEN_PATTERN,
                show_progress=False,
            ),
            show_progress=False,
        )
        retriever = bm25_cls(
            existing_bm25=engine,
            stemmer=stemmer,
            similarity_top_k=top_k,
            token_pattern=BM25_TOKEN_PATTERN,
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
        return index.as_retriever(similarity_top_k=top_k)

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
        return index.as_retriever(similarity_top_k=top_k)

    if retrieval_config.profile == HYBRID_PROFILE:
        vector_top_k = retrieval_config.candidate_top_k(
            top_k, retrieval_config.vector_top_k_multiplier
        )
        vector_retriever = index.as_retriever(similarity_top_k=vector_top_k)
        return QueryFusionRetriever(
            [vector_retriever, _MatchedOnlyRetriever(bm25_retriever)],
            llm=MockLLM(),
            mode=FUSION_MODES.RECIPROCAL_RANK,
            similarity_top_k=top_k,
            num_queries=retrieval_config.fusion_num_queries,
            use_async=False,
        )

    return index.as_retriever(similarity_top_k=top_k)


def retrieve_nodes(
    index: Any,
    storage_dir: Path,
    query: str,
    *,
    top_k: int = 5,
) -> list[Any]:
    """Run first-stage retrieval and optional reranking."""
    config = retrieval_config_from_settings()
    candidate_top_k = config.rerank_candidate_top_k(top_k)
    retriever = build_retriever(
        index,
        storage_dir,
        top_k=candidate_top_k,
        config=config,
    )
    candidates = retriever.retrieve(query)
    if config.jina_reranker_model:
        return rerank_with_jina(
            query, candidates[:candidate_top_k], top_k=top_k, model=config.jina_reranker_model
        )
    if not config.reranker_model:
        return candidates[: max(1, int(top_k))]

    return rerank_nodes(
        query,
        candidates,
        top_k=top_k,
        model_name=config.reranker_model,
    )


def document_key_for_node(metadata: dict[str, Any], raw_resolved: Path | None) -> str | None:
    """Use the stored key first. Only older nodes need their file_path interpreted."""
    if key := metadata.get("document_key"):
        return key if isinstance(key, str) else None
    value = metadata.get("file_path")
    if not isinstance(value, str) or not value:
        return None
    path = Path(value)
    if raw_resolved is None:
        return path.as_posix()
    # The index does not record the loader's working directory. Resolving
    # relative paths against the current one can identify a different source.
    if not path.is_absolute():
        raise ValueError("Ambiguous source path. Re-index this knowledge base before deletion.")
    return raw_document_key(path, raw_resolved)


def requested_document_key(value: str, raw_resolved: Path | None) -> str | None:
    """Keep native relative names exact and constrain absolute paths to the given KB."""
    path = Path(value)
    if raw_resolved is not None and path.is_absolute():
        return raw_document_key(path, raw_resolved)
    if not path.parts or ".." in path.parts or (path.anchor and not path.is_absolute()):
        return None
    return path.as_posix()


def _scope_matcher(document_keys: tuple[str, ...], raw_root: Path | None) -> Any:
    raw_resolved = raw_root.resolve() if raw_root is not None else None
    keys = {key for value in document_keys if (key := requested_document_key(value, raw_resolved))}

    def node_in_scope(node: Any) -> bool:
        metadata = getattr(node, "metadata", None)
        try:
            return (
                isinstance(metadata, dict) and document_key_for_node(metadata, raw_resolved) in keys
            )
        except (OSError, ValueError):
            return False

    return node_in_scope


class _ScopedCorpus(NamedTuple):
    index: Any
    node_ids: frozenset[str]
    lexical: Any


def _scoped_corpus(index: Any, document_keys: tuple[str, ...], raw_root: str) -> _ScopedCorpus:
    return _build_scoped_corpus(
        index, document_keys, raw_root, _import_bm25_retriever(), BM25_TOKEN_PATTERN
    )


@_cache_index_build
def _build_scoped_corpus(
    index: Any, document_keys: tuple[str, ...], raw_root: str, bm25_cls: Any, token_pattern: str
) -> _ScopedCorpus:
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
        return _ScopedCorpus(None, frozenset(), None)
    scoped_index = VectorStoreIndex(
        nodes=nodes,
        embed_model=index._embed_model,
        storage_context=storage_context_for_nodes(nodes),
    )
    # VectorStoreIndex may skip nodes without embeddable content. Use the final
    # index mapping for the top-k bound and the scope membership check.
    stored_ids = scoped_index.index_struct.nodes_dict.values()
    node_ids = frozenset(stored_ids)
    lexical = None
    if bm25_cls is not None and node_ids:
        # These same nodes are still available from the original docstore.
        # Deserializing them again from the freshly built scope is unnecessary.
        lexical = bm25_cls.from_defaults(
            nodes=[documents[node_id] for node_id in stored_ids],
            similarity_top_k=1,
            token_pattern=token_pattern,
        )
    return _ScopedCorpus(scoped_index, node_ids, lexical)


def clear_retriever_cache() -> None:
    # In-flight builds finish in their detached cache for existing readers.
    with _index_caches_lock:
        _index_caches.clear()
    _legacy_page_retriever.cache_clear()


def retrieve_scoped_nodes(
    index: Any,
    query: str,
    document_keys: list[str],
    *,
    top_k: int = 8,
    raw_root: Path | None = None,
) -> list[Any]:
    """Restrict the corpus before retrieval, including the BM25 component."""
    scope = _scoped_corpus(
        index, tuple(sorted(set(document_keys))), str(raw_root) if raw_root else ""
    )
    if not scope.node_ids:
        return []
    count = min(top_k, len(scope.node_ids))
    vector = scope.index.as_retriever(similarity_top_k=count)
    if scope.lexical is not None:
        lexical = _bm25_query(scope.lexical, count)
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
    return [hit for hit in retriever.retrieve(query) if hit.node.node_id in scope.node_ids][:count]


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
    "persist_bm25_retriever",
    "retrieve_nodes",
]

"""Storage operations for the LlamaIndex RAG pipeline."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Any, Callable
from uuid import uuid4

from llama_index.core import VectorStoreIndex

from deeptutor.services.embedding.validation import validate_embedding_batch
from deeptutor.services.file_io import atomic_write_json
from deeptutor.services.rag.index_versioning import (
    EmbeddingSignature,
    resolve_storage_dir_for_read,
    resolve_storage_dir_for_rebuild,
)

from . import ingestion, retrievers, vector_store
from .config import (
    VECTOR_PROFILE,
    retrieval_config_from_settings,
    should_show_progress,
    vector_index_config_from_settings,
)

_EMBEDDING_CHECKPOINT_SOURCE_LIMIT = 16
_EMBEDDING_CHECKPOINT_INTERVAL_SECONDS = 30.0
_EMBEDDING_WINDOW_CHAR_LIMIT = 64_000
_EMBEDDING_WINDOW_DOC_LIMIT = 64

# Candidate top-k for the persisted BM25 sidecar. The sidecar is a retrieval
# accelerator only: it is rebuilt from the docstore when missing, so checkpoints
# can skip it and it is written once when the candidate is complete.
_BM25_SIDECAR_TOP_K = 20

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AddStoragePlan:
    existing_storage: Path | None
    storage_dir: Path


@dataclass(frozen=True)
class EmbeddingSourceRecord:
    key: str
    path: Path
    source_hash: str


@dataclass(frozen=True)
class ResumeCandidate:
    storage_dir: Path
    completed_keys: frozenset[str]
    index: Any


@dataclass(frozen=True)
class FaissPruneResult:
    status: str  # "pruned" | "not_found" | "unsupported"
    removed_nodes: int = 0
    remaining_nodes: int = 0
    dimension: int | None = None


_EMPTY_VERSION_MARKERS = frozenset({"meta.json", ".building.json"})
_EMBEDDING_CHECKPOINT_FILENAME = ".embedding-checkpoint.json"


def cleanup_failed_version_dir(storage_dir: Path) -> bool:
    """Remove an unpublished flat version dir created by a failed indexing attempt.

    Publication-guarded candidates start with ``.building.json`` before any
    index files are written. Removing an unpublished directory that has no
    resumable embedding checkpoint keeps a failed first upload from leaving
    behind an unusable ``version-1`` that blocks subsequent uploads.
    """
    if not storage_dir.is_dir() or not storage_dir.name.startswith("version-"):
        return False
    if (storage_dir / "meta.json").exists():
        return False
    if (storage_dir / _EMBEDDING_CHECKPOINT_FILENAME).exists():
        return False
    has_building_guard = (storage_dir / ".building.json").exists()
    storage_empty = not any(
        child for child in storage_dir.iterdir() if child.name not in _EMPTY_VERSION_MARKERS
    )
    if has_building_guard or storage_empty:
        shutil.rmtree(storage_dir, ignore_errors=True)
        return True
    return False


def _read_embedding_checkpoint(storage_dir: Path) -> dict[str, Any] | None:
    path = storage_dir / ".embedding-checkpoint.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(payload, dict)
        or payload.get("schema") != 1
        or payload.get("provider") != "llamaindex"
        or payload.get("action") != "rebuild"
        or not isinstance(payload.get("sources"), dict)
    ):
        return None
    return payload


def _active_params_fingerprint() -> str | None:
    from .indexing_params import active_params

    params = active_params()
    return params.fingerprint() if params is not None else None


def _checkpoint_params_match(payload: dict[str, Any]) -> bool:
    """Refuse to resume a candidate chunked with different indexing params.

    Checkpoints written before per-KB parameters existed carry no fingerprint
    and keep their historical (resumable) behavior.
    """
    stored = payload.get("indexing_params")
    if stored is None:
        return True
    current = _active_params_fingerprint()
    return current is None or stored == current


def _is_unpublished_building_dir(storage_dir: Path) -> bool:
    if storage_dir.name.startswith(".") or not storage_dir.name.startswith("version-"):
        return False
    if (storage_dir / "meta.json").exists():
        return False
    try:
        building = json.loads((storage_dir / ".building.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(building, dict) and building.get("state") == "building"


def resolve_resumable_rebuild_dir(
    kb_dir: Path,
    signature: EmbeddingSignature | None,
    *,
    previous_run: dict[str, Any] | None,
    source_records: dict[str, EmbeddingSourceRecord],
) -> Path | None:
    """Return an interrupted candidate only when every source still matches."""
    if not previous_run or previous_run.get("provider") != "llamaindex":
        return None
    if previous_run.get("action") != "rebuild" or previous_run.get("state") not in {
        "interrupted",
        "failed",
        "cancelled",
    }:
        return None
    if previous_run.get("usable_version"):
        return None

    candidate_value = previous_run.get("candidate_storage")
    if not isinstance(candidate_value, str) or not candidate_value:
        return None
    candidate = Path(candidate_value)
    try:
        candidate.resolve().relative_to(kb_dir.resolve())
    except (OSError, ValueError):
        return None
    if (
        candidate.parent.resolve() != kb_dir.resolve()
        or not candidate.name.startswith("version-")
        or (candidate / "meta.json").exists()
    ):
        return None
    # A crash can occur after moving the candidate aside but before publishing
    # its replacement. Restore that checkpoint before testing its build marker.
    _recover_candidate_swap(candidate)
    if not _is_unpublished_building_dir(candidate):
        return None

    payload = _read_embedding_checkpoint(candidate)
    if payload is None:
        return None
    expected_signature = signature.hash() if signature is not None else None
    if payload.get("signature") != expected_signature:
        return None
    if not _checkpoint_params_match(payload):
        return None
    sources = payload["sources"]
    if set(sources) != set(source_records):
        return None
    for key, record in source_records.items():
        row = sources.get(key)
        if not isinstance(row, dict) or row.get("source_hash") != record.source_hash:
            return None
    return candidate


def resolve_add_storage_plan(kb_dir: Path, signature: EmbeddingSignature | None) -> AddStoragePlan:
    """Choose existing/new storage dirs for incremental adds."""
    existing = resolve_storage_dir_for_read(kb_dir, signature)
    return AddStoragePlan(
        existing_storage=existing,
        storage_dir=resolve_storage_dir_for_rebuild(kb_dir, signature, publication_guard=True),
    )


def _group_documents_by_source(
    documents: list[Any], source_records: dict[str, EmbeddingSourceRecord]
) -> dict[str, list[Any]] | None:
    path_to_key = {str(record.path.resolve()): key for key, record in source_records.items()}
    grouped: dict[str, list[Any]] = {}
    for document in documents:
        metadata = getattr(document, "metadata", None)
        source_value = metadata.get("file_path") if isinstance(metadata, dict) else None
        if not isinstance(source_value, str):
            return None
        try:
            source_path = str(Path(source_value).resolve())
        except OSError:
            return None
        key = path_to_key.get(source_path)
        if key is None:
            return None
        grouped.setdefault(key, []).append(document)
    return grouped


def _resume_candidate(
    storage_dir: Path, source_records: dict[str, EmbeddingSourceRecord]
) -> ResumeCandidate | None:
    if not _is_unpublished_building_dir(storage_dir):
        return None
    payload = _read_embedding_checkpoint(storage_dir)
    if payload is None:
        return None
    if not _checkpoint_params_match(payload):
        return None
    if set(payload["sources"]) != set(source_records):
        return None
    completed_keys: set[str] = set()
    for key, row in payload["sources"].items():
        if not isinstance(row, dict) or row.get("source_hash") != source_records[key].source_hash:
            return None
        if row.get("completed") is True:
            completed_keys.add(key)
    if not completed_keys:
        return None

    try:
        index = vector_store.load_index(storage_dir)
        _validate_persisted_embeddings(index, storage_dir)
    except Exception:
        return None
    indexed_paths = {
        str(Path(getattr(node, "metadata", {}).get("file_path", "")).resolve())
        for node in getattr(index, "docstore", {}).docs.values()
        if isinstance(getattr(node, "metadata", None), dict) and node.metadata.get("file_path")
    }
    for key in completed_keys:
        if str(source_records[key].path.resolve()) not in indexed_paths:
            return None
    return ResumeCandidate(
        storage_dir=storage_dir, completed_keys=frozenset(completed_keys), index=index
    )


def _fsync_directory(path: Path) -> None:
    try:
        directory_fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError:
        # Directory replacement still publishes a complete tree; fsync is a
        # durability hint on filesystems that reject it for arbitrary files.
        pass


def _sync_checkpoint_tree(root: Path) -> None:
    try:
        for path in root.rglob("*"):
            if path.is_file():
                with path.open("rb") as handle:
                    os.fsync(handle.fileno())
        _fsync_directory(root)
    except OSError:
        # Directory replacement still publishes a complete tree; fsync is a
        # durability hint on filesystems that reject it for arbitrary files.
        pass


def _recover_candidate_swap(candidate: Path) -> None:
    backup_prefix = f".{candidate.name}.previous-"
    backups = sorted(
        (path for path in candidate.parent.glob(backup_prefix + "*") if path.is_dir()),
        key=lambda path: path.stat().st_mtime_ns,
    )
    if candidate.exists():
        for backup in backups:
            shutil.rmtree(backup, ignore_errors=True)
        return
    if backups:
        backups[-1].replace(candidate)


def _swap_candidate_snapshot(candidate: Path, snapshot: Path) -> None:
    _recover_candidate_swap(candidate)
    backup = candidate.parent / f".{candidate.name}.previous-{uuid4().hex}"
    if candidate.exists():
        candidate.replace(backup)
        _fsync_directory(candidate.parent)
    try:
        snapshot.replace(candidate)
        _fsync_directory(candidate.parent)
    except BaseException:
        if not candidate.exists() and backup.exists():
            backup.replace(candidate)
        raise
    else:
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        for stale in candidate.parent.glob(f".{candidate.name}.checkpoint-*"):
            shutil.rmtree(stale, ignore_errors=True)


def _write_embedding_snapshot(
    index: Any,
    candidate: Path,
    *,
    source_records: dict[str, EmbeddingSourceRecord],
    completed_keys: set[str],
    checkpoint_documents: list[Any],
    signature: EmbeddingSignature | None,
) -> None:
    snapshot = Path(tempfile.mkdtemp(prefix=f".{candidate.name}.checkpoint-", dir=candidate.parent))
    try:
        index.storage_context.persist(persist_dir=str(snapshot))
        # Building the BM25 sidecar scans the full corpus. Defer it until the
        # final checkpoint so intermediate snapshots only save resumable state.
        atomic_write_json(snapshot / ".building.json", {"state": "building"})
        existing_catalog = candidate / "source_pages.json"
        if existing_catalog.is_file():
            shutil.copy2(existing_catalog, snapshot / existing_catalog.name)
        from deeptutor.services.rag.source_pages import persist_page_catalog

        persist_page_catalog(checkpoint_documents, snapshot)
        atomic_write_json(
            snapshot / ".embedding-checkpoint.json",
            {
                "schema": 1,
                "provider": "llamaindex",
                "action": "rebuild",
                "signature": signature.hash() if signature is not None else None,
                "indexing_params": _active_params_fingerprint(),
                "sources": {
                    key: {
                        "path": str(record.path),
                        "source_hash": record.source_hash,
                        "completed": key in completed_keys,
                    }
                    for key, record in source_records.items()
                },
            },
        )
        _sync_checkpoint_tree(snapshot)
        _swap_candidate_snapshot(candidate, snapshot)
    finally:
        if snapshot.exists():
            shutil.rmtree(snapshot, ignore_errors=True)


def _discard_sidecar_debris(storage_dir: Path, target: Path) -> None:
    """Try to drop staging and backup directories from an interrupted publish."""
    try:
        for pattern in (".bm25-sidecar-*", f".{target.name}.previous-*"):
            for stale in storage_dir.glob(pattern):
                shutil.rmtree(stale, ignore_errors=True)
    except OSError as exc:
        logger.debug("Could not clean up BM25 sidecar debris in %s: %s", storage_dir, exc)


def _persist_bm25_sidecar(index: Any, storage_dir: Path, *, record_snapshot: bool = False) -> bool:
    """Write the BM25 sidecar once, after the candidate index is complete.

    Each checkpoint would rebuild the BM25 sidecar from all indexed sources,
    even when checkpoints are batched. The sidecar can be rebuilt from the
    docstore, so defer writing it until all sources are indexed.

    The sidecar is staged in a hidden directory inside the candidate, fsynced and
    swapped in by rename, so a crash mid-write can never publish a partial or
    stale sidecar (a loadable stale sidecar would silently drop the sources added
    since it was built). Failures are non-fatal: they remove any older sidecar so
    the query path rebuilds from the docstore instead of serving a stale corpus.
    """
    target = storage_dir / retrievers.BM25_PERSIST_DIRNAME
    if retrieval_config_from_settings().profile == VECTOR_PROFILE:
        _discard_sidecar_debris(storage_dir, target)
        shutil.rmtree(target, ignore_errors=True)
        return False
    try:
        _discard_sidecar_debris(storage_dir, target)
        staging = Path(tempfile.mkdtemp(prefix=".bm25-sidecar-", dir=storage_dir))
    except OSError as exc:
        # A path-length/permission failure while preparing the staging directory
        # must not fail an otherwise complete rebuild (Windows MAX_PATH).
        logger.warning("Skipped BM25 sidecar for %s: %s", storage_dir, exc)
        shutil.rmtree(target, ignore_errors=True)
        return False
    try:
        staged = staging / retrievers.BM25_PERSIST_DIRNAME
        try:
            persisted = retrievers.persist_bm25_retriever(index, staging, top_k=_BM25_SIDECAR_TOP_K)
            if persisted and staged.is_dir() and record_snapshot:
                retrievers.record_bm25_snapshot(storage_dir, staged)
        except Exception as exc:  # noqa: BLE001 - the sidecar is optional
            # e.g. a path-length or permission error escaping the helper; a
            # missing accelerator must not fail an otherwise complete rebuild.
            logger.warning("Failed to build BM25 sidecar for %s: %s", storage_dir, exc)
            persisted = False
        if not persisted:
            # Never leave a sidecar built from an earlier (partial) corpus.
            shutil.rmtree(target, ignore_errors=True)
            if retrievers.bm25_available():
                logger.warning("BM25 sidecar was not persisted for %s", storage_dir)
            else:
                logger.debug(
                    "BM25 retriever package unavailable; skipped sidecar for %s", storage_dir
                )
            return False
        if not staged.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            return False
        # The old path fsynced the sidecar as part of the checkpoint tree; keep
        # that durability now that it is written outside the snapshot swap.
        _sync_checkpoint_tree(staged)
        backup: Path | None = None
        if target.exists():
            backup = storage_dir / f".{target.name}.previous-{uuid4().hex}"
            try:
                target.replace(backup)
            except OSError as exc:
                # Never let an unmovable stale sidecar survive the publish.
                logger.warning(
                    "Failed to move the old BM25 sidecar aside in %s: %s", storage_dir, exc
                )
                shutil.rmtree(target, ignore_errors=True)
                backup = None
        try:
            staged.replace(target)
        except OSError as exc:
            logger.warning("Failed to publish BM25 sidecar to %s: %s", target, exc)
            # Never keep (or restore) a sidecar that does not match the candidate
            # corpus: stale BM25 data silently drops sources added afterwards.
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            if backup is not None:
                shutil.rmtree(backup, ignore_errors=True)
            return False
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
        return True
    finally:
        shutil.rmtree(staging, ignore_errors=True)


@dataclass(frozen=True)
class _SourceWorkItem:
    key: str
    documents: list[Any]
    text_docs: int
    text_chars: int


def _source_text_budget(document_group: list[Any]) -> tuple[int, int]:
    """Return heuristic ``(text_doc_count, text_chars)`` for non-preembedded docs."""
    text_docs = 0
    text_chars = 0
    for document in document_group:
        if ingestion._has_precomputed_embedding(document):
            continue
        text_docs += 1
        text = getattr(document, "text", None)
        if isinstance(text, str):
            text_chars += len(text)
            continue
        get_content = getattr(document, "get_content", None)
        if callable(get_content):
            try:
                text_chars += len(str(get_content()))
                continue
            except Exception:
                pass
        # Conservatively isolate sources whose text length cannot be inspected.
        return 0, _EMBEDDING_WINDOW_CHAR_LIMIT + 1
    return text_docs, text_chars


def _take_embedding_window(
    items: list[_SourceWorkItem],
    cursor: int,
    *,
    has_completed_checkpoint: bool,
    max_sources: int,
) -> tuple[list[_SourceWorkItem], int]:
    """Select the next bounded cross-file embedding window starting at ``cursor``."""
    first = items[cursor]
    if not has_completed_checkpoint or max_sources <= 1:
        return [first], cursor + 1

    window = [first]
    window_docs = first.text_docs
    window_chars = first.text_chars
    end = cursor + 1
    while end < len(items) and len(window) < max_sources:
        candidate = items[end]
        if (
            window_docs + candidate.text_docs > _EMBEDDING_WINDOW_DOC_LIMIT
            or window_chars + candidate.text_chars > _EMBEDDING_WINDOW_CHAR_LIMIT
        ):
            break
        window.append(candidate)
        window_docs += candidate.text_docs
        window_chars += candidate.text_chars
        end += 1
    return window, end


def _indexed_window_keys(
    nodes: list[Any],
    window_keys: list[str],
    source_records: dict[str, EmbeddingSourceRecord],
) -> list[str]:
    """Return window keys that emitted at least one docstore node with ``file_path``."""
    raw_paths: set[str] = set()
    for node in nodes:
        metadata = getattr(node, "metadata", None)
        file_path = metadata.get("file_path") if isinstance(metadata, dict) else None
        if isinstance(file_path, str) and file_path:
            raw_paths.add(file_path)
    indexed_paths: set[str] = set()
    for file_path in raw_paths:
        try:
            indexed_paths.add(str(Path(file_path).resolve()))
        except OSError:
            continue
    return [key for key in window_keys if str(source_records[key].path.resolve()) in indexed_paths]


def create_resumable_index(
    documents: list[Any],
    storage_dir: Path,
    *,
    source_records: dict[str, EmbeddingSourceRecord],
    signature: EmbeddingSignature | None,
    show_progress: bool | None = None,
    checkpoint_callback: Callable[[Path, bool], None] | None = None,
) -> int:
    """Embed bounded source windows together and persist restart checkpoints."""
    if show_progress is None:
        show_progress = should_show_progress()
    if (storage_dir / "meta.json").exists():
        raise ValueError(f"Refusing to modify published index: {storage_dir}")
    grouped = _group_documents_by_source(documents, source_records)
    if grouped is None:
        return create_index(documents, storage_dir, show_progress=show_progress)

    _recover_candidate_swap(storage_dir)
    resume = _resume_candidate(storage_dir, source_records)
    index: Any = resume.index if resume else None
    completed_keys = set(resume.completed_keys if resume else set())
    if resume is not None and checkpoint_callback is not None:
        for key in sorted(completed_keys):
            checkpoint_callback(source_records[key].path, True)

    remaining_items = [
        _SourceWorkItem(
            key=key,
            documents=group,
            text_docs=budget[0],
            text_chars=budget[1],
        )
        for key, group in grouped.items()
        if key not in completed_keys
        for budget in (_source_text_budget(group),)
    ]
    checkpoint_keys: list[str] = []
    checkpoint_documents: list[Any] = []
    checkpointed_at = time.monotonic()
    cursor = 0
    while cursor < len(remaining_items):
        max_sources = max(1, _EMBEDDING_CHECKPOINT_SOURCE_LIMIT - len(checkpoint_keys))
        window, cursor = _take_embedding_window(
            remaining_items,
            cursor,
            has_completed_checkpoint=bool(completed_keys),
            max_sources=max_sources,
        )
        window_keys = [item.key for item in window]
        window_documents = [doc for item in window for doc in item.documents]

        nodes = ingestion.documents_to_nodes(window_documents, show_progress=show_progress)
        indexed_keys = _indexed_window_keys(nodes, window_keys, source_records)
        if nodes:
            if index is None:
                storage_context = vector_store.storage_context_for_nodes(
                    nodes, vector_index_config_from_settings()
                )
                index = VectorStoreIndex(
                    nodes=nodes,
                    storage_context=storage_context,
                    show_progress=show_progress,
                    embed_model=ingestion.current_embedding(),
                )
            else:
                index.insert_nodes(nodes)
        if indexed_keys:
            indexed_key_set = set(indexed_keys)
            completed_keys.update(indexed_keys)
            checkpoint_keys.extend(indexed_keys)
            checkpoint_documents.extend(
                doc for item in window if item.key in indexed_key_set for doc in item.documents
            )

        # A new rebuild gets an early restart point; a resumed one already has it.
        checkpoint_due = (
            len(completed_keys) == 1
            or cursor == len(remaining_items)
            or len(checkpoint_keys) >= _EMBEDDING_CHECKPOINT_SOURCE_LIMIT
            or time.monotonic() - checkpointed_at >= _EMBEDDING_CHECKPOINT_INTERVAL_SECONDS
        )
        if not checkpoint_due or not checkpoint_keys or index is None:
            continue

        _write_embedding_snapshot(
            index,
            storage_dir,
            source_records=source_records,
            completed_keys=completed_keys,
            checkpoint_documents=checkpoint_documents,
            signature=signature,
        )
        if checkpoint_callback is not None:
            for checkpoint_key in checkpoint_keys:
                checkpoint_callback(source_records[checkpoint_key].path, False)
        checkpoint_keys.clear()
        checkpoint_documents.clear()
        checkpointed_at = time.monotonic()
    if index is not None:
        # A Vector rebuild must remove a previously complete Hybrid sidecar.
        if (
            not remaining_items
            and retrieval_config_from_settings().profile != VECTOR_PROFILE
            and retrievers.has_complete_bm25_sidecar(index, storage_dir)
        ):
            _discard_sidecar_debris(storage_dir, storage_dir / retrievers.BM25_PERSIST_DIRNAME)
        else:
            _persist_bm25_sidecar(index, storage_dir, record_snapshot=True)
    return len(documents)


def create_index(
    documents: list[Any], storage_dir: Path, *, show_progress: bool | None = None
) -> int:
    index, count = ingestion.create_index_from_documents(
        documents, storage_dir, show_progress=show_progress
    )
    _persist_bm25_sidecar(index, storage_dir)
    from deeptutor.services.rag.source_pages import persist_page_catalog

    persist_page_catalog(documents, storage_dir)
    return count


def insert_documents(existing_storage: Path, storage_dir: Path, documents: list[Any]) -> int:
    index = vector_store.load_index(existing_storage)
    _validate_persisted_embeddings(index, existing_storage)
    if hasattr(index, "insert_nodes"):
        count = ingestion.insert_documents_into_index(index, documents)
    else:
        # Some tests use a tiny fake index that only implements insert().
        for document in documents:
            index.insert(document)
        count = len(documents)
    index.storage_context.persist(persist_dir=str(storage_dir))
    _persist_bm25_sidecar(index, storage_dir)
    from deeptutor.services.rag.source_pages import persist_page_catalog

    if existing_storage != storage_dir and (existing_storage / "source_pages.json").is_file():
        shutil.copy2(existing_storage / "source_pages.json", storage_dir / "source_pages.json")
    persist_page_catalog(documents, storage_dir)
    return count


def _persisted_vector_fault(exc: ValueError) -> str:
    """Return the concrete fault from a shared-validator error message."""
    _, _, tail = str(exc).partition("): ")
    fault = tail.split(". ", 1)[0].rstrip(".")
    return fault or "unusable embedding data"


def _validate_embedding_dict(embedding_dict: Any, *, label: str) -> None:
    if not isinstance(embedding_dict, dict) or not embedding_dict:
        return

    try:
        validate_embedding_batch(
            list(embedding_dict.values()),
            expected_count=len(embedding_dict),
            binding="llamaindex",
            model=f"persisted-index:{label}",
        )
    except ValueError as exc:
        # The shared validator blames the embedding provider; persisted
        # vectors are local data, so restate the fault neutrally.
        raise ValueError(
            f"stored vector in {label} failed validation: {_persisted_vector_fault(exc)}"
        ) from exc


def _iter_index_embedding_dicts(index: Any):
    """Yield embedding dictionaries exposed by loaded LlamaIndex vector stores."""
    seen: set[int] = set()

    def _yield_store(label: str, vector_store: Any):
        if vector_store is None:
            return
        store_id = id(vector_store)
        if store_id in seen:
            return
        seen.add(store_id)
        data = getattr(vector_store, "data", None)
        embedding_dict = getattr(data, "embedding_dict", None)
        if isinstance(embedding_dict, dict):
            yield label, embedding_dict

    yield from _yield_store("default", getattr(index, "vector_store", None))

    storage_context = getattr(index, "storage_context", None)
    vector_stores = getattr(storage_context, "vector_stores", None)
    if isinstance(vector_stores, dict):
        for namespace, vector_store in vector_stores.items():
            yield from _yield_store(str(namespace), vector_store)


def _embedding_dict_from_payload(payload: Any) -> Any:
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get("embedding_dict"), dict):
        return payload["embedding_dict"]
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("embedding_dict"), dict):
        return data["embedding_dict"]
    return None


def _iter_file_embedding_dicts(storage_dir: Path):
    """Yield embedding dictionaries from persisted SimpleVectorStore JSON files.

    Binary FAISS indexes share the ``*vector_store.json`` filename but are not
    JSON, so they are skipped (their vectors are validated at index build time).
    """
    for path in sorted(storage_dir.glob("*vector_store.json")):
        try:
            with open(path, "rb") as probe:
                if probe.read(1)[:1] != b"{":
                    continue  # binary FAISS index, not a JSON vector store
            with open(path, encoding="utf-8") as handle:
                payload = json.load(handle)
        except Exception:
            continue
        embedding_dict = _embedding_dict_from_payload(payload)
        if isinstance(embedding_dict, dict):
            yield path.name, embedding_dict


def _validate_persisted_embeddings(index: Any, storage_dir: Path | None = None) -> None:
    """Fail early when a persisted vector store contains unusable vectors."""
    try:
        for label, embedding_dict in _iter_index_embedding_dicts(index):
            _validate_embedding_dict(embedding_dict, label=label)
        if storage_dir is not None:
            for label, embedding_dict in _iter_file_embedding_dicts(storage_dir):
                _validate_embedding_dict(embedding_dict, label=label)
    except ValueError as exc:
        raise ValueError(
            "RAG index contains invalid embedding vectors. Rebuild it with "
            "the knowledge base's 'Re-index' action (Index versions → "
            "Re-index) using the current embedding provider/model; "
            "re-uploading documents reuses the damaged store and cannot "
            f"repair it. Details: {exc}"
        ) from exc


def validate_storage_embeddings(storage_dir: Path) -> None:
    """Validate persisted vector-store files without running a retrieval."""
    _validate_persisted_embeddings(None, storage_dir)


# Loaded indexes are cached per storage dir so repeated queries never re-read or
# re-validate the (potentially large) persisted store. Entries are keyed by a
# freshness token derived from the store files' mtimes, so a re-index or
# incremental insert naturally invalidates the stale entry.
@dataclass
class _CachedIndex:
    index: Any
    last_used: float


_INDEX_CACHE: "OrderedDict[tuple[str, tuple[int, ...]], _CachedIndex]" = OrderedDict()
_INDEX_CACHE_LOCK = threading.Lock()
_INDEX_CACHE_MAXSIZE = 2
_INDEX_CACHE_IDLE_SECONDS = 10 * 60


def _prune_index_cache_locked(now: float) -> None:
    stale = [
        key
        for key, entry in _INDEX_CACHE.items()
        if now - entry.last_used >= _INDEX_CACHE_IDLE_SECONDS
    ]
    for key in stale:
        _INDEX_CACHE.pop(key, None)


def _freshness_token(storage_dir: Path) -> tuple[int, ...]:
    token: list[int] = []
    for name in ("docstore.json", vector_store.DEFAULT_VECTOR_STORE_FILENAME):
        try:
            token.append((storage_dir / name).stat().st_mtime_ns)
        except OSError:
            token.append(0)
    return tuple(token)


def _load_validated_index(storage_dir: Path) -> Any:
    """Load an index once and validate its embeddings (cache-miss path)."""
    index = vector_store.load_index(storage_dir)
    _validate_persisted_embeddings(index, storage_dir)
    return index


def _cached_index(storage_dir: Path) -> Any:
    key = (str(storage_dir.resolve()), _freshness_token(storage_dir))
    from deeptutor.services.embedding.config import scoped_embedding_config

    config = scoped_embedding_config()
    if config is not None:
        # Include credentials too: rotating a key must not reuse a client with
        # the old key. Only a digest is retained in the in-memory cache key.
        identity = hashlib.sha256(json.dumps(asdict(config), sort_keys=True).encode()).hexdigest()
        key = (*key, identity)
    now = time.monotonic()
    with _INDEX_CACHE_LOCK:
        _prune_index_cache_locked(now)
        entry = _INDEX_CACHE.get(key)
        if entry is not None:
            entry.last_used = now
            _INDEX_CACHE.move_to_end(key)
            return entry.index

    # Load outside the lock so a slow first load of one KB does not block other
    # KBs' queries. A concurrent duplicate load is harmless (idempotent).
    index = _load_validated_index(storage_dir)
    with _INDEX_CACHE_LOCK:
        # Drop any superseded entry for the same storage dir (older token).
        for stale in [existing for existing in _INDEX_CACHE if existing[0] == key[0]]:
            _INDEX_CACHE.pop(stale, None)
        _INDEX_CACHE[key] = _CachedIndex(index=index, last_used=time.monotonic())
        _INDEX_CACHE.move_to_end(key)
        while len(_INDEX_CACHE) > _INDEX_CACHE_MAXSIZE:
            _INDEX_CACHE.popitem(last=False)
    return index


def clear_index_cache() -> None:
    """Drop all cached indexes (used by tests and after destructive edits)."""
    with _INDEX_CACHE_LOCK:
        _INDEX_CACHE.clear()
    retrievers.clear_retriever_cache()


def prune_index_cache() -> int:
    """Drop indexes idle past the single-user warm window."""
    with _INDEX_CACHE_LOCK:
        before = len(_INDEX_CACHE)
        _prune_index_cache_locked(time.monotonic())
        return before - len(_INDEX_CACHE)


def retrieve_nodes(
    storage_dir: Path,
    query: str,
    *,
    top_k: int = 5,
    document_keys: list[str] | None = None,
    raw_root: Path | None = None,
) -> list[Any]:
    index = _cached_index(Path(storage_dir))
    if document_keys is None:
        return retrievers.retrieve_nodes(index, Path(storage_dir), query, top_k=top_k)
    return retrievers.retrieve_scoped_nodes(
        index, query, document_keys, top_k=top_k, raw_root=raw_root
    )


def delete_kb_dir(kb_dir: Path) -> bool:
    if kb_dir.exists():
        shutil.rmtree(kb_dir)
        return True
    return False


def _prune_key(value: str, raw_resolved: Path) -> str:
    """Return the native raw-relative path without folding distinct POSIX names."""
    if not value:
        return ""
    path = Path(value)
    if path.is_absolute():
        try:
            path = path.relative_to(raw_resolved)
        except ValueError:
            return ""
    if path.anchor or ".." in path.parts or not path.parts:
        return ""
    return path.as_posix()


def _document_matcher(
    file_name: str, raw_resolved: Path, ref_doc_info_map: dict[str, Any]
) -> tuple[str, Callable[[Any, str | None], bool]]:
    """Match a single file exactly. Retrieval's scope aliases are unsafe for deletion."""
    target_rel = _prune_key(file_name, raw_resolved)

    def matches(node: Any, ref_doc_id: str | None) -> bool:
        meta = node.metadata if isinstance(getattr(node, "metadata", None), dict) else {}
        ref_info = ref_doc_info_map.get(ref_doc_id) if ref_doc_id is not None else None
        ref_meta = (
            ref_info.metadata if isinstance(getattr(ref_info, "metadata", None), dict) else {}
        )
        effective = {**ref_meta, **meta}
        document_key = effective.get("document_key")
        key = document_key or effective.get("file_path")
        if key:
            if not isinstance(key, str):
                return False
            # Loaders can store cwd-relative file paths. Document keys are already raw-relative.
            if not document_key:
                location = Path(key).absolute()
                if ".." in location.parts:
                    location = location.resolve()
                if location.is_relative_to(raw_resolved):
                    return location.relative_to(raw_resolved).as_posix() == target_rel
            return _prune_key(key, raw_resolved) == target_rel
        return "/" not in target_rel and str(effective.get("file_name") or "") == target_rel

    return target_rel, matches


def _ordered_flat_positions(
    nodes_dict: Any, ntotal: int, docs: dict[str, Any]
) -> list[tuple[int, str]] | None:
    """Validate and return ``[(faiss_pos, node_id), ...]`` covering ``0..ntotal-1``."""
    if not isinstance(nodes_dict, dict) or len(nodes_dict) != ntotal:
        return None
    ordered: list[tuple[int, str]] = []
    for raw_pos, node_id in nodes_dict.items():
        try:
            pos = int(raw_pos)
        except (TypeError, ValueError):
            return None
        if (
            str(pos) != str(raw_pos)
            or pos < 0
            or pos >= ntotal
            or not isinstance(node_id, str)
            or node_id not in docs
        ):
            return None
        ordered.append((pos, node_id))
    ordered.sort(key=lambda item: item[0])
    return ordered if [pos for pos, _ in ordered] == list(range(ntotal)) else None


def _copy_pruned_source_pages(existing_storage: Path, candidate_dir: Path, target_rel: str) -> None:
    source_catalog = existing_storage / "source_pages.json"
    if not source_catalog.is_file():
        return
    try:
        payload = json.loads(source_catalog.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(payload, dict) or not isinstance(payload.get("pages"), list):
        return
    surviving = [
        page
        for page in payload["pages"]
        if not (
            isinstance(page, dict)
            and isinstance(page.get("document_key"), str)
            and page["document_key"] == target_rel
        )
    ]
    if surviving:
        atomic_write_json(candidate_dir / "source_pages.json", {**payload, "pages": surviving})


def _validate_pruned_candidate(
    candidate_dir: Path,
    *,
    expected_nodes_dict: dict[str, str],
    dimension: int,
    bm25_persisted: bool,
) -> None:
    """Reload ``candidate_dir`` once and verify geometry, mappings, and retrieval."""
    from llama_index.core.embeddings import MockEmbedding
    from llama_index.core.schema import QueryBundle

    reloaded = vector_store.load_index(
        candidate_dir, embed_model=MockEmbedding(embed_dim=dimension)
    )
    _validate_persisted_embeddings(reloaded, candidate_dir)
    client = getattr(reloaded.vector_store, "client", None)
    expected_count = len(expected_nodes_dict)
    if (
        client is None
        or int(getattr(client, "d", 0)) != dimension
        or int(getattr(client, "ntotal", -1)) != expected_count
        or len(reloaded.docstore.docs) != expected_count
        or dict(reloaded.index_struct.nodes_dict) != expected_nodes_dict
    ):
        raise ValueError("Pruned FAISS candidate failed structural verification.")

    probe = (
        client.reconstruct(0).tolist() if expected_count else [1.0] + [0.0] * max(0, dimension - 1)
    )
    hits = reloaded.as_retriever(similarity_top_k=1).retrieve(
        QueryBundle(query_str="", embedding=probe)
    )
    if bool(hits) != bool(expected_count):
        raise ValueError("Pruned FAISS candidate failed retrieval verification.")
    if (
        expected_count
        and bm25_persisted
        and (
            not retrievers.has_complete_bm25_sidecar(reloaded, candidate_dir)
            or retrievers.build_bm25_retriever(reloaded, candidate_dir, top_k=1) is None
        )
    ):
        raise ValueError("Pruned BM25 sidecar failed verification.")


def _unreadable_prune_source(storage_dir: Path, exc: Exception) -> FaissPruneResult:
    logger.warning("Cannot read source index at %s for document pruning: %s", storage_dir, exc)
    return FaissPruneResult(status="unsupported")


def prune_faiss_flat_document(
    existing_storage: Path,
    candidate_dir: Path,
    raw_dir: Path,
    file_name: str,
) -> FaissPruneResult:
    """Rebuild a flat FAISS ``IndexFlatIP`` version without ``file_name``'s vectors."""
    existing_storage, candidate_dir = Path(existing_storage), Path(candidate_dir)
    if (candidate_dir / "meta.json").exists():
        raise ValueError(f"Refusing to modify published index: {candidate_dir}")
    if (
        not (existing_storage / "docstore.json").is_file()
        or not (existing_storage / "index_store.json").is_file()
        or vector_store.detect_backend(existing_storage) != vector_store.BACKEND_FAISS
        or not vector_store.faiss_available()
    ):
        return FaissPruneResult(status="unsupported")

    import faiss
    from llama_index.core import StorageContext
    from llama_index.core.data_structs.data_structs import IndexDict
    from llama_index.core.embeddings import MockEmbedding
    from llama_index.core.storage.docstore import SimpleDocumentStore
    from llama_index.core.storage.index_store import SimpleIndexStore
    import numpy as np

    # LlamaIndex decodes persisted mappings both on load and on docstore access.
    source_decode_errors = (AttributeError, KeyError, TypeError, ValueError)
    try:
        index = vector_store.load_index(existing_storage, embed_model=MockEmbedding(embed_dim=1))
    except (*source_decode_errors, OSError, vector_store.FaissIndexReadError) as exc:
        return _unreadable_prune_source(existing_storage, exc)
    client = getattr(index.vector_store, "client", None)
    if type(client) is not faiss.IndexFlatIP or int(client.d) <= 0:
        return FaissPruneResult(status="unsupported")

    dimension, ntotal = int(client.d), int(client.ntotal)
    if ntotal == 0:
        return FaissPruneResult(status="not_found", dimension=dimension)

    index_struct = getattr(index, "index_struct", None)
    try:
        docstore = index.docstore
        docs = docstore.docs
        ref_doc_info = docstore.get_all_ref_doc_info()
    except source_decode_errors as exc:
        return _unreadable_prune_source(existing_storage, exc)
    ordered = (
        _ordered_flat_positions(getattr(index_struct, "nodes_dict", None), ntotal, docs)
        if index_struct is not None and isinstance(docs, dict)
        else None
    )
    if ordered is None:
        return FaissPruneResult(status="unsupported")

    target_rel, matches = _document_matcher(file_name, Path(raw_dir).resolve(), ref_doc_info or {})
    if not target_rel:
        return FaissPruneResult(status="not_found", remaining_nodes=ntotal, dimension=dimension)

    kept_positions: list[int] = []
    kept_node_ids: list[str] = []
    kept_ref_ids: set[str] = set()
    for pos, node_id in ordered:
        node = docs[node_id]
        # BaseNode accepts lists in relationships, but SOURCE must be a single node.
        try:
            ref_doc_id = node.ref_doc_id
        except source_decode_errors as exc:
            return _unreadable_prune_source(existing_storage, exc)
        if not matches(node, ref_doc_id):
            kept_positions.append(pos)
            kept_node_ids.append(node_id)
            if isinstance(ref_doc_id, str):
                kept_ref_ids.add(ref_doc_id)
    removed_count = ntotal - len(kept_node_ids)
    if removed_count == 0:
        return FaissPruneResult(status="not_found", remaining_nodes=ntotal, dimension=dimension)

    kept_nodes = [docs[node_id] for node_id in kept_node_ids]
    try:
        kept_hashes = {ref_id: docstore.get_document_hash(ref_id) for ref_id in kept_ref_ids}
    except source_decode_errors as exc:
        return _unreadable_prune_source(existing_storage, exc)

    cosine_cls = vector_store._cosine_faiss_cls()
    if cosine_cls is None:
        return FaissPruneResult(status="unsupported")

    new_faiss = faiss.IndexFlatIP(dimension)
    if kept_positions:
        all_vectors = client.reconstruct_n(0, ntotal)
        new_faiss.add(np.ascontiguousarray(all_vectors[kept_positions], dtype="float32"))

    new_docstore = SimpleDocumentStore()
    if kept_nodes:
        new_docstore.add_documents(kept_nodes)
    for ref_id, doc_hash in kept_hashes.items():
        if doc_hash is not None:
            new_docstore.set_document_hash(ref_id, doc_hash)

    expected_nodes_dict = {str(i): node_id for i, node_id in enumerate(kept_node_ids)}
    new_index_struct = IndexDict(
        index_id=index_struct.index_id, summary=getattr(index_struct, "summary", None)
    )
    new_index_struct.nodes_dict = dict(expected_nodes_dict)
    new_index_store = SimpleIndexStore()
    new_index_store.add_index_struct(new_index_struct)

    candidate_dir.mkdir(parents=True, exist_ok=True)
    new_storage_context = StorageContext.from_defaults(
        docstore=new_docstore,
        index_store=new_index_store,
        vector_store=cosine_cls(faiss_index=new_faiss),
    )
    new_storage_context.persist(persist_dir=str(candidate_dir))
    _copy_pruned_source_pages(existing_storage, candidate_dir, target_rel)

    bm25_persisted = False
    if kept_node_ids:
        in_memory_index = VectorStoreIndex(
            index_struct=new_index_struct,
            storage_context=new_storage_context,
            embed_model=MockEmbedding(embed_dim=dimension),
        )
        bm25_persisted = _persist_bm25_sidecar(in_memory_index, candidate_dir, record_snapshot=True)

    _validate_pruned_candidate(
        candidate_dir,
        expected_nodes_dict=expected_nodes_dict,
        dimension=dimension,
        bm25_persisted=bm25_persisted,
    )
    return FaissPruneResult(
        status="pruned",
        removed_nodes=removed_count,
        remaining_nodes=len(kept_node_ids),
        dimension=dimension,
    )


def verify_persisted_index(storage_dir: Path) -> int | None:
    """Verify retrieval and return the persisted default vector width if uniform."""
    index = vector_store.load_index(storage_dir)
    _validate_persisted_embeddings(index, storage_dir)
    if not index.docstore.docs:
        raise ValueError("Persisted index contains no retrievable nodes.")
    if not getattr(index, "index_struct", None):
        raise ValueError("Persisted index has no index structure.")
    vectors = [values for _, values in _iter_index_embedding_dicts(index) if values]
    if vectors:
        sample = next(iter(vectors[0].values()))
    else:
        client = getattr(index.vector_store, "client", None)
        if client is None or not getattr(client, "ntotal", 0):
            raise ValueError("Persisted index contains no embedding vectors.")
        sample = client.reconstruct(0).tolist()
    from llama_index.core.schema import QueryBundle

    if not index.as_retriever(similarity_top_k=1).retrieve(
        QueryBundle(query_str="", embedding=sample)
    ):
        raise ValueError("Persisted index failed a retrieval probe with a stored vector.")

    default_store = index.vector_store
    default_vectors = getattr(getattr(default_store, "data", None), "embedding_dict", None)
    if default_vectors:
        return vector_store._uniform_dimension(default_vectors.values())
    client = getattr(default_store, "client", None)
    return int(client.d) if client is not None and client.ntotal > 0 and client.d > 0 else None

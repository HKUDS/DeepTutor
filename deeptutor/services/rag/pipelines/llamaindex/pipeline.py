"""LlamaIndex-backed RAG pipeline orchestration."""

from __future__ import annotations

import asyncio
from contextvars import copy_context
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional

from deeptutor.knowledge.source_progress import report_source
from deeptutor.runtime.home import get_runtime_data_root
from deeptutor.services.embedding import get_embedding_config
from deeptutor.services.rag.embedding_signature import signature_from_embedding_config
from deeptutor.services.rag.index_versioning import (
    EmbeddingSignature,
    find_matching_version,
    list_kb_versions,
    resolve_storage_dir_for_read,
    resolve_storage_dir_for_rebuild,
    write_version_meta,
)
from deeptutor.services.rag.kb_paths import resolve_kb_dir
from deeptutor.services.rag.visual_assets import VisualAssetStore

from . import storage
from .config import default_top_k, should_show_progress
from .document_loader import LlamaIndexDocumentLoader
from .embedding_adapter import (
    CustomEmbedding,
    bind_operation_embedding,
    configure_llamaindex_settings,
    set_progress_callback,
    verify_embedding_connectivity,
)
from .errors import search_error_result
from .indexing_params import (
    IndexingParams,
    active_params,
    bind_params,
    global_params,
    overrides_from_entry,
    read_published_params,
    reset_params,
    resolve_params,
    use_params,
    write_params,
)


def _notify_indexed_files(documents: list[Any], callback: Callable[..., Any] | None) -> None:
    """Tell the caller which source files actually landed in the index."""
    if callback is None:
        return
    indexed_paths: set[str] = set()
    for document in documents:
        metadata = getattr(document, "metadata", None)
        if isinstance(metadata, dict):
            path = metadata.get("file_path")
            if isinstance(path, str) and path:
                indexed_paths.add(path)
    callback(sorted(indexed_paths))


DEFAULT_KB_BASE_DIR = str(get_runtime_data_root() / "knowledge_bases")

# How long an indexing step may run without reporting any progress before it
# is treated as stalled (see _run_with_stall_guard).
_INDEX_STALL_TIMEOUT_SECONDS = 600.0
# How often the stall guard checks the progress heartbeat.
_INDEX_STALL_POLL_SECONDS = 5.0
_INDEX_WORKERS: dict[str, threading.Event] = {}
_INDEX_WORKERS_LOCK = threading.Lock()

SignatureProvider = Callable[[], EmbeddingSignature | None]


class IndexingStallError(RuntimeError):
    """Raised when an indexing operation makes no progress for too long."""


@dataclass
class StagedDocumentRemoval:
    """Validated, unpublished pruned index candidate awaiting raw-file deletion."""

    candidate_dir: Path
    _commit_fn: Callable[[], None]
    _abort_fn: Callable[[], None]
    _finalized: bool = False

    def commit(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        self._commit_fn()

    def abort(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        self._abort_fn()


_PUBLICATION_CANCEL_GRACE_SECONDS = 2.0


async def _publish_visual_assets(kb_dir, candidates, **kwargs) -> None:
    """Bound cancellation latency while retaining ownership in the real worker."""
    from deeptutor.knowledge.indexing_run import current_run

    run = current_run()
    key = str(kb_dir.resolve())
    marker = _claim_index_worker(key)
    try:
        if run is not None:
            run.retain_worker()
    except BaseException:
        _release_index_worker(key, marker)
        raise

    def release():
        _release_index_worker(key, marker)
        if run is not None:
            run.release_worker()

    def publish():
        try:
            VisualAssetStore(kb_dir).publish(candidates, **kwargs)
        finally:
            release()

    try:
        worker = asyncio.get_running_loop().run_in_executor(None, copy_context().run, publish)
    except BaseException:
        release()
        raise

    def consume_result(future):
        if not future.cancelled():
            future.exception()

    try:
        await asyncio.shield(worker)
    except asyncio.CancelledError:
        deadline = asyncio.get_running_loop().time() + _PUBLICATION_CANCEL_GRACE_SECONDS
        while not worker.done():
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                logging.getLogger(__name__).warning(
                    "Source figure publication did not stop after cancellation; "
                    "its worker retains KB ownership until it exits."
                )
                break
            try:
                await asyncio.wait({worker}, timeout=remaining)
            except asyncio.CancelledError:
                continue
        if worker.done():
            consume_result(worker)
        else:
            worker.add_done_callback(consume_result)
        raise


def _worker_busy_error() -> IndexingStallError:
    return IndexingStallError(
        "A previous indexing worker for this knowledge base is still running. "
        "Wait for it to finish or restart DeepTutor before retrying."
    )


def _ensure_index_worker_available(key: str) -> None:
    with _INDEX_WORKERS_LOCK:
        marker = _INDEX_WORKERS.get(key)
        if marker is not None and not marker.is_set():
            raise _worker_busy_error()


def _claim_index_worker(key: str | None) -> threading.Event | None:
    if key is None:
        return None
    with _INDEX_WORKERS_LOCK:
        previous = _INDEX_WORKERS.get(key)
        if previous is not None and not previous.is_set():
            raise _worker_busy_error()
        marker = threading.Event()
        _INDEX_WORKERS[key] = marker
        return marker


def _release_index_worker(key: str | None, marker: threading.Event | None) -> None:
    if key is None or marker is None:
        return
    marker.set()
    with _INDEX_WORKERS_LOCK:
        if _INDEX_WORKERS.get(key) is marker:
            _INDEX_WORKERS.pop(key, None)


async def _run_with_stall_guard(
    fn: Callable[[], Any],
    *,
    progress_callback: Optional[Callable[..., Any]] = None,
    stall_timeout: Optional[float] = None,
    worker_key: str | None = None,
) -> Any:
    """Run a synchronous indexing step in the executor, failing if it stalls.

    Indexing steps (chunking + embedding) run in a worker thread via
    ``run_in_executor``. A provider that accepts a request but never
    completes it (e.g. a blackholed keep-alive connection) can block that
    thread indefinitely: per-request HTTP timeouts only bound a single
    attempt, and provider retries extend the wait far beyond any reasonable
    budget. Instead of hanging forever, watch the embedding progress
    heartbeat and fail with a clear error once no progress has been reported
    for ``stall_timeout`` seconds.

    The sync function keeps running in its thread after a stall is raised —
    Python cannot interrupt arbitrary synchronous code. Its callback becomes
    silent and a same-KB retry is rejected until that thread actually exits.
    """
    if stall_timeout is None:
        stall_timeout = _INDEX_STALL_TIMEOUT_SECONDS

    worker_marker = _claim_index_worker(worker_key)
    progress_live = threading.Event()
    progress_live.set()
    last_progress = {"at": time.monotonic()}

    def _heartbeat(*args: Any, **kwargs: Any) -> None:
        if not progress_live.is_set():
            return
        last_progress["at"] = time.monotonic()
        if progress_callback is not None:
            progress_callback(*args, **kwargs)

    def _work() -> Any:
        try:
            return fn()
        finally:
            _release_index_worker(worker_key, worker_marker)

    set_progress_callback(_heartbeat)
    try:
        future = asyncio.get_running_loop().run_in_executor(None, copy_context().run, _work)
    except BaseException:
        progress_live.clear()
        _release_index_worker(worker_key, worker_marker)
        raise

    def _consume_terminal_exception(fut: "asyncio.Future[Any]") -> None:
        # The stalled thread may finish after we raise; retrieve its exception
        # so it is not reported as "exception was never retrieved".
        if not fut.cancelled():
            fut.exception()

    try:
        while True:
            done, _ = await asyncio.wait({future}, timeout=_INDEX_STALL_POLL_SECONDS)
            if done:
                return future.result()
            stalled_for = time.monotonic() - last_progress["at"]
            if stalled_for > stall_timeout:
                raise IndexingStallError(
                    f"Indexing made no progress for {stalled_for:.0f}s while "
                    "embedding documents. Check the embedding endpoint; wait "
                    "for the worker to finish or restart DeepTutor before retrying."
                )
    finally:
        progress_live.clear()
        if not future.done():
            future.add_done_callback(_consume_terminal_exception)


class LlamaIndexPipeline:
    """Pipeline that indexes and retrieves KB content via LlamaIndex."""

    supports_document_scope = True

    def __init__(
        self,
        kb_base_dir: Optional[str] = None,
        *,
        signature_provider: SignatureProvider | None = None,
        document_loader: LlamaIndexDocumentLoader | None = None,
    ):
        self.logger = logging.getLogger(__name__)
        self.kb_base_dir = kb_base_dir or DEFAULT_KB_BASE_DIR
        self._signature_provider = signature_provider or signature_from_embedding_config
        self.document_loader = document_loader or LlamaIndexDocumentLoader(self.logger)

    def _configure_settings(self) -> CustomEmbedding | None:
        return configure_llamaindex_settings(self.logger)

    async def _configure_settings_async(self) -> None:
        """Build the provider in a worker; publish scoped state in the calling task."""
        adapter = await asyncio.to_thread(self._configure_settings)
        if adapter is not None:
            bind_operation_embedding(adapter)

    async def _verify_embedding_connectivity(self) -> None:
        await verify_embedding_connectivity(self.logger)

    def _current_signature(self) -> EmbeddingSignature | None:
        return self._signature_provider()

    def _cleanup_failed_version_dir(self, storage_dir: Path, signature: Optional[Any]) -> None:
        _ = signature
        try:
            if storage.cleanup_failed_version_dir(storage_dir):
                self.logger.info(
                    f"Removed empty version dir after failed pipeline run: {storage_dir}"
                )
        except Exception as cleanup_exc:  # pragma: no cover - best-effort
            self.logger.warning(
                f"Could not clean up failed version dir for {storage_dir}: {cleanup_exc}"
            )

    @staticmethod
    def _embedding_source_records(run: Any) -> dict[str, storage.EmbeddingSourceRecord]:
        return {
            key: storage.EmbeddingSourceRecord(key=key, path=path, source_hash=source_hash)
            for key, (path, source_hash) in run.source_receipts().items()
        }

    async def initialize(self, kb_name: str, file_paths: List[str], **kwargs) -> bool:
        # Full builds use the KB's own overrides merged over global defaults.
        params = kwargs.pop("indexing_params", None) or self._effective_params(kb_name)
        with use_params(params):
            self.logger.info(
                "Indexing params for KB '%s': chunk_size=%s chunk_overlap=%s parse_engine=%s",
                kb_name,
                params.chunk_size,
                params.chunk_overlap,
                params.parse_engine or "(global)",
            )
            return await self._initialize(kb_name, file_paths, **kwargs)

    def _effective_params(self, kb_name: str) -> IndexingParams:
        from deeptutor.services.rag.provider_binding import load_kb_config_entry

        entry = load_kb_config_entry(self.kb_base_dir, kb_name)
        return resolve_params(overrides_from_entry(entry))

    async def _initialize(self, kb_name: str, file_paths: List[str], **kwargs) -> bool:
        from deeptutor.knowledge.indexing_run import current_run

        progress_callback = kwargs.get("progress_callback")
        image_progress_callback = kwargs.get("image_progress_callback")
        kb_dir = resolve_kb_dir(self.kb_base_dir, kb_name)
        _ensure_index_worker_available(str(kb_dir.resolve()))
        await self._configure_settings_async()

        self.logger.info(
            f"Initializing KB '{kb_name}' with {len(file_paths)} files using LlamaIndex"
        )

        signature = self._current_signature()
        run = current_run()
        source_records = self._embedding_source_records(run) if run is not None else {}
        storage_dir = storage.resolve_resumable_rebuild_dir(
            kb_dir,
            signature,
            previous_run=run.previous_run if run is not None else None,
            source_records=source_records,
        )
        resumed = storage_dir is not None
        if storage_dir is None:
            storage_dir = resolve_storage_dir_for_rebuild(kb_dir, signature, publication_guard=True)
        if run is not None:
            run.set_candidate_storage(storage_dir)

        try:
            await self._verify_embedding_connectivity()
            visual_candidates = []
            documents = await self.document_loader.load(
                file_paths,
                image_progress_callback=image_progress_callback,
                kb_dir=kb_dir,
                visual_candidates=visual_candidates,
            )
            if not documents:
                self.logger.error("No valid documents found")
                self._cleanup_failed_version_dir(storage_dir, signature)
                return False

            self.logger.info(
                f"Creating VectorStoreIndex with {len(documents)} documents "
                f"(chunking + embedding)..."
            )

            # #1802: validate and publish pixels before persisting nodes that
            # reference them. Failed indexing can leave unused immutable assets;
            # failed asset publication must not leave a partially accepted index.
            # Figure validation and durable writes can outlast desktop health
            # probes. Keep the API loop responsive until publication completes.
            await _publish_visual_assets(kb_dir, visual_candidates, prune_missing=True)
            report_source("chunk")

            def checkpoint_document(path: Path, embedding_reused: bool) -> None:
                if run is not None:
                    run.document(
                        path,
                        "completed",
                        embedding_checkpoint=True,
                        embedding_reused=embedding_reused,
                    )

            await _run_with_stall_guard(
                lambda: storage.create_resumable_index(
                    documents,
                    storage_dir,
                    source_records=source_records,
                    signature=signature,
                    show_progress=should_show_progress(),
                    checkpoint_callback=checkpoint_document if run is not None else None,
                ),
                progress_callback=progress_callback,
                worker_key=str(kb_dir.resolve()),
            )

            self.logger.info(f"Index persisted to {storage_dir}")
            if resumed:
                self.logger.info(f"Resumed interrupted LlamaIndex candidate at {storage_dir}")
            dimension = await self._publish_verified(
                kb_dir,
                storage_dir,
                signature,
                documents,
                inherited_inference=kwargs.get("on_embedding_dimension") is not None,
                can_promote_signature=kwargs.get("on_embedding_dimension") is not None,
                prepare_inference_publication=kwargs.get("prepare_inference_publication"),
            )
            if dimension and (callback := kwargs.get("on_embedding_dimension")):
                callback(dimension)
            _notify_indexed_files(documents, kwargs.get("indexed_file_callback"))

            self.logger.info(f"KB '{kb_name}' initialized successfully with LlamaIndex")
            return True

        except Exception as exc:
            self.logger.error(f"Failed to initialize KB: {exc}")
            self.logger.error(traceback.format_exc())
            # A timed-out executor can still be writing to this directory.
            if not isinstance(exc, IndexingStallError):
                self._cleanup_failed_version_dir(storage_dir, signature)
            raise
        finally:
            set_progress_callback(None)

    async def search(
        self,
        query: str,
        kb_name: str,
        **kwargs,
    ) -> Dict[str, Any]:
        kwargs.pop("mode", None)
        # Numbered exercises require structural lookup: tokenization discards
        # chapter numbers, while top-k fragments omit tables and continuation.
        # This uses completed parses only and leaves ordinary semantic queries
        # on the existing embedding/retrieval path.
        from .exercise_lookup import lookup_exercises, requested_exercises

        document_keys = kwargs.get("document_keys")
        if document_keys is not None and not document_keys:
            return self._nodes_to_result(query, [])
        exact_request = bool(requested_exercises(query)[0])
        if exact_request and document_keys is None:
            kb_dir = resolve_kb_dir(self.kb_base_dir, kb_name)
            try:
                exact = await asyncio.to_thread(
                    lookup_exercises, query, kb_dir, Path(self.kb_base_dir).parent / "parse_cache"
                )
            except Exception:
                self.logger.exception("Exercise lookup unavailable; using normal retrieval")
            else:
                if exact is not None:
                    return exact
        await self._configure_settings_async()
        self.logger.info(f"Searching KB '{kb_name}' with query: {query[:50]}...")

        kb_dir = resolve_kb_dir(self.kb_base_dir, kb_name)
        signature = self._current_signature()
        storage_dir = resolve_storage_dir_for_read(kb_dir, signature)

        if storage_dir is None or not (storage_dir / "docstore.json").exists():
            self.logger.warning(
                f"No matching index found for KB '{kb_name}' at signature "
                f"{signature.hash() if signature else 'n/a'}"
            )
            return {
                "query": query,
                "answer": (
                    "This knowledge base has no index for its selected embedding "
                    "model. Re-index it (or switch back to a previously-used "
                    "embedding model) before querying."
                ),
                "content": "",
                "provider": "llamaindex",
                "needs_reindex": True,
            }

        if exact_request and document_keys is not None:
            try:
                exact = await asyncio.to_thread(
                    lookup_exercises,
                    query,
                    kb_dir,
                    Path(self.kb_base_dir).parent / "parse_cache",
                    document_keys=document_keys,
                    storage_dir=storage_dir,
                )
            except Exception:
                self.logger.exception(
                    "Scoped exercise evidence unavailable; using normal retrieval"
                )
            else:
                if exact is not None and exact.get("sources"):
                    return exact

        embedding_mismatch_warning = self._embedding_mismatch_warning(kb_name)

        try:
            loop = asyncio.get_running_loop()
            top_k = kwargs.get("top_k") or default_top_k()
            # Plain-text nodes carry no document_key; the scoped matcher also
            # needs the raw root to recognise them by location (#2374).
            scope_kwargs = (
                {"document_keys": document_keys, "raw_root": kb_dir / "raw"}
                if document_keys is not None
                else {}
            )
            nodes = await loop.run_in_executor(
                None,
                copy_context().run,
                lambda: storage.retrieve_nodes(
                    storage_dir,
                    query,
                    top_k=top_k,
                    **scope_kwargs,
                ),
            )

            result = self._nodes_to_result(query, nodes)
            if embedding_mismatch_warning:
                result["warning"] = embedding_mismatch_warning
            return result

        except Exception as exc:
            result = search_error_result(query, exc)
            if result.get("error_type"):
                log_message = result.get("log_message") or str(exc)
                self.logger.warning(f"Search failed ({result['error_type']}): {log_message}")
            else:
                self.logger.error(f"Search failed: {exc}")
                self.logger.error(traceback.format_exc())
            return result

    def _embedding_mismatch_warning(self, kb_name: str) -> str:
        try:
            from deeptutor.services.rag.provider_binding import load_kb_config_entry

            kb_entry = load_kb_config_entry(self.kb_base_dir, kb_name)
            if not kb_entry.get("embedding_mismatch"):
                return ""
            stored = kb_entry.get("embedding_model", "unknown")
            current = get_embedding_config().model
            warning = (
                f"Warning: KB '{kb_name}' was indexed with '{stored}' "
                f"but current model is '{current}'. Re-index recommended."
            )
            self.logger.warning(warning)
            return warning
        except Exception:
            return ""

    def _nodes_to_result(self, query: str, nodes: list[Any]) -> Dict[str, Any]:
        context_parts: list[str] = []
        sources: list[dict[str, Any]] = []
        for i, node in enumerate(nodes):
            context_parts.append(node.node.text)
            meta = node.node.metadata or {}
            page = meta.get("page_label")
            if page is None or (isinstance(page, str) and not page.strip()):
                page = meta.get("page", "")
            sources.append(
                {
                    "title": meta.get("file_name", meta.get("title", f"Document {i + 1}")),
                    "content": node.node.text[:200],
                    "source": meta.get("file_path", meta.get("file_name", "")),
                    "page": page,
                    "chunk_id": node.node.node_id or str(i),
                    "score": round(node.score, 4) if node.score is not None else "",
                    **(
                        {
                            "document_key": meta["document_key"],
                            "source_digest": meta.get("source_digest", ""),
                            "source_schema_version": meta.get("source_schema_version", 0),
                            "page_index": meta.get("page_index"),
                            "page_label": meta.get("page_label", ""),
                            "parser_signature": meta.get("parser_signature", ""),
                            "page_status": meta.get("page_status", "unlocated"),
                            "visual_status": meta.get("visual_status", "unknown"),
                            "evidence_text": node.node.text[:6000],
                        }
                        if meta.get("document_key")
                        else {}
                    ),
                    **(
                        {
                            "visual_asset_id": meta["visual_asset_id"],
                            "source_document_id": meta.get("source_document_id", ""),
                            "bbox": meta.get("bbox"),
                            "caption": meta.get("caption", ""),
                            "source_locator": meta.get("source_locator", ""),
                        }
                        if meta.get("visual_asset_id")
                        else {}
                    ),
                }
            )

        content = "\n\n".join(context_parts) if context_parts else ""
        return {
            "query": query,
            "answer": content,
            "content": content,
            "sources": sources,
            "provider": "llamaindex",
        }

    async def add_documents(self, kb_name: str, file_paths: List[str], **kwargs) -> bool:
        explicit_params = kwargs.pop("indexing_params", None)
        progress_callback = kwargs.get("progress_callback")
        image_progress_callback = kwargs.get("image_progress_callback")
        kb_dir = resolve_kb_dir(self.kb_base_dir, kb_name)
        _ensure_index_worker_available(str(kb_dir.resolve()))
        await self._configure_settings_async()

        self.logger.info(f"Adding {len(file_paths)} documents to KB '{kb_name}' using LlamaIndex")

        signature = self._current_signature()
        plan = storage.resolve_add_storage_plan(kb_dir, signature)
        # Appends keep the published version's parameters so one index never
        # mixes chunk shapes; a brand-new index uses the KB's effective params.
        if explicit_params is not None:
            params = explicit_params
        elif plan.existing_storage is not None:
            params = read_published_params(plan.existing_storage) or global_params()
        else:
            params = self._effective_params(kb_name)
        params_token = bind_params(params)

        try:
            await self._verify_embedding_connectivity()

            visual_candidates = []
            documents = await self.document_loader.load(
                file_paths,
                image_progress_callback=image_progress_callback,
                kb_dir=kb_dir,
                visual_candidates=visual_candidates,
            )
            if not documents:
                self.logger.warning("No valid documents to add")
                if plan.existing_storage is None or plan.storage_dir != plan.existing_storage:
                    self._cleanup_failed_version_dir(plan.storage_dir, signature)
                return False

            await _publish_visual_assets(kb_dir, visual_candidates)
            report_source("chunk")
            if plan.existing_storage is not None:
                self.logger.info(f"Loading existing index from {plan.existing_storage}...")
                num_added = await _run_with_stall_guard(
                    lambda: storage.insert_documents(
                        plan.existing_storage, plan.storage_dir, documents
                    ),
                    progress_callback=progress_callback,
                    worker_key=str(kb_dir.resolve()),
                )
                self.logger.info(f"Added {num_added} documents to existing index")

            else:
                self.logger.info(f"Creating new index with {len(documents)} documents...")
                plan.storage_dir.mkdir(parents=True, exist_ok=True)
                num_added = await _run_with_stall_guard(
                    lambda: storage.create_index(
                        documents, plan.storage_dir, show_progress=should_show_progress()
                    ),
                    progress_callback=progress_callback,
                    worker_key=str(kb_dir.resolve()),
                )
                self.logger.info(f"Created new index with {num_added} documents")

            source_version = next(
                (
                    v
                    for v in list_kb_versions(kb_dir)
                    if v.get("storage_path") == str(plan.existing_storage)
                ),
                {},
            )
            inherited = (
                kwargs.get("on_embedding_dimension") is not None
                or source_version.get("inferred_dimension") is True
                or source_version.get("dimension") == 0
            )
            inferred_from = source_version.get("inferred_from_version")
            if (
                signature is not None
                and signature.dimension == 0
                and source_version.get("signature") == signature.hash()
                and source_version.get("dimension") == 0
            ):
                inferred_from = source_version.get("version")
            dimension = await self._publish_verified(
                kb_dir,
                plan.storage_dir,
                signature,
                documents,
                inherited_inference=inherited,
                can_promote_signature=kwargs.get("on_embedding_dimension") is not None,
                inferred_from_version=inferred_from,
                prepare_inference_publication=kwargs.get("prepare_inference_publication"),
            )
            if dimension and (callback := kwargs.get("on_embedding_dimension")):
                callback(dimension)
            _notify_indexed_files(documents, kwargs.get("indexed_file_callback"))
            self.logger.info(f"Successfully added documents to KB '{kb_name}'")
            return True

        except Exception as exc:
            self.logger.error(f"Failed to add documents: {exc}")
            self.logger.error(traceback.format_exc())
            if not isinstance(exc, IndexingStallError) and (
                plan.existing_storage is None or plan.storage_dir != plan.existing_storage
            ):
                self._cleanup_failed_version_dir(plan.storage_dir, signature)
            raise
        finally:
            set_progress_callback(None)
            reset_params(params_token)

    async def _publish_verified(
        self,
        kb_dir,
        storage_dir,
        signature,
        documents,
        *,
        inherited_inference=False,
        can_promote_signature=False,
        inferred_from_version=None,
        prepare_inference_publication=None,
    ):
        from deeptutor.knowledge.indexing_run import current_run
        from deeptutor.services.file_io import atomic_write_json

        run = current_run()
        if run:
            run.phase("verifying")
        dimension = await asyncio.to_thread(storage.verify_persisted_index, storage_dir)
        if run:
            await asyncio.to_thread(run.verify_sources)
        inferred = bool(
            signature is not None
            and dimension
            and (signature.dimension == 0 or inherited_inference)
        )
        if (
            inherited_inference
            and signature is not None
            and signature.dimension > 0
            and dimension != signature.dimension
        ):
            raise ValueError("Persisted index width differs from the inferred embedding dimension.")
        if (params := active_params()) is not None:
            # Recorded before meta.json publishes the version, so a published
            # version always carries the parameters it was chunked with.
            await asyncio.to_thread(write_params, storage_dir, params)
        if signature is not None:
            inference_token = signature.recovery_token
            observed_dimension = None
            if inferred and signature.dimension == 0 and not can_promote_signature:
                # Direct callers without a catalog binding cannot commit a
                # new signature. Preserve their readable zero signature.
                observed_dimension = dimension
                inferred = False
            if inferred:
                if (
                    prepare_inference_publication is not None
                    and signature.dimension == 0
                    and find_matching_version(kb_dir, signature) is None
                ):
                    inference_token = prepare_inference_publication()
                signature = replace(signature, dimension=dimension)
            write_version_meta(
                kb_dir,
                signature,
                storage_dir=storage_dir,
                inferred_dimension=inferred,
                inferred_from_version=inferred_from_version,
                inference_token=inference_token,
                observed_dimension=observed_dimension,
            )
        else:
            atomic_write_json(
                storage_dir / "meta.json",
                {
                    "version": storage_dir.name,
                    "provider": "llamaindex",
                    "state": "published",
                    "readiness_verified": True,
                },
            )
        if run:
            run.data["usable_version"] = storage_dir.name
            paths = dict.fromkeys(
                path
                for document in documents
                if (path := (getattr(document, "metadata", None) or {}).get("file_path"))
            )
            run.documents([Path(path) for path in paths], "completed")
        return dimension if inferred else None

    def _publish_pruned_version(
        self,
        kb_dir: Path,
        existing_storage: Path,
        candidate_dir: Path,
        signature: EmbeddingSignature | None,
        *,
        dimension: int | None,
    ) -> None:
        from deeptutor.services.file_io import atomic_write_json

        if (published_params := read_published_params(existing_storage)) is not None:
            # Preserve the source version's chunk/parser parameters before
            # meta.json publishes candidate_dir so later appends keep the same
            # rules even if KB settings changed after the initial build.
            write_params(candidate_dir, published_params)

        if signature is not None:
            source = next(
                (
                    v
                    for v in list_kb_versions(kb_dir)
                    if v.get("storage_path") == str(existing_storage)
                ),
                {},
            )
            inferred = source.get("inferred_dimension") is True
            pub_sig = (
                replace(signature, dimension=int(source["dimension"]))
                if inferred and signature.dimension == 0 and source.get("dimension")
                else signature
            )
            observed = source.get("observed_dimension") or (
                dimension if not inferred and pub_sig.dimension == 0 else None
            )
            write_version_meta(
                kb_dir,
                pub_sig,
                storage_dir=candidate_dir,
                inferred_dimension=inferred,
                inferred_from_version=source.get("inferred_from_version"),
                inference_token=source.get("inference_token") or signature.recovery_token,
                observed_dimension=observed,
            )
            return

        base: dict[str, Any] = {}
        if (existing_storage / "meta.json").is_file():
            try:
                loaded = json.loads((existing_storage / "meta.json").read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    base = loaded
            except (OSError, ValueError):
                pass
        atomic_write_json(
            candidate_dir / "meta.json",
            {
                **base,
                "version": candidate_dir.name,
                "provider": "llamaindex",
                "layout": "flat",
                "created_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
                "state": "published",
                "readiness_verified": True,
            },
        )

    async def stage_remove_document(
        self, kb_name: str, file_name: str
    ) -> StagedDocumentRemoval | None:
        """Build and validate an unpublished pruned FAISS candidate without publishing it.

        Callers that also remove raw files on disk can delete the raw file while
        the candidate is still unpublished, then call ``commit()`` to publish
        ``meta.json`` (or ``abort()`` if raw deletion fails) so the raw directory
        and published index never diverge.
        """
        from . import vector_store

        kb_dir = resolve_kb_dir(self.kb_base_dir, kb_name)
        worker_key = str(kb_dir.resolve())
        marker = _claim_index_worker(worker_key)
        candidate_dir: Path | None = None
        handed_off = False
        try:
            signature = self._current_signature()
            existing_storage = resolve_storage_dir_for_read(kb_dir, signature)
            if (
                existing_storage is None
                or not (existing_storage / "docstore.json").is_file()
                or vector_store.detect_backend(existing_storage) != vector_store.BACKEND_FAISS
            ):
                return None

            candidate_dir = resolve_storage_dir_for_rebuild(
                kb_dir, signature, publication_guard=True
            )
            result = await asyncio.to_thread(
                storage.prune_faiss_flat_document,
                existing_storage,
                candidate_dir,
                kb_dir / "raw",
                file_name,
            )
            if result.status != "pruned":
                storage.cleanup_failed_version_dir(candidate_dir)
                return None

            staged_dir = candidate_dir

            def _commit() -> None:
                try:
                    self._publish_pruned_version(
                        kb_dir,
                        existing_storage,
                        staged_dir,
                        signature,
                        dimension=result.dimension,
                    )
                    storage.clear_index_cache()
                except BaseException:
                    storage.cleanup_failed_version_dir(staged_dir)
                    raise
                finally:
                    _release_index_worker(worker_key, marker)

            def _abort() -> None:
                try:
                    storage.cleanup_failed_version_dir(staged_dir)
                finally:
                    _release_index_worker(worker_key, marker)

            handed_off = True
            return StagedDocumentRemoval(
                candidate_dir=staged_dir, _commit_fn=_commit, _abort_fn=_abort
            )
        except BaseException:
            if candidate_dir is not None:
                storage.cleanup_failed_version_dir(candidate_dir)
            raise
        finally:
            if not handed_off:
                _release_index_worker(worker_key, marker)

    async def remove_document(self, kb_name: str, file_name: str) -> bool:
        """Remove one document's vectors from a flat FAISS ``IndexFlatIP`` KB."""
        staged = await self.stage_remove_document(kb_name, file_name)
        if staged is None:
            return False
        await asyncio.to_thread(staged.commit)
        return True

    async def delete(self, kb_name: str) -> bool:
        kb_dir = resolve_kb_dir(self.kb_base_dir, kb_name)
        deleted = storage.delete_kb_dir(kb_dir)
        if deleted:
            self.logger.info(f"Deleted KB '{kb_name}'")
        return deleted

"""Unified embedding client backed by normalized provider runtime config."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import threading
from typing import Any, Dict, List, Optional

from deeptutor.services.config.embedding_endpoint import (
    redact_embedding_endpoint_for_display,
)
from deeptutor.services.config.provider_runtime import (
    EMBEDDING_PROVIDERS,
    embedding_endpoint_validation_error,
)

from .adapters import ADAPTER_BACKENDS, BaseEmbeddingAdapter, EmbeddingRequest
from .config import EmbeddingConfig, get_embedding_config
from .limits import request_limits, split_batches
from .validation import validate_embedding_batch


def _resolve_adapter_class(binding: str) -> type[BaseEmbeddingAdapter]:
    provider = (binding or "").strip().lower()
    spec = EMBEDDING_PROVIDERS.get(provider)
    if spec is None:
        supported = sorted(EMBEDDING_PROVIDERS.keys())
        raise ValueError(
            f"Unknown embedding binding: '{binding}'. Supported: {', '.join(supported)}"
        )
    cls = ADAPTER_BACKENDS.get(spec.adapter)
    if cls is None:
        raise ValueError(
            f"No adapter registered for backend '{spec.adapter}' (binding='{binding}')"
        )
    return cls


class EmbeddingClient:
    """Unified embedding client for RAG and retrieval services."""

    # 全局发帖节流：KB reindex 时 LlamaIndex 用线程池并发调 embedding，
    # 每个线程经 _run_in_new_loop 跑独立 event loop——asyncio.Lock 绑定
    # 创建时的 loop，跨 loop 既不互斥还会挂死。必须用线程级锁。
    _spacing_lock: Any = None
    _last_request_monotonic: float = 0.0
    _thread_guard = threading.Lock()

    @classmethod
    def _global_spacing_lock(cls):
        with cls._thread_guard:
            if cls._spacing_lock is None:
                cls._spacing_lock = threading.Lock()
        return cls._spacing_lock

    @staticmethod
    @asynccontextmanager
    async def _hold_spacing_lock():
        """Acquire the cross-thread lock without blocking the current loop."""
        import asyncio

        lock = EmbeddingClient._global_spacing_lock()
        while not lock.acquire(blocking=False):
            await asyncio.sleep(0.05)
        try:
            yield
        finally:
            lock.release()

    async def _wait_for_request_slot(self) -> None:
        """Space request starts across threads/loops without serializing HTTP.

        Text and multimodal calls share the same clock. No delay means no
        throttling; adapters still enforce their own concurrency/retry policy.
        """
        import asyncio
        from time import monotonic

        delay = self.config.batch_delay
        if delay <= 0:
            return
        async with EmbeddingClient._hold_spacing_lock():
            # The event loop can wake us one clock tick early on Windows.
            last = EmbeddingClient._last_request_monotonic
            now = monotonic()
            while now - last < delay:
                await asyncio.sleep(delay - (now - last))
                now = monotonic()
            EmbeddingClient._last_request_monotonic = now

    async def _embed_batch(self, request: EmbeddingRequest, items: int) -> Any:
        """One request to the provider, counted in the account's usage ledger."""
        from deeptutor.services.llm.service_usage import (
            ITEMS,
            TOKENS,
            ServiceMeasurement,
            reported_tokens,
        )

        binding = (self.config.binding or "").strip().lower()
        meter = ServiceMeasurement(
            "embedding",
            provider=binding,
            model=self.config.model,
            spec=EMBEDDING_PROVIDERS.get(binding),
            base_url=self.config.base_url,
        )
        try:
            await self._wait_for_request_slot()
            response = await self.adapter.embed(request)
        except BaseException:
            meter.finish(status="failed")
            raise
        # Tokens only when the provider reports them; the texts always.
        meter.finish(
            units={ITEMS: items, TOKENS: reported_tokens(getattr(response, "usage", None))}
        )
        return response

    def __init__(self, config: Optional[EmbeddingConfig] = None):
        self.config = config or get_embedding_config()
        self.logger = logging.getLogger(__name__)
        endpoint = self.config.effective_url or self.config.base_url
        problem = embedding_endpoint_validation_error(self.config.binding, endpoint)
        if problem:
            displayed_endpoint = redact_embedding_endpoint_for_display(endpoint)
            raise ValueError(
                f"{problem} Current Settings endpoint is {displayed_endpoint!r}. "
                "DeepTutor sends embedding requests to the Settings URL exactly; "
                "update the visible Endpoint URL instead of relying on hidden path appending."
            )
        adapter_class = _resolve_adapter_class(self.config.binding)
        self.adapter = adapter_class(
            {
                "api_key": self.config.api_key,
                "base_url": self.config.effective_url or self.config.base_url,
                "api_version": self.config.api_version,
                "model": self.config.model,
                "dimensions": self.config.dim,
                "send_dimensions": self.config.send_dimensions,
                "request_timeout": self.config.request_timeout,
                "extra_headers": self.config.extra_headers or {},
                "binding": self.config.binding,
            }
        )
        self.logger.info(
            f"Initialized embedding client with {self.config.binding} adapter "
            f"(model: {self.config.model}, dimensions: {self.config.dim})"
        )

    async def embed(
        self,
        texts: List[str],
        progress_callback=None,
        *,
        input_type: str | None = None,
    ) -> List[List[float]]:
        """Embed text batches, optionally identifying their retrieval role."""
        if not texts:
            return []

        # Only adapters that opted in receive the role. Forwarding it to every
        # backend would change the request Jina has always sent (no `task`) and
        # silently invalidate the indexes built from it.
        role = input_type if getattr(self.adapter, "SUPPORTS_INPUT_TYPE", False) else None

        # The configured batch size only goes as far as the vendor's own limits.
        # Without them, indexing a document with many chunks fails even though
        # "Test connection" passed.
        limits = request_limits(self.config.binding, self.config.model)
        batches = split_batches(texts, limits, self.config.batch_size)
        all_embeddings: List[List[float]] = []
        expected_dim: int | None = None

        total_batches = len(batches)
        for i, (start, end) in enumerate(batches):
            batch = texts[start:end]
            request = EmbeddingRequest(
                texts=batch,
                model=self.config.model,
                dimensions=self.config.dim or None,
                input_type=role,
            )
            try:
                response = await self._embed_batch(request, len(batch))
            except Exception as exc:
                # Capture batch context so the task log stream / KB diagnostics
                # show actionable info instead of a bare exception string.
                import traceback

                first_chunk_chars = len(batch[0]) if batch else 0
                longest_chunk_chars = max((len(t) for t in batch), default=0)
                self.logger.error(
                    f"Embedding batch failed "
                    f"(binding={self.config.binding}, model={self.config.model}, "
                    f"batch_index={i + 1}/{total_batches}, batch_items={len(batch)}, "
                    f"first_chunk_chars={first_chunk_chars}, "
                    f"longest_chunk_chars={longest_chunk_chars}): {exc}\n"
                    f"{traceback.format_exc()}"
                )
                raise
            validated = validate_embedding_batch(
                response.embeddings,
                expected_count=len(batch),
                binding=self.config.binding,
                model=self.config.model,
                batch_index=i + 1,
                total_batches=total_batches,
                start_index=start,
            )
            batch_dim = len(validated[0]) if validated else 0
            if expected_dim is None:
                expected_dim = batch_dim
            elif batch_dim != expected_dim:
                raise ValueError(
                    "Embedding provider returned inconsistent vector dimensions "
                    f"across batches (binding={self.config.binding}, "
                    f"model={self.config.model}): expected {expected_dim}, "
                    f"got {batch_dim} in batch {i + 1}/{total_batches}. "
                    "Use a single embedding model/dimension and re-index the knowledge base."
                )

            all_embeddings.extend(validated)

            # Report progress after each batch
            if progress_callback:
                try:
                    progress_callback(i + 1, total_batches)
                except Exception as exc:
                    # Progress feedback is best-effort: never fail the embedding
                    # run, but never lose the failure silently either — index
                    # progress would read as stalled with no trace why.
                    self.logger.warning(
                        f"Embedding progress callback failed "
                        f"(batch {i + 1}/{total_batches}): {exc}",
                        exc_info=True,
                    )

        self.logger.debug(
            f"Generated {len(all_embeddings)} embeddings using "
            f"{self.config.binding} (requests={total_batches})"
        )
        return all_embeddings

    def supports_multimodal_contents(self) -> bool:
        """Return whether the configured adapter/model accepts multimodal contents."""
        try:
            info = self.adapter.get_model_info()
            if "multimodal" in info:
                return bool(info.get("multimodal"))
        except Exception:
            pass

        spec = EMBEDDING_PROVIDERS.get(self.config.binding)
        return bool(spec and spec.multimodal)

    async def embed_contents(
        self,
        contents: List[Dict[str, Any]],
        *,
        progress_callback=None,
    ) -> List[List[float]]:
        """Embed provider-agnostic multimodal content items.

        ``contents`` uses the same simple contract as ``EmbeddingRequest``:
        ``[{"text": "..."}, {"image": "data:...|url"}, {"video": "..."}]``.
        All batches in one call must return the same vector dimension.
        """
        if not contents:
            return []
        if not self.supports_multimodal_contents():
            raise ValueError(
                "Configured embedding provider/model does not support multimodal contents."
            )

        limits = request_limits(self.config.binding, self.config.model)
        batches = split_batches(contents, limits, self.config.batch_size)
        all_embeddings: List[List[float]] = []
        total_batches = len(batches)
        expected_dim: int | None = None

        for i, (start, end) in enumerate(batches):
            batch = contents[start:end]
            request = EmbeddingRequest(
                texts=[],
                model=self.config.model,
                dimensions=self.config.dim or None,
                contents=batch,
                enable_fusion=False,
            )
            response = await self._embed_batch(request, len(batch))
            validated = validate_embedding_batch(
                response.embeddings,
                expected_count=len(batch),
                binding=self.config.binding,
                model=self.config.model,
                batch_index=i + 1,
                total_batches=total_batches,
                start_index=start,
            )
            batch_dim = len(validated[0]) if validated else 0
            if expected_dim is None:
                expected_dim = batch_dim
            elif batch_dim != expected_dim:
                raise ValueError(
                    "Embedding provider returned inconsistent vector dimensions "
                    f"across batches (binding={self.config.binding}, "
                    f"model={self.config.model}): expected {expected_dim}, "
                    f"got {batch_dim} in batch {i + 1}/{total_batches}. "
                    "Use a single embedding model/dimension and re-index the knowledge base."
                )
            all_embeddings.extend(validated)

            if progress_callback:
                try:
                    progress_callback(i + 1, total_batches)
                except Exception as exc:
                    # Same contract as embed(): log and continue, so a broken
                    # progress sink cannot stall multimodal indexing invisibly.
                    self.logger.warning(
                        f"Embedding progress callback failed "
                        f"(batch {i + 1}/{total_batches}): {exc}",
                        exc_info=True,
                    )

        return all_embeddings

    def embed_sync(self, texts: List[str]) -> List[List[float]]:
        import asyncio

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.embed(texts))

        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor() as executor:
            future = executor.submit(asyncio.run, self.embed(texts))
            return future.result()


_client: Optional[EmbeddingClient] = None


def get_embedding_client(config: Optional[EmbeddingConfig] = None) -> EmbeddingClient:
    global _client
    resolved_config = config or get_embedding_config()
    client = _client
    if client is None or client.config != resolved_config:
        client = EmbeddingClient(resolved_config)
        _client = client
    # Each caller retains its own client even if another worker changes the cache.
    return client


def reset_embedding_client() -> None:
    global _client
    _client = None

"""Detect or suggest a model context window during settings diagnostics."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from typing import Any

import aiohttp

from deeptutor.services.keypool import primary_api_key
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.context_window import (
    coerce_positive_int,
    default_context_window_for_model,
    known_context_window,
)
from deeptutor.services.llm.model_listing import plan_listing, read_listing
from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled

logger = logging.getLogger(__name__)

_CONTEXT_WINDOW_KEYS = (
    "context_window",
    "context_window_tokens",
    "context_length",
    "context_size",
    "max_context_tokens",
    "max_context_length",
    "max_model_len",
    "max_sequence_length",
    "n_ctx",
)


@dataclass(frozen=True)
class ContextWindowDetectionResult:
    """Structured context-window detection output."""

    context_window: int
    source: str
    detail: str
    detected_at: str


def _record_identities(item: Mapping[str, Any]) -> set[str]:
    # A display name shared by multiple models is not a deployment ID.
    identities = {str(item.get(key) or "").strip().lower() for key in ("id", "model")} - {""}
    return identities or ({str(item.get("name") or "").strip().lower()} - {""})


def metadata_context_window(value: Any) -> int | None:
    """Read a total token window only, never an input or output limit."""
    if isinstance(value, Mapping):
        for key in _CONTEXT_WINDOW_KEYS:
            parsed = coerce_positive_int(value.get(key))
            if parsed is not None:
                return parsed
        limit = value.get("limit")
        if isinstance(limit, Mapping):
            parsed = coerce_positive_int(limit.get("context"))
            if parsed is not None:
                return parsed
        # Search metadata containers only, never unrelated models/endpoints.
        for key in (
            "meta",
            "metadata",
            "limits",
            "token_limits",
            "capabilities",
            "model_info",
        ):
            parsed = metadata_context_window(value.get(key))
            if parsed is not None:
                return parsed
    elif isinstance(value, list):
        for nested in value:
            parsed = metadata_context_window(nested)
            if parsed is not None:
                return parsed
    return None


def _iter_model_records(payload: Any) -> Iterable[Mapping[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, Mapping):
                yield item
        return
    if not isinstance(payload, Mapping):
        return
    if _record_identities(payload):
        yield payload
    for key in ("data", "models", "result", "items"):
        items = payload.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, Mapping):
                    yield item


def _extract_context_window_from_payload(payload: Any, model: str) -> int | None:
    target = (model or "").strip().lower()
    if not target:
        return None

    records = list(_iter_model_records(payload))
    candidates = [item for item in records if target in _record_identities(item)]
    if not candidates:
        # Strip a namespace from one side only. "a/model" is never evidence
        # for "b/model", even when the listing has a single matching suffix.
        aliases = [
            item
            for item in records
            if any(
                target == identity.partition("/")[2] or identity == target.partition("/")[2]
                for identity in _record_identities(item)
            )
        ]
        if len(aliases) != 1:
            return None
        candidates = aliases
    windows = {metadata_context_window(item) for item in candidates}
    windows.discard(None)
    return windows.pop() if len(windows) == 1 else None


async def _detect_from_models_endpoint(
    llm_config: LLMConfig,
    *,
    on_log: Callable[[str], None] | None = None,
) -> int | None:
    base_url = str(llm_config.base_url or llm_config.effective_url or "").strip()
    if not base_url:
        return None

    listing = plan_listing(
        llm_config.binding, base_url.rstrip("/"), api_format=llm_config.api_format
    )
    connector = aiohttp.TCPConnector(ssl=False) if disable_ssl_verify_enabled() else None
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=12),
        connector=connector,
        trust_env=True,
    ) as session:
        found = await read_listing(
            session, listing, primary_api_key(llm_config.api_key), llm_config.extra_headers
        )
    if found.status != "connected":
        logger.debug("Context-window metadata request failed: %s", found.status)
        if on_log is not None:
            reason = f"HTTP {found.http_status}" if found.http_status else found.status
            on_log(f"`GET {listing.url}` returned {reason}; skipping metadata detection.")
        return None

    return _extract_context_window_from_payload(found.rows, llm_config.model)


async def detect_context_window(
    llm_config: LLMConfig,
    *,
    on_log: Callable[[str], None] | None = None,
) -> ContextWindowDetectionResult:
    """Detect the current model's context window or fall back to the runtime default."""
    detected_at = datetime.now(timezone.utc).isoformat()
    metadata_window = await _detect_from_models_endpoint(llm_config, on_log=on_log)
    if metadata_window is not None:
        return ContextWindowDetectionResult(
            context_window=metadata_window,
            source="metadata",
            detail="Detected from provider `/models` metadata.",
            detected_at=detected_at,
        )

    base_url = str(llm_config.base_url or llm_config.effective_url or "").strip() or None
    known_window = known_context_window(
        llm_config.model, binding=getattr(llm_config, "binding", None), base_url=base_url
    )
    if known_window is not None:
        from deeptutor.services.llm.models_dev_catalog import get_models_dev_catalog_status

        snapshot_date = get_models_dev_catalog_status().get("snapshot_date") or ""
        detail = (
            f"Matched exact model context capacity from models.dev (snapshot {snapshot_date})."
            if snapshot_date
            else "Matched exact model context capacity from models.dev."
        )
        return ContextWindowDetectionResult(
            context_window=known_window,
            source="known_model",
            detail=detail,
            detected_at=detected_at,
        )

    fallback = default_context_window_for_model(
        model=llm_config.model,
        max_tokens=llm_config.max_tokens,
        binding=getattr(llm_config, "binding", None),
        base_url=base_url,
    )
    return ContextWindowDetectionResult(
        context_window=fallback,
        source="default",
        detail="Context capacity is unknown. This is a conservative runtime budget, not a detected model limit.",
        detected_at=detected_at,
    )


__all__ = ["ContextWindowDetectionResult", "detect_context_window", "metadata_context_window"]

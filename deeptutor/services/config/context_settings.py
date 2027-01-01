"""Shared context settings, independent of provider and LLM clients."""

from __future__ import annotations

from pathlib import Path
from typing import Any

MAX_EFFECTIVE_CONTEXT_WINDOW = 1_000_000


def coerce_positive_int(value: Any) -> int | None:
    """Parse a positive integer from arbitrary input."""
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def configured_window_source(value: Any, source: str | None) -> str:
    if source == "default" or coerce_positive_int(value) is None:
        return "default"
    # Values saved before the provenance field was introduced were manual.
    return source if source in ("metadata", "known_model", "global") else "manual"


def configured_model_window(model: dict[str, Any]) -> tuple[int | None, str]:
    """Read deployment metadata and pre-migration manual limits, never estimates."""
    window = coerce_positive_int(model.get("context_window")) or coerce_positive_int(
        model.get("context_window_tokens")
    )
    source = configured_window_source(window, model.get("context_window_source"))
    return (None if source == "default" else window), source


FileRevision = tuple[Path, int, int, int] | None
ContextSettingsRevision = tuple[FileRevision, FileRevision]


def _revision(path: Path) -> FileRevision:
    try:
        info = path.stat()
    except OSError:
        return None
    return (path, info.st_ino, info.st_mtime_ns, info.st_size)


def context_settings_revision(catalog_path: Path) -> ContextSettingsRevision:
    """Track local edits and atomic replacements, including writes by other workers."""
    from .loader import get_runtime_settings_dir

    return _revision(get_runtime_settings_dir() / "agents.yaml"), _revision(catalog_path)

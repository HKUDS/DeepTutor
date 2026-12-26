"""Per-knowledge-base indexing parameters for the LlamaIndex engine.

A knowledge base may override the global chunk geometry and the document
parsing engine (``kb_config.json`` → ``indexing_overrides``). Resolution order:

* full builds (create / re-index) use ``overrides`` merged over the global
  LlamaIndex settings;
* incremental uploads keep the parameters recorded in the published index
  version (``indexing_params.json``) so one index never mixes chunk shapes;
  legacy versions without that file keep the historical global behavior.

The active parameters are bound to the current indexing operation through a
``ContextVar``. Indexing work runs through ``copy_context()`` / ``to_thread``,
so concurrent builds of different knowledge bases never observe each other's
values (unlike LlamaIndex's process-global ``Settings``).
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Iterator, Mapping

from .config import chunk_geometry

PARAMS_FILENAME = "indexing_params.json"
OVERRIDES_KEY = "indexing_overrides"
OVERRIDE_FIELDS = ("chunk_size", "chunk_overlap", "parse_engine")

CHUNK_SIZE_MIN = 64
CHUNK_SIZE_MAX = 8192

SUPPORTED_PROVIDER = "llamaindex"


class IndexingOverridesError(ValueError):
    """User-supplied per-KB indexing overrides are invalid."""


@dataclass(frozen=True)
class IndexingParams:
    chunk_size: int
    chunk_overlap: int
    # ``None`` follows the globally active document-parsing engine.
    parse_engine: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def fingerprint(self) -> str:
        encoded = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]

    @classmethod
    def from_dict(cls, payload: Any) -> "IndexingParams | None":
        if not isinstance(payload, Mapping):
            return None
        try:
            chunk_size = int(payload["chunk_size"])
            chunk_overlap = int(payload["chunk_overlap"])
        except (KeyError, TypeError, ValueError):
            return None
        engine = payload.get("parse_engine")
        engine = engine.strip().lower() if isinstance(engine, str) and engine.strip() else None
        return cls(chunk_size=chunk_size, chunk_overlap=chunk_overlap, parse_engine=engine)


def _parse_engines() -> frozenset[str]:
    from deeptutor.services.config.runtime_settings import _DOCUMENT_PARSING_ENGINES

    return _DOCUMENT_PARSING_ENGINES


def _strict_int(name: str, value: Any) -> int:
    if isinstance(value, bool):
        raise IndexingOverridesError(f"{name} must be an integer.")
    if isinstance(value, float) and not value.is_integer():
        raise IndexingOverridesError(f"{name} must be an integer.")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise IndexingOverridesError(f"{name} must be an integer.") from exc


def normalize_overrides(raw: Any) -> dict[str, Any]:
    """Validate user overrides; ``None`` / missing values mean "inherit"."""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise IndexingOverridesError("indexing_overrides must be an object.")
    unknown = set(raw) - set(OVERRIDE_FIELDS)
    if unknown:
        raise IndexingOverridesError(
            f"Unsupported indexing override(s): {', '.join(sorted(unknown))}."
        )
    result: dict[str, Any] = {}
    if raw.get("chunk_size") is not None:
        size = _strict_int("chunk_size", raw["chunk_size"])
        if not CHUNK_SIZE_MIN <= size <= CHUNK_SIZE_MAX:
            raise IndexingOverridesError(
                f"chunk_size must be between {CHUNK_SIZE_MIN} and {CHUNK_SIZE_MAX}."
            )
        result["chunk_size"] = size
    if raw.get("chunk_overlap") is not None:
        overlap = _strict_int("chunk_overlap", raw["chunk_overlap"])
        if overlap < 0:
            raise IndexingOverridesError("chunk_overlap must not be negative.")
        if overlap > CHUNK_SIZE_MAX - 1:
            raise IndexingOverridesError(f"chunk_overlap must be below {CHUNK_SIZE_MAX}.")
        result["chunk_overlap"] = overlap
    if "chunk_size" in result and "chunk_overlap" in result:
        if result["chunk_overlap"] >= result["chunk_size"]:
            raise IndexingOverridesError("chunk_overlap must be smaller than chunk_size.")
    engine = raw.get("parse_engine")
    if engine is not None:
        if not isinstance(engine, str):
            raise IndexingOverridesError("parse_engine must be a string.")
        engine = engine.strip().lower()
        if engine:
            if engine not in _parse_engines():
                raise IndexingOverridesError(f"Unknown document parsing engine '{engine}'.")
            result["parse_engine"] = engine
    return result


def global_params() -> IndexingParams:
    chunk_size, chunk_overlap = chunk_geometry()
    return IndexingParams(chunk_size=chunk_size, chunk_overlap=chunk_overlap)


def resolve_params(overrides: Any = None) -> IndexingParams:
    """Merge (already persisted) overrides over the global defaults."""
    try:
        values = normalize_overrides(overrides)
    except IndexingOverridesError:
        # A hand-edited catalog must not block indexing; fall back to globals.
        values = {}
    base = global_params()
    chunk_size = values.get("chunk_size", base.chunk_size)
    chunk_overlap = values.get("chunk_overlap", base.chunk_overlap)
    # Cross-field clamp: e.g. a small per-KB size with the global overlap.
    chunk_overlap = max(0, min(chunk_overlap, chunk_size - 1))
    return IndexingParams(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        parse_engine=values.get("parse_engine"),
    )


def overrides_from_entry(entry: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = (entry or {}).get(OVERRIDES_KEY)
    try:
        return normalize_overrides(raw)
    except IndexingOverridesError:
        return {}


def read_published_params(storage_dir: Path | None) -> IndexingParams | None:
    if storage_dir is None:
        return None
    try:
        payload = json.loads((Path(storage_dir) / PARAMS_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return IndexingParams.from_dict(payload)


def write_params(storage_dir: Path, params: IndexingParams) -> None:
    from deeptutor.services.file_io import atomic_write_json

    atomic_write_json(
        Path(storage_dir) / PARAMS_FILENAME,
        {**params.to_dict(), "fingerprint": params.fingerprint()},
    )


def _global_parse_engine() -> str:
    try:
        from deeptutor.services.config.runtime_settings import (
            _DEFAULT_DOCUMENT_PARSING_ENGINE,
            load_document_parsing_settings,
        )

        return str(
            load_document_parsing_settings().get("engine") or _DEFAULT_DOCUMENT_PARSING_ENGINE
        )
    except Exception:
        return "text_only"


def latest_published_storage(kb_dir: Path) -> Path | None:
    """The newest ready index version of a KB (fallback for status reporting)."""
    from deeptutor.services.rag.index_versioning import list_kb_versions

    for version in list_kb_versions(kb_dir):
        if version.get("ready") and version.get("storage_path"):
            return Path(version["storage_path"])
    return None


def _active_published_storage(kb_dir: Path, entry: Mapping[str, Any]) -> Path | None:
    """Match the version ``add_documents`` / ``search`` reads for this KB."""
    try:
        from deeptutor.services.rag.embedding_binding import entry_signature
        from deeptutor.services.rag.index_versioning import resolve_storage_dir_for_read

        signature = entry_signature(dict(entry), kb_dir=kb_dir)
        resolved = resolve_storage_dir_for_read(kb_dir, signature)
        if resolved is not None:
            return resolved
    except Exception:
        pass
    return latest_published_storage(kb_dir)


def append_parse_engine(kb_dir: Path, entry: Mapping[str, Any] | None) -> str | None:
    """The pinned engine an upload to this KB will use; ``None`` follows the global one."""
    entry = entry or {}
    storage_dir = _active_published_storage(kb_dir, entry)
    if storage_dir is None:
        return overrides_from_entry(entry).get("parse_engine")
    published = read_published_params(storage_dir)
    return published.parse_engine if published is not None else None


def _parse_engine_readiness() -> dict[str, dict[str, Any]]:
    readiness: dict[str, dict[str, Any]] = {}
    try:
        from deeptutor.services.parsing.engines.factory import get_parser

        for engine_id in sorted(_parse_engines()):
            try:
                parser = get_parser(engine_id)
                report = parser.is_ready(parser.resolve_config())
                readiness[engine_id] = {
                    "ready": bool(report.ready),
                    "reason": str(report.reason or ""),
                    "message": str(report.message or ""),
                }
            except Exception:
                continue
    except Exception:
        pass
    return readiness


def params_status(kb_dir: Path, entry: Mapping[str, Any] | None) -> dict[str, Any]:
    """Describe overrides, effective and published parameters for one KB."""
    from deeptutor.knowledge.kb_types import is_connected_kb
    from deeptutor.services.rag.factory import normalize_provider_name

    entry = entry or {}
    provider = normalize_provider_name(entry.get("rag_provider"))
    supported = provider == SUPPORTED_PROVIDER and not is_connected_kb(dict(entry))
    overrides = overrides_from_entry(entry)
    base = global_params()
    global_engine = _global_parse_engine()
    effective = resolve_params(overrides)
    storage_dir = _active_published_storage(kb_dir, entry) if supported else None
    published = read_published_params(storage_dir)
    if not supported or storage_dir is None:
        recommended = False
    elif published is not None:
        recommended = published.fingerprint() != effective.fingerprint()
    else:
        # Legacy version: built with the global settings of its time.
        recommended = bool(overrides)
    return {
        "supported": supported,
        "provider": provider,
        "overrides": overrides,
        "global": {**base.to_dict(), "parse_engine": global_engine},
        "effective": {
            **effective.to_dict(),
            "parse_engine": effective.parse_engine or global_engine,
        },
        "published": published.to_dict() if published is not None else None,
        "has_index": storage_dir is not None,
        "reindex_recommended": recommended,
        "limits": {"chunk_size_min": CHUNK_SIZE_MIN, "chunk_size_max": CHUNK_SIZE_MAX},
        "parse_engines": sorted(_parse_engines()),
        "parse_engine_readiness": _parse_engine_readiness(),
    }


_active_params: ContextVar[IndexingParams | None] = ContextVar(
    "deeptutor_llamaindex_indexing_params", default=None
)


def active_params() -> IndexingParams | None:
    return _active_params.get()


def bind_params(params: IndexingParams | None) -> Token:
    return _active_params.set(params)


def reset_params(token: Token) -> None:
    _active_params.reset(token)


@contextmanager
def use_params(params: IndexingParams | None) -> Iterator[IndexingParams | None]:
    token = _active_params.set(params)
    try:
        yield params
    finally:
        _active_params.reset(token)


__all__ = [
    "CHUNK_SIZE_MAX",
    "CHUNK_SIZE_MIN",
    "IndexingOverridesError",
    "IndexingParams",
    "OVERRIDES_KEY",
    "OVERRIDE_FIELDS",
    "PARAMS_FILENAME",
    "SUPPORTED_PROVIDER",
    "active_params",
    "append_parse_engine",
    "bind_params",
    "global_params",
    "latest_published_storage",
    "normalize_overrides",
    "overrides_from_entry",
    "params_status",
    "read_published_params",
    "resolve_params",
    "reset_params",
    "use_params",
    "write_params",
]

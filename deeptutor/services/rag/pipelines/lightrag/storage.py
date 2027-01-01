"""On-disk layout for a LightRAG-backed knowledge base.

Like the GraphRAG/PageIndex pipelines, a LightRAG KB keeps a self-contained
store inside the KB's flat ``version-N`` directory (reused from
``index_versioning`` with a ``None`` signature). That dir is LightRAG's
``working_dir``: LightRAG writes its KV stores, vector DBs and the knowledge
graph there::

    <kb_dir>/version-N/
        kv_store_*.json
        vdb_*.json
        graph_chunk_entity_relation.graphml
        meta.json            # synthetic "ready" marker (see write_meta)

The synthetic ``meta.json`` makes the existing "is this KB initialised?" and
index-versions UI checks treat a LightRAG KB as ready without teaching the
manager about LightRAG internals.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from deeptutor.services.embedding.config import EmbeddingConfig
    from deeptutor.services.rag.index_versioning import EmbeddingSignature

from deeptutor.services.file_io import atomic_write_json

logger = logging.getLogger(__name__)

META_FILENAME = "meta.json"
PROVIDER = "lightrag"
ADAPTER_SCHEMA = 2
PUBLISHED_STATE = "published"

# Glob patterns LightRAG writes once it has actually built chunk/vector data.
# A graphml file alone is not enough: LightRAG creates an empty graph at startup
# before any document is successfully processed.
_OUTPUT_GLOBS = ("vdb_*.json", "kv_store_text_chunks.json")
_DOC_STATUS_FILENAME = "kv_store_doc_status.json"
_SUCCESS_STATUSES = {"processed", "completed", "done", "success", "indexed"}
_FAILED_STATUSES = {"failed", "error"}


def working_dir(root_dir: Path) -> Path:
    """LightRAG's working dir == the version-N root."""
    return Path(root_dir)


def _store_root(root_dir: Path) -> Path:
    """Resolve native workspace storage while retaining legacy flat reads."""
    root = Path(root_dir)
    if (root / _DOC_STATUS_FILENAME).exists() or any(root.glob("vdb_*.json")):
        return root
    meta = _read_meta(root)
    workspace = str((meta or {}).get("workspace") or "").strip()
    if not workspace:
        from .engine import workspace_for

        workspace = workspace_for(root)
    candidate = root / workspace
    return candidate if candidate.is_dir() else root


def has_output(root_dir: Path | None) -> bool:
    """True when LightRAG has at least one successfully indexed document."""
    if root_dir is None:
        return False
    root = _store_root(Path(root_dir))
    if not root.is_dir():
        return False

    status_signal = _doc_status_has_success(root)
    if status_signal is not None:
        return status_signal

    for pattern in _OUTPUT_GLOBS:
        for path in root.glob(pattern):
            try:
                if path.is_file() and path.stat().st_size > 2:
                    return True
            except OSError:
                continue
    return False


def _doc_status_has_success(root_dir: Path) -> bool | None:
    payload = _read_doc_status(root_dir)
    if not payload:
        return None

    saw_failure = False
    for item in payload.values():
        if not isinstance(item, dict):
            continue
        chunks = item.get("chunks_list")
        if isinstance(chunks, list) and len(chunks) > 0:
            return True
        status = str(item.get("status") or "").lower()
        if status in _SUCCESS_STATUSES:
            return True
        if status in _FAILED_STATUSES:
            saw_failure = True

    return False if saw_failure else None


def doc_count(root_dir: Path | None) -> int | None:
    """Return the count of successfully indexed LightRAG documents, or ``None``.

    Resolves the native workspace store first (mirroring :func:`has_output` and
    :func:`failure_summary`), so a native-layout index whose
    ``kv_store_doc_status.json`` lives under the ``deeptutor_<hash>`` workspace
    subdir is counted instead of being reported as ``None``.
    """
    if root_dir is None:
        return None
    payload = _read_doc_status(_store_root(Path(root_dir)))
    if not payload:
        return None
    count = 0
    for item in payload.values():
        if not isinstance(item, dict):
            continue
        chunks = item.get("chunks_list")
        status = str(item.get("status") or "").lower()
        if (isinstance(chunks, list) and chunks) or status in _SUCCESS_STATUSES:
            count += 1
    return count


def failure_summary(root_dir: Path | None, *, limit: int = 3) -> str:
    """Return a short human-readable summary of failed LightRAG documents."""
    if root_dir is None:
        return ""
    payload = _read_doc_status(_store_root(Path(root_dir)))
    if not payload:
        return ""

    failures: list[str] = []
    for item in payload.values():
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").lower()
        error = str(item.get("error_msg") or "").strip()
        if status not in _FAILED_STATUSES and not error:
            continue
        name = str(item.get("file_path") or "document").strip()
        failures.append(f"{name}: {error or status}")
        if len(failures) >= limit:
            break
    return "; ".join(failures)


def document_error(root_dir: Path | None, doc_id: str) -> str:
    """Return the stored LightRAG error for one document, if present."""
    if root_dir is None or not doc_id:
        return ""
    payload = _read_doc_status(_store_root(Path(root_dir)))
    if not payload:
        return ""
    item = payload.get(doc_id)
    if not isinstance(item, dict):
        return ""
    status = str(item.get("status") or "").lower()
    error = str(item.get("error_msg") or "").strip()
    if status in _FAILED_STATUSES or error:
        return error or status
    return ""


def _read_doc_status(root_dir: Path) -> dict[str, Any] | None:
    path = root_dir / _DOC_STATUS_FILENAME
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else None
    except Exception as exc:
        logger.warning("Failed to read LightRAG doc status %s: %s", path, exc)
        return None


def has_any_doc_status(root_dir: Path | None) -> bool:
    if root_dir is None:
        return False
    payload = _read_doc_status(_store_root(Path(root_dir)))
    return bool(payload)


def _read_meta(root_dir: Path) -> dict[str, Any] | None:
    path = Path(root_dir) / META_FILENAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def meta_is_native_published(root_dir: Path | None) -> bool:
    if root_dir is None:
        return False
    meta = _read_meta(Path(root_dir))
    return bool(
        meta
        and meta.get("provider") == PROVIDER
        and meta.get("signature") == PROVIDER
        and meta.get("lightrag_adapter_schema") == ADAPTER_SCHEMA
        and meta.get("parser_bridge_schema") == 1
        and meta.get("state") == PUBLISHED_STATE
        and has_output(Path(root_dir))
    )


def _parser_inputs(root_dir: Path) -> list[dict[str, str]]:
    from .ingress import (
        MANIFEST_FILENAME,
        _bundle_name,
        _contained_regular_file,
        bundles_root,
        load_verified_bundle,
    )

    records: set[tuple[str, str]] = set()
    root = bundles_root(root_dir)
    bundles = list(root.glob("*.bundle")) + list((root / ".long").glob("*.bundle"))
    for bundle in sorted(bundles):
        manifest_path = _contained_regular_file(
            bundle, bundle / MANIFEST_FILENAME, label="manifest"
        )
        candidate = json.loads(manifest_path.read_text(encoding="utf-8"))
        canonical_name = (
            candidate.get("canonical_filename") if isinstance(candidate, dict) else None
        )
        if (
            not isinstance(canonical_name, str)
            or _bundle_name(canonical_name) != bundle.relative_to(root).as_posix()
        ):
            raise ValueError("Invalid bundle name")
        manifest, _ = load_verified_bundle(root_dir, canonical_name)
        parser = manifest.get("parser")
        if not isinstance(parser, dict):
            continue
        records.add(
            (
                str(parser.get("engine") or ""),
                str(parser.get("parser_signature") or ""),
            )
        )
    return [
        {"engine": engine, "parser_signature": signature} for engine, signature in sorted(records)
    ]


def read_published_policy(root_dir: Path | None) -> dict[str, Any] | None:
    if root_dir is None or not meta_is_native_published(root_dir):
        return None
    meta = _read_meta(Path(root_dir)) or {}
    policy = meta.get("indexing_policy")
    if isinstance(policy, dict):
        return policy
    return {"policy": "legacy_unpinned"}


def latest_published_root(kb_dir: Path) -> Path | None:
    """Return the newest native published version, ignoring failed candidates."""
    from deeptutor.services.rag.index_versioning import list_kb_versions

    for entry in list_kb_versions(Path(kb_dir)):
        root = Path(str(entry.get("storage_path") or ""))
        if meta_is_native_published(root):
            return root
    return None


def published_root_for_embedding(kb_dir: Path, signature: str | None) -> Path | None:
    """Find provenance for the recorded binding, even after catalog identity drift."""
    if signature is None:
        return latest_published_root(kb_dir)
    from deeptutor.services.rag.index_versioning import list_kb_versions

    for entry in list_kb_versions(kb_dir):
        root = Path(entry["storage_path"])
        if entry.get("embedding_signature") == signature and meta_is_native_published(root):
            return root
    return None


def embedding_matches(root_dir: Path, signature: EmbeddingSignature | None) -> bool:
    """Compare the published vector identity, never just its dimension."""
    meta = _read_meta(root_dir) or {}
    return signature is not None and meta.get("embedding_signature") == signature.hash()


def require_compatible_embedding(root_dir: Path, config: EmbeddingConfig) -> None:
    """Reject reads and appends when the published embedding identity differs."""
    from deeptutor.services.rag.embedding_signature import signature_from_config

    from .indexing_policy import EmbeddingMismatchError

    if not embedding_matches(root_dir, signature_from_config(config)):
        raise EmbeddingMismatchError(
            "The current embedding configuration does not match this LightRAG index. "
            "Restore the original embedding configuration or rebuild with the current embedding "
            "before querying or adding documents."
        )


def write_meta(
    root_dir: Path,
    *,
    indexing_policy: dict[str, Any] | None = None,
    embedding_config: EmbeddingConfig | None = None,
) -> None:
    """Write a flat-layout ``meta.json`` so the version lists as ready.

    Mirrors ``index_versioning.write_version_meta`` but carries a synthetic
    ``lightrag`` signature instead of an embedding hash. The embedding identity
    is stamped alongside so an externally-linked index can be checked for
    embedding compatibility at connect time (LightRAG otherwise fails retrieval
    silently on a dimension mismatch).
    """
    from deeptutor.services.rag.embedding_signature import (
        embedding_meta_fields,
        signature_from_config,
    )

    from .engine import installed_version, workspace_for

    target = Path(root_dir)
    previous = _read_meta(target) or {}
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z"
    if embedding_config is None:
        embedding_fields = embedding_meta_fields()
    else:
        signature = signature_from_config(embedding_config)
        embedding_fields = {
            "embedding_signature": signature.hash(),
            "embedding_model": signature.model,
            "embedding_dim": signature.dimension,
        }
    payload = {
        "version": target.name,
        "signature": PROVIDER,
        "provider": PROVIDER,
        "state": PUBLISHED_STATE,
        "lightrag_adapter_schema": ADAPTER_SCHEMA,
        "lightrag_package_version": installed_version(),
        "parser_bridge_schema": 1,
        "parser_inputs": _parser_inputs(target),
        "workspace": workspace_for(target),
        "layout": "flat",
        "created_at": str(previous.get("created_at") or now),
        "updated_at": now,
        "indexing_policy": indexing_policy
        or previous.get("indexing_policy")
        or {"policy": "legacy_unpinned"},
        **embedding_fields,
    }
    atomic_write_json(target / META_FILENAME, payload)


__all__ = [
    "META_FILENAME",
    "PROVIDER",
    "doc_count",
    "document_error",
    "failure_summary",
    "has_any_doc_status",
    "working_dir",
    "has_output",
    "meta_is_native_published",
    "latest_published_root",
    "read_published_policy",
    "write_meta",
]

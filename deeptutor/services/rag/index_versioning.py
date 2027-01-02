"""Flat per-embedding index versions for knowledge bases.

New layout::

    data/knowledge_bases/<kb_name>/
        raw/                         # source files (untouched)
        version-1/                   # LlamaIndex storage files live directly here
            docstore.json
            index_store.json
            default__vector_store.json
            graph_store.json
            image__vector_store.json
            meta.json                # {"version", "signature", "model", ...}
        version-2/
            ...
        metadata.json

Older layouts remain readable for backward compatibility, but all new writes
go to flat ``version-N`` directories:

* ``llamaindex_storage/`` at KB root (legacy single-store)
* ``index_versions/<signature>/llamaindex_storage`` (legacy nested versions)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

VERSION_PREFIX = "version-"
LEGACY_VERSION_DIRNAME = "index_versions"
LEGACY_STORAGE_DIRNAME = "llamaindex_storage"
META_FILENAME = "meta.json"

_VERSION_RE = re.compile(r"^version-(\d+)$")


@dataclass(frozen=True)
class EmbeddingSignature:
    """Stable identity of an embedding configuration."""

    binding: str
    model: str
    dimension: int
    base_url: str
    api_version: str
    role_semantics: str = ""
    # Recovery selection is not part of the persisted embedding identity.
    recovery_token: str | None = None

    def hash(self) -> str:
        """Short hex digest used as the stable signature."""
        fields = asdict(self)
        fields.pop("recovery_token")
        role_semantics = fields.pop("role_semantics")
        if role_semantics:
            fields["role_semantics"] = role_semantics
        canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def kb_versions_dir(kb_dir: Path) -> Path:
    """Return the legacy nested versions directory."""
    return kb_dir / LEGACY_VERSION_DIRNAME


def legacy_storage_dir(kb_dir: Path) -> Path:
    return kb_dir / LEGACY_STORAGE_DIRNAME


def _legacy_version_dir_for_signature(kb_dir: Path, sig_hash: str) -> Path:
    return kb_versions_dir(kb_dir) / sig_hash


def _legacy_storage_dir_for_signature(kb_dir: Path, sig_hash: str) -> Path:
    return _legacy_version_dir_for_signature(kb_dir, sig_hash) / LEGACY_STORAGE_DIRNAME


def _is_storage_ready(storage_dir: Path) -> bool:
    try:
        return storage_dir.is_dir() and any(
            child.name != META_FILENAME for child in storage_dir.iterdir()
        )
    except OSError:
        # An unreadable store is not ready. Probing readiness must never be
        # what takes a KB out of the catalogue.
        return False


def _read_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        # PermissionError (wrong ownership), a stale network handle, or invalid
        # JSON all mean the same thing to a caller: this version has no usable
        # metadata. ``Path.exists()`` would surface EACCES here, so open()
        # directly instead of probing first.
        logger.warning(f"Failed to read version meta {path}: {exc}")
        return None


def read_stored_version_meta(version_dir: Path) -> dict[str, Any] | None:
    """Read only persisted fields, without the catalog's computed paths and readiness."""
    return _read_json(version_dir / META_FILENAME)


def _flat_version_number(path: Path) -> int:
    match = _VERSION_RE.match(path.name)
    return int(match.group(1)) if match else 0


def _flat_version_dirs(kb_dir: Path) -> list[Path]:
    try:
        if not kb_dir.is_dir():
            return []
        children = list(kb_dir.iterdir())
    except OSError as exc:
        logger.warning(f"Failed to list index versions in {kb_dir}: {exc}")
        return []
    version_dirs: list[Path] = []
    for child in children:
        try:
            if child.is_dir() and _VERSION_RE.match(child.name):
                version_dirs.append(child)
        except OSError:
            continue
    return sorted(version_dirs, key=_flat_version_number)


def _next_flat_version_dir(kb_dir: Path) -> Path:
    existing = [_flat_version_number(path) for path in _flat_version_dirs(kb_dir)]
    return kb_dir / f"{VERSION_PREFIX}{(max(existing) if existing else 0) + 1}"


def _native_lightrag_output_ready(version_dir: Path, meta: dict[str, Any]) -> bool:
    workspace = str(meta.get("workspace") or "").strip()
    if workspace:
        workspace_path = Path(workspace)
        if workspace_path.is_absolute() or workspace_path.name != workspace:
            return False
        status_path = version_dir / workspace / "kv_store_doc_status.json"
    else:
        # Transitional/test layouts may still keep the status store flat.
        status_path = version_dir / "kv_store_doc_status.json"
    payload = _read_json(status_path)
    if not payload:
        return False
    return any(
        isinstance(row, dict)
        and (str(row.get("status") or "").lower() == "processed" or bool(row.get("chunks_list")))
        for row in payload.values()
    )


def _entry_from_flat_version(version_dir: Path) -> dict[str, Any]:
    stored_meta = read_stored_version_meta(version_dir)
    meta = dict(stored_meta or {})
    meta.setdefault("version", version_dir.name)
    meta.setdefault("signature", meta.get("signature") or version_dir.name)
    has_provider_output = _is_storage_ready(version_dir)
    # Legacy flat stores from other providers predate metadata, so their
    # established readiness rule remains output-based. A native LightRAG
    # candidate is identifiable before publication by its doc-status/ingress
    # files and must fail closed until schema-2 metadata is atomically written.
    is_unpublished_lightrag_candidate = stored_meta is None and (
        (version_dir / "kv_store_doc_status.json").exists()
        or (version_dir / "deeptutor_ingress").exists()
    )
    ready = has_provider_output and not is_unpublished_lightrag_candidate
    if (version_dir / ".building.json").exists():
        ready = ready and bool(stored_meta and stored_meta.get("state") == "published")
    if stored_meta is not None and stored_meta.get("provider") == "lightrag":
        adapter_schema = stored_meta.get("lightrag_adapter_schema")
        if adapter_schema is not None:
            ready = bool(
                adapter_schema == 2
                and stored_meta.get("state") == "published"
                and _native_lightrag_output_ready(version_dir, stored_meta)
            )
    meta["ready"] = ready
    meta["storage_path"] = str(version_dir)
    meta["version_path"] = str(version_dir)
    meta["layout"] = "flat"
    return meta


def _entry_from_legacy_nested(kb_dir: Path, version_dir: Path) -> dict[str, Any]:
    storage = version_dir / LEGACY_STORAGE_DIRNAME
    meta = read_stored_version_meta(version_dir) or {"signature": version_dir.name}
    meta.setdefault("version", version_dir.name)
    meta.setdefault("signature", version_dir.name)
    meta["ready"] = _is_storage_ready(storage)
    meta["storage_path"] = str(storage)
    meta["version_path"] = str(version_dir)
    meta["layout"] = "nested_legacy"
    meta["legacy"] = True
    # Keep the parent KB path discoverable for callers that want to migrate.
    meta["kb_path"] = str(kb_dir)
    return meta


def _entry_from_root_legacy(kb_dir: Path) -> dict[str, Any]:
    storage = legacy_storage_dir(kb_dir)
    return {
        "signature": "legacy",
        "version": "legacy",
        "ready": _is_storage_ready(storage),
        "storage_path": str(storage),
        "version_path": str(storage),
        "layout": "root_legacy",
        "legacy": True,
    }


def _sort_versions(versions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(entry: dict[str, Any]) -> tuple[str, int, int]:
        layout_priority = 2 if entry.get("layout") == "flat" else 1
        version_num = 0
        version_name = str(entry.get("version") or "")
        match = _VERSION_RE.match(version_name)
        if match:
            version_num = int(match.group(1))
        return (str(entry.get("created_at", "")), layout_priority, version_num)

    return sorted(versions, key=key, reverse=True)


def list_kb_versions(kb_dir: Path) -> list[dict[str, Any]]:
    """Return all index versions for a KB, newest first.

    New flat ``version-N`` directories are returned alongside legacy nested and
    root stores so older KBs stay queryable while new re-indexes use the simpler
    flat layout.

    A version this process cannot read (wrong ownership, a stale NFS handle) is
    skipped with a warning. One inaccessible store must not remove the whole KB
    — or every KB sharing the parent directory — from the catalogue.
    """
    versions: list[dict[str, Any]] = []

    for version_dir in _flat_version_dirs(kb_dir):
        try:
            versions.append(_entry_from_flat_version(version_dir))
        except OSError as exc:
            logger.warning(f"Skipping unreadable index version {version_dir}: {exc}")

    legacy_versions_root = kb_versions_dir(kb_dir)
    try:
        legacy_children = (
            sorted(legacy_versions_root.iterdir(), key=lambda path: path.name)
            if legacy_versions_root.is_dir()
            else []
        )
    except OSError as exc:
        logger.warning(f"Failed to list legacy index versions in {legacy_versions_root}: {exc}")
        legacy_children = []
    for child in legacy_children:
        try:
            if child.is_dir():
                versions.append(_entry_from_legacy_nested(kb_dir, child))
        except OSError as exc:
            logger.warning(f"Skipping unreadable legacy index version {child}: {exc}")

    root_legacy = legacy_storage_dir(kb_dir)
    try:
        has_root_legacy = root_legacy.is_dir() and any(root_legacy.iterdir())
    except OSError as exc:
        logger.warning(f"Failed to inspect legacy index store {root_legacy}: {exc}")
        has_root_legacy = False
    if has_root_legacy:
        versions.append(_entry_from_root_legacy(kb_dir))

    return _sort_versions(versions)


def _find_flat_version_by_signature(
    kb_dir: Path, sig_hash: str, *, ready_only: bool
) -> Optional[dict[str, Any]]:
    for entry in list_kb_versions(kb_dir):
        if entry.get("layout") != "flat":
            continue
        if entry.get("signature") != sig_hash:
            continue
        if ready_only and not entry.get("ready"):
            continue
        return entry
    return None


def _latest_ready_flat_version(kb_dir: Path) -> Optional[dict[str, Any]]:
    for entry in list_kb_versions(kb_dir):
        if entry.get("layout") == "flat" and entry.get("ready"):
            return entry
    return None


def read_version_meta(kb_dir: Path, sig_hash: str) -> Optional[dict[str, Any]]:
    """Read metadata for a matching signature from any supported layout."""
    for entry in list_kb_versions(kb_dir):
        if entry.get("signature") == sig_hash:
            return entry
    return None


def find_matching_version(kb_dir: Path, signature: EmbeddingSignature) -> Optional[dict[str, Any]]:
    """Return a ready version whose signature matches ``signature``.

    Prefer the new flat layout when both flat and legacy entries exist for the
    same signature.
    """
    target = signature.hash()
    versions = list_kb_versions(kb_dir)
    matches = [
        entry for entry in versions if entry.get("signature") == target and entry.get("ready")
    ]
    if isinstance(signature, EmbeddingSignature) and signature.recovery_token:
        matches = [
            entry
            for entry in matches
            if entry.get("inference_token") == signature.recovery_token
            and entry.get("inferred_dimension") is True
            and entry.get("provider") in (None, "", "llamaindex")
        ]
        return matches[0] if matches else None
    if not matches and isinstance(signature, EmbeddingSignature) and signature.dimension > 0:
        matches = _inferred_dimension_matches(versions, signature)
    if not matches:
        return None
    selected = next((entry for entry in matches if entry.get("layout") == "flat"), matches[0])
    if (
        isinstance(signature, EmbeddingSignature)
        and signature.dimension == 0
        and selected.get("signature") == target
    ):
        # A published append may precede the binding update. Recover only a
        # descendant of the selected zero-signature version, never another
        # historical index that happens to use the inferred width.
        descendants = [
            entry
            for entry in _inferred_dimension_matches(
                [v for v in versions if v.get("inferred_from_version") == selected.get("version")],
                signature,
            )
        ]
        if descendants:
            return descendants[0]
    return selected


def _inferred_dimension_matches(
    versions: list[dict[str, Any]], signature: EmbeddingSignature
) -> list[dict[str, Any]]:
    """Match only LlamaIndex versions whose sole identity change is dimension."""
    if signature.dimension == 0:
        # Newly published versions record whether their width was inferred.
        # This also keeps them readable if a catalog backfill did not complete.
        matches = [
            entry
            for entry in versions
            if entry.get("ready")
            and entry.get("provider") in (None, "", "llamaindex")
            and entry.get("inferred_dimension") is True
            and type(entry.get("dimension")) is int
            and entry["dimension"] > 0
            and entry.get("signature") == replace(signature, dimension=entry["dimension"]).hash()
        ]
        return matches if len({entry["dimension"] for entry in matches}) == 1 else []

    match = _verified_legacy_dimension_version(versions, signature)
    return [match] if match else []


def find_unbound_inferred_version(
    kb_dir: Path, signature: EmbeddingSignature
) -> dict[str, Any] | None:
    """Infer a version for migration only, never substitute for a bound index."""
    if signature.dimension != 0:
        return None
    matches = _inferred_dimension_matches(list_kb_versions(kb_dir), signature)
    return matches[0] if matches else None


def find_pending_inferred_version(
    kb_dir: Path, signature: EmbeddingSignature, token: Any
) -> dict[str, Any] | None:
    """Recover only the publication explicitly recorded on the KB binding."""
    if signature.dimension != 0 or not isinstance(token, str) or not token:
        return None
    candidates = _inferred_dimension_matches(
        [
            version
            for version in list_kb_versions(kb_dir)
            if version.get("inference_token") == token
        ],
        signature,
    )
    return candidates[0] if candidates else None


def verified_legacy_dimension_version(
    kb_dir: Path, signature: EmbeddingSignature
) -> dict[str, Any] | None:
    """Verify the exact legacy identity before accepting a corrected dimension."""
    return _verified_legacy_dimension_version(list_kb_versions(kb_dir), signature)


def _verified_legacy_dimension_version(
    versions: list[dict[str, Any]], signature: EmbeddingSignature
) -> dict[str, Any] | None:
    if signature.dimension <= 0:
        return None
    old_hash = replace(signature, dimension=0).hash()
    # The bound zero-signature lookup must select the exact same version.
    candidates = [
        entry for entry in versions if entry.get("signature") == old_hash and entry.get("ready")
    ]
    if not candidates:
        return None
    entry = next((v for v in candidates if v.get("layout") == "flat"), candidates[0])
    if entry.get("provider") not in (None, "", "llamaindex") or entry.get("dimension") != 0:
        return None
    storage_dir = Path(entry["storage_path"])
    try:
        if (
            not (storage_dir / "docstore.json").is_file()
            or not (storage_dir / "index_store.json").is_file()
        ):
            return None
        from .pipelines.llamaindex.vector_store import persisted_embedding_dimension

        dimension = persisted_embedding_dimension(storage_dir)
    except (ImportError, OSError):
        return None
    if dimension != signature.dimension:
        return None
    return {**entry, "dimension": dimension}


def version_dir_for_signature(kb_dir: Path, sig_hash: str) -> Path:
    """Return the existing flat version dir for a signature, or the next flat dir."""
    entry = _find_flat_version_by_signature(kb_dir, sig_hash, ready_only=False)
    if entry:
        return Path(str(entry["version_path"]))
    return _next_flat_version_dir(kb_dir)


def storage_dir_for_signature(kb_dir: Path, sig_hash: str) -> Path:
    """Return a storage dir for a signature in any supported layout.

    This helper is kept for backward-compatible imports. New write paths should
    use ``resolve_storage_dir_for_write``.
    """
    for entry in list_kb_versions(kb_dir):
        if entry.get("signature") == sig_hash:
            return Path(str(entry["storage_path"]))
    legacy = _legacy_storage_dir_for_signature(kb_dir, sig_hash)
    if legacy.exists():
        return legacy
    return version_dir_for_signature(kb_dir, sig_hash)


def write_version_meta(
    kb_dir: Path,
    signature: EmbeddingSignature,
    storage_dir: Path | None = None,
    *,
    inferred_dimension: bool = False,
    inferred_from_version: str | None = None,
    inference_token: str | None = None,
    observed_dimension: int | None = None,
) -> None:
    """Persist metadata next to the LlamaIndex store."""
    target = storage_dir or resolve_storage_dir_for_write(kb_dir, signature)
    target.mkdir(parents=True, exist_ok=True)
    fields = asdict(signature)
    fields.pop("recovery_token")
    payload: dict[str, Any] = {
        "version": target.name,
        "signature": signature.hash(),
        **fields,
        "layout": "flat" if target.parent == kb_dir else "nested_legacy",
        "created_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
    }
    from deeptutor.services.file_io import atomic_write_json

    if observed_dimension is not None:
        payload["observed_dimension"] = observed_dimension
    if inferred_dimension:
        payload["inferred_dimension"] = True
        if inferred_from_version is not None:
            payload["inferred_from_version"] = inferred_from_version
        if inference_token is not None:
            payload["inference_token"] = inference_token
    if (target / ".building.json").exists():
        payload.update(provider="llamaindex", state="published", readiness_verified=True)
    atomic_write_json(target / META_FILENAME, payload)


def resolve_storage_dir_for_read(
    kb_dir: Path, signature: Optional[EmbeddingSignature]
) -> Optional[Path]:
    """Return the storage dir to read for the active embedding signature."""
    if signature is not None:
        match = find_matching_version(kb_dir, signature)
        if match:
            return Path(str(match["storage_path"]))
        if isinstance(signature, EmbeddingSignature) and signature.recovery_token:
            return None
    else:
        latest_flat = _latest_ready_flat_version(kb_dir)
        if latest_flat:
            return Path(str(latest_flat["storage_path"]))

    root_legacy = legacy_storage_dir(kb_dir)
    if _is_storage_ready(root_legacy):
        return root_legacy

    return None


def resolve_storage_dir_for_write(kb_dir: Path, signature: Optional[EmbeddingSignature]) -> Path:
    """Return the flat storage dir to write for the active embedding signature.

    Existing flat versions are reused. Legacy nested/root stores are never used
    for new writes so re-indexing naturally converges KBs onto the flat layout.
    """
    if signature is None:
        target = _next_flat_version_dir(kb_dir)
    else:
        entry = _find_flat_version_by_signature(kb_dir, signature.hash(), ready_only=False)
        target = Path(str(entry["storage_path"])) if entry else _next_flat_version_dir(kb_dir)
    target.mkdir(parents=True, exist_ok=True)
    return target


def resolve_storage_dir_for_rebuild(
    kb_dir: Path, signature: Optional[EmbeddingSignature], *, publication_guard: bool = False
) -> Path:
    """Return a fresh flat storage dir for a full index rebuild.

    Incremental writes reuse a matching flat version, but a full rebuild should
    not overwrite the last matching version until the new index has been
    persisted successfully. Keeping the old version in place lets a failed
    rebuild remain diagnosable and avoids stale vector-store files.
    """
    _ = signature
    kb_dir.mkdir(parents=True, exist_ok=True)
    while True:
        target = _next_flat_version_dir(kb_dir)
        try:
            target.mkdir()
            break
        except FileExistsError:
            continue
    from deeptutor.services.file_io import atomic_write_json

    if publication_guard:
        atomic_write_json(target / ".building.json", {"state": "building"})
    return target

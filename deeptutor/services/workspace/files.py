"""Write-side workspace file operations behind an explicit user grant.

Reads are free (``list_entries_page`` already exists); this module adds the
managed write path used by the workspace file manager: create folder, upload,
rename/move, soft delete and restore. It never widens the existing confinement
— every operation re-validates the path against the workspace root, refuses
DeepTutor's own state, and only runs after ``file_grants.require_file_grant``
accepted the workspace.

Protected surface (refused everywhere, reads included):

* ``.deeptutor`` — the workspace's private database tree: session store,
  learning progress, caches. A delete here is data loss, not file management.
* ``*.db`` / ``*.sqlite*`` files — SQLite databases live both inside
  ``.deeptutor`` and at legacy locations; extension matching keeps the rule
  simple and auditable.
* ``skills`` — workspace-scoped skill definitions are executable content.

Soft delete moves entries into ``.deeptutor/trash/<timestamp>/`` preserving
their relative path, so a mistaken delete is reversible without backup tooling.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import shutil
import time
from typing import Any

from deeptutor.services.workspace import file_grants
from deeptutor.services.workspace.models import WorkspaceBinding, WorkspaceError
from deeptutor.services.workspace.service import ContentWorkspaceService

_INTERNAL_DIR = ".deeptutor"
_TRASH_DIR = "trash"
_PROTECTED_DIRS = frozenset({_INTERNAL_DIR, "skills"})
_PROTECTED_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".db-journal", ".sqlite-wal", ".sqlite-shm")
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_MAX_NAME_LENGTH = 255
_MAX_TRASH_KEEP = 30


class FileManagerError(WorkspaceError):
    """User-facing file-manager failure (bad name, protected path, …)."""


@dataclass(frozen=True)
class _Entry:
    path: str
    name: str
    kind: str
    size_bytes: int | None
    modified_at: float


def _guard_name(name: str) -> str:
    cleaned = str(name or "").strip()
    if not cleaned:
        raise FileManagerError("A name is required.")
    if len(cleaned) > _MAX_NAME_LENGTH:
        raise FileManagerError("The name is too long (max 255 characters).")
    if "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise FileManagerError("The name cannot contain path separators.")
    if cleaned in {".", ".."}:
        raise FileManagerError("The name is reserved.")
    if cleaned.startswith(".dt-"):
        raise FileManagerError("This name is reserved for DeepTutor.")
    return cleaned


def _protected_parts(parts: tuple[str, ...]) -> bool:
    for index, part in enumerate(parts):
        if (
            part in _PROTECTED_DIRS
            or part == _TRASH_DIR
            and parts[: index + 1] == (_INTERNAL_DIR, _TRASH_DIR)
        ):
            return True
    return False


def _protected_file(name: str) -> bool:
    lowered = name.lower()
    return lowered.endswith(_PROTECTED_SUFFIXES)


def _assert_editable(
    service: ContentWorkspaceService, binding: WorkspaceBinding, relative: str
) -> Path:
    """Resolve a relative path for writing, refusing protected entries."""
    from deeptutor.services.workspace.service import _normalise_relative

    try:
        normalised = _normalise_relative(relative)
    except WorkspaceError as exc:
        raise FileManagerError(str(exc)) from exc
    parts = tuple(PurePosixPath(normalised).parts)
    if _protected_parts(parts):
        raise FileManagerError("DeepTutor's internal workspace files cannot be managed here.")
    for part in parts:
        _guard_name(part)
    if parts and _protected_file(parts[-1]):
        raise FileManagerError("Database files cannot be managed in the file manager.")
    candidate = (binding.root / Path(*parts)).resolve()
    try:
        candidate.relative_to(binding.root)
    except ValueError as exc:
        raise FileManagerError("The path leaves the selected workspace.") from exc
    return candidate


def _trash_root(service: ContentWorkspaceService, binding: WorkspaceBinding) -> Path:
    root = binding.root / _INTERNAL_DIR / _TRASH_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def _prune_trash(binding: WorkspaceBinding) -> None:
    """Keep only the newest ``_MAX_TRASH_KEEP`` trash batches."""
    trash = binding.root / _INTERNAL_DIR / _TRASH_DIR
    if not trash.is_dir():
        return
    batches = sorted(
        (entry for entry in trash.iterdir() if entry.is_dir() and not entry.is_symlink()),
        key=lambda entry: entry.name,
    )
    for stale in batches[:-_MAX_TRASH_KEEP]:
        shutil.rmtree(stale, ignore_errors=True)


def list_managed_entries(
    service: ContentWorkspaceService, binding: WorkspaceBinding, path: str = "."
) -> dict[str, Any]:
    """Directory listing for the manager: bounded, protected entries hidden."""
    from deeptutor.services.workspace.service import _normalise_relative

    target = "." if path in {"", "."} else _normalise_relative(path)
    page = service.list_entries_page(binding, target, depth=1, limit=1000)
    rows = []
    for row in page["entries"]:
        parts = tuple(PurePosixPath(row["path"]).parts)
        if _protected_parts(parts):
            continue
        if row["kind"] == "file" and _protected_file(row["name"]):
            continue
        rows.append(row)
    rows.sort(key=lambda row: (row["kind"] != "directory", row["name"].casefold()))
    return {
        "path": "." if target == "." else target,
        "entries": rows,
        "truncated": bool(page.get("truncated")),
    }


def create_folder(
    service: ContentWorkspaceService,
    binding: WorkspaceBinding,
    path: str,
) -> dict[str, Any]:
    """Create one folder (parents allowed) inside the workspace."""
    file_grants.require_file_grant(binding.workspace_id)
    candidate = _assert_editable(service, binding, path)
    if candidate.exists():
        raise FileManagerError("An entry with this name already exists.")
    try:
        candidate.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        raise FileManagerError(f"The folder could not be created: {exc}") from exc
    return {
        "path": service.relative_path(binding, candidate),
        "name": candidate.name,
        "kind": "directory",
    }


def save_upload(
    service: ContentWorkspaceService,
    binding: WorkspaceBinding,
    directory: str,
    filename: str,
    payload: bytes,
) -> dict[str, Any]:
    """Write one uploaded file into ``directory`` with size and name guards."""
    file_grants.require_file_grant(binding.workspace_id)
    if len(payload) > _MAX_UPLOAD_BYTES:
        raise FileManagerError("The file exceeds the 50 MB upload limit.")
    name = _guard_name(filename)
    if _protected_file(name):
        raise FileManagerError("This file type cannot be uploaded to the workspace.")
    target_dir = _assert_editable(
        service, binding, directory if directory not in {"", "."} else "."
    )
    if not target_dir.is_dir():
        raise FileManagerError("The target folder does not exist.")
    target = (target_dir / name).resolve()
    try:
        target.relative_to(binding.root)
    except ValueError as exc:
        raise FileManagerError("The upload path leaves the workspace.") from exc
    # Uploads overwrite same-named files, matching every desktop file manager;
    # the UI confirms before the request is sent.
    try:
        target.write_bytes(payload)
    except OSError as exc:
        raise FileManagerError(f"The file could not be saved: {exc}") from exc
    stat = target.stat()
    return {
        "path": service.relative_path(binding, target),
        "name": target.name,
        "kind": "file",
        "size_bytes": stat.st_size,
        "modified_at": stat.st_mtime,
    }


def rename_entry(
    service: ContentWorkspaceService,
    binding: WorkspaceBinding,
    path: str,
    new_name: str,
) -> dict[str, Any]:
    """Rename one entry in place (same directory only)."""
    file_grants.require_file_grant(binding.workspace_id)
    source = _assert_editable(service, binding, path)
    if not source.exists():
        raise FileManagerError("The entry no longer exists.")
    name = _guard_name(new_name)
    if _protected_file(name):
        raise FileManagerError("This file type cannot be managed in the file manager.")
    target = (source.parent / name).resolve()
    try:
        target.relative_to(binding.root)
    except ValueError as exc:
        raise FileManagerError("The new name leaves the workspace.") from exc
    if target == source:
        return {
            "path": service.relative_path(binding, source),
            "name": source.name,
            "kind": "directory" if source.is_dir() else "file",
        }
    if target.exists():
        raise FileManagerError("An entry with this name already exists.")
    try:
        source.rename(target)
    except OSError as exc:
        raise FileManagerError(f"The entry could not be renamed: {exc}") from exc
    return {
        "path": service.relative_path(binding, target),
        "name": target.name,
        "kind": "directory" if target.is_dir() else "file",
    }


def trash_entry(
    service: ContentWorkspaceService, binding: WorkspaceBinding, path: str
) -> dict[str, Any]:
    """Soft delete: move the entry under ``.deeptutor/trash/``."""
    file_grants.require_file_grant(binding.workspace_id)
    source = _assert_editable(service, binding, path)
    if not source.exists() and not source.is_symlink():
        raise FileManagerError("The entry no longer exists.")
    batch = time.strftime("%Y%m%d-%H%M%S")
    destination_dir = _trash_root(service, binding) / batch
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / source.name
    counter = 1
    while destination.exists():
        destination = destination_dir / f"{source.name}.{counter}"
        counter += 1
    try:
        shutil.move(str(source), str(destination))
    except OSError as exc:
        raise FileManagerError(f"The entry could not be moved to trash: {exc}") from exc
    _prune_trash(binding)
    return {
        "path": service.relative_path(binding, source) if source.exists() else path,
        "trashed": True,
        "trash_path": service.relative_path(binding, destination),
        "batch": batch,
    }


def list_trash(service: ContentWorkspaceService, binding: WorkspaceBinding) -> dict[str, Any]:
    """List restorable trash batches, newest first."""
    trash = _trash_root(service, binding)
    batches: list[dict[str, Any]] = []
    for entry in sorted(trash.iterdir(), key=lambda item: item.name, reverse=True):
        if not entry.is_dir() or entry.is_symlink():
            continue
        items = []
        for child in sorted(entry.iterdir(), key=lambda item: item.name):
            items.append(
                {
                    "name": child.name,
                    "kind": "directory" if child.is_dir() else "file",
                    "size_bytes": None if child.is_dir() else child.stat().st_size,
                    "original": _strip_collision_suffix(child.name),
                }
            )
        batches.append({"batch": entry.name, "items": items})
    return {"batches": batches}


def _strip_collision_suffix(name: str) -> str:
    if "." not in name:
        return name
    stem, _, suffix = name.rpartition(".")
    return stem if suffix.isdigit() else name


def restore_entry(
    service: ContentWorkspaceService,
    binding: WorkspaceBinding,
    batch: str,
    name: str,
    destination: str = ".",
) -> dict[str, Any]:
    """Restore one trashed entry back into the workspace."""
    file_grants.require_file_grant(binding.workspace_id)
    batch_name = str(batch or "").strip()
    if not batch_name or any(ch in batch_name for ch in {"/", "\\", ".."}):
        raise FileManagerError("The trash batch is invalid.")
    entry_name = _guard_name(name)
    trash_root = _trash_root(service, binding)
    source = (trash_root / batch_name / entry_name).resolve()
    try:
        source.relative_to(trash_root)
    except ValueError as exc:
        raise FileManagerError("The trash entry is invalid.") from exc
    if not source.exists():
        raise FileManagerError("The trashed entry no longer exists.")
    target_dir = _assert_editable(
        service, binding, destination if destination not in {"", "."} else "."
    )
    if not target_dir.is_dir():
        raise FileManagerError("The restore folder does not exist.")
    target = (target_dir / entry_name).resolve()
    counter = 1
    while target.exists():
        stem = entry_name
        target = (target_dir / f"{stem}.{counter}").resolve()
        counter += 1
    try:
        shutil.move(str(source), str(target))
    except OSError as exc:
        raise FileManagerError(f"The entry could not be restored: {exc}") from exc
    return {
        "path": service.relative_path(binding, target),
        "name": target.name,
        "kind": "directory" if target.is_dir() else "file",
    }


def read_managed_text(
    service: ContentWorkspaceService, binding: WorkspaceBinding, path: str
) -> dict[str, Any]:
    """Read a small text file for inline preview (managed paths only)."""
    from deeptutor.services.workspace.service import _normalise_relative

    normalised = _normalise_relative(path)
    parts = tuple(PurePosixPath(normalised).parts)
    if _protected_parts(parts):
        raise FileManagerError("DeepTutor's internal workspace files cannot be read here.")
    result = service.read_text(binding, normalised, offset=0, limit=2000)
    return result


__all__ = [
    "FileManagerError",
    "create_folder",
    "list_managed_entries",
    "list_trash",
    "read_managed_text",
    "rename_entry",
    "restore_entry",
    "save_upload",
    "trash_entry",
]

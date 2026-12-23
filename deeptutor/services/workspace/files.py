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
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import time
from typing import Any
import uuid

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

#: Public alias so the router can reject an oversize body before buffering it.
MAX_UPLOAD_BYTES = _MAX_UPLOAD_BYTES


class FileManagerError(WorkspaceError):
    """User-facing file-manager failure (bad name, protected path, …)."""


class UploadConflictError(FileManagerError):
    """An upload would replace an existing file."""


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


def count_managed_files(root: Path) -> int:
    """Count regular user files without following links or scanning private stores."""
    pending = [root]
    count = 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_symlink() or entry.name in _PROTECTED_DIRS:
                    continue
                if entry.is_dir(follow_symlinks=False):
                    child = Path(entry.path)
                    if child.resolve() == child:  # Skip Windows junctions too.
                        pending.append(child)
                elif entry.is_file(follow_symlinks=False) and not _protected_file(entry.name):
                    count += 1
    return count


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


def _resolve_target_dir(
    service: ContentWorkspaceService, binding: WorkspaceBinding, directory: str
) -> Path:
    """Resolve a destination directory, treating ``""``/``"."`` as the root.

    ``_normalise_relative`` rejects ``"."`` because a workspace-relative file
    path may never be empty. A *destination directory*, however, is legitimately
    the workspace root — the file manager's default upload target and the trash
    restore default. Resolving it through ``_normalise_relative`` made both
    operations fail with "cannot leave the workspace" (400) on the root.

    The root bypasses only the relative-path normalisation; the protected-dir
    check still applies, so a write can never land inside ``.deeptutor``.
    """
    raw = str(directory or "").strip()
    if raw in {"", "."}:
        return binding.root
    return _assert_editable(service, binding, raw)


def save_upload(
    service: ContentWorkspaceService,
    binding: WorkspaceBinding,
    directory: str,
    filename: str,
    payload: bytes,
    *,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Write one uploaded file into ``directory`` with size and name guards."""
    file_grants.require_file_grant(binding.workspace_id)
    if len(payload) > _MAX_UPLOAD_BYTES:
        raise FileManagerError("The file exceeds the 50 MB upload limit.")
    name = _guard_name(filename)
    if _protected_file(name):
        raise FileManagerError("This file type cannot be uploaded to the workspace.")
    target_dir = _resolve_target_dir(service, binding, directory)
    if not target_dir.is_dir():
        raise FileManagerError("The target folder does not exist.")
    target = (target_dir / name).resolve()
    try:
        target.relative_to(binding.root)
    except ValueError as exc:
        raise FileManagerError("The upload path leaves the workspace.") from exc
    try:
        if overwrite:
            target.write_bytes(payload)
        else:
            # Exclusive creation catches conflicts even if the browser's listing is stale.
            handle = target.open("xb")
            try:
                with handle:
                    handle.write(payload)
            except OSError:
                target.unlink(missing_ok=True)
                raise
    except FileExistsError as exc:
        if not overwrite and target.is_file():
            raise UploadConflictError("An entry with this name already exists.") from exc
        raise FileManagerError("An entry with this name already exists.") from exc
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


def _slot_manifest(batch_dir: Path) -> dict[str, dict[str, Any]]:
    """Read the batch's ``manifest.json`` (entry slot -> original metadata)."""
    path = batch_dir / "manifest.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}
    entries = raw.get("entries") if isinstance(raw, dict) else None
    return {str(k): v for k, v in (entries or {}).items() if isinstance(v, dict)}


def _write_slot_manifest(batch_dir: Path, manifest: dict[str, dict[str, Any]]) -> None:
    (batch_dir / "manifest.json").write_text(
        json.dumps({"entries": manifest}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def trash_entry(
    service: ContentWorkspaceService, binding: WorkspaceBinding, path: str
) -> dict[str, Any]:
    """Soft delete: move one entry into ``.deeptutor/trash/<batch>/``.

    Each delete gets its own slot directory, so deleting a folder keeps the
    folder intact instead of scattering its children into sibling rows. The
    slot records the original workspace-relative path, which is what restore
    uses to put the entry back — including recreating a missing parent.

    Symlinks move as links and are never followed: resolving one first would
    trash the target it points at.
    """
    file_grants.require_file_grant(binding.workspace_id)
    from deeptutor.services.workspace.service import _normalise_relative

    normalised = _normalise_relative(path)
    parts = tuple(PurePosixPath(normalised).parts)
    if _protected_parts(parts):
        raise FileManagerError("DeepTutor's internal workspace files cannot be managed here.")
    for part in parts:
        _guard_name(part)
    if _protected_file(parts[-1]):
        raise FileManagerError("Database files cannot be managed in the file manager.")
    source = binding.root / Path(*parts)
    try:
        source.relative_to(binding.root)
    except ValueError as exc:
        raise FileManagerError("The path leaves the selected workspace.") from exc
    if not source.exists() and not source.is_symlink():
        raise FileManagerError("The entry no longer exists.")

    batch = time.strftime("%Y%m%d-%H%M%S")
    batch_dir = _trash_root(service, binding) / batch
    batch_dir.mkdir(parents=True, exist_ok=True)
    manifest = _slot_manifest(batch_dir)
    slot = uuid.uuid4().hex[:12]
    slot_dir = batch_dir / "entries" / slot
    slot_dir.mkdir(parents=True, exist_ok=True)
    destination = slot_dir / parts[-1]
    try:
        shutil.move(str(source), str(destination))
    except OSError as exc:
        raise FileManagerError(f"The entry could not be moved to trash: {exc}") from exc

    manifest[slot] = {
        "original": normalised,
        "name": parts[-1],
        "kind": "directory" if destination.is_dir() else "file",
    }
    _write_slot_manifest(batch_dir, manifest)
    _prune_trash(binding)
    return {
        "path": normalised,
        "trashed": True,
        "trash_path": f".deeptutor/trash/{batch}/entries/{slot}/{parts[-1]}",
        "batch": batch,
        "slot": slot,
    }


def list_trash(service: ContentWorkspaceService, binding: WorkspaceBinding) -> dict[str, Any]:
    """List restorable trash batches, newest first.

    One row per delete operation. A trashed folder appears as a single
    restorable entry, not as its scattered children.
    """
    trash = _trash_root(service, binding)
    batches: list[dict[str, Any]] = []
    for entry in sorted(trash.iterdir(), key=lambda item: item.name, reverse=True):
        if not entry.is_dir() or entry.is_symlink():
            continue
        manifest = _slot_manifest(entry)
        items: list[dict[str, Any]] = []
        entries_dir = entry / "entries"
        for slot, meta in sorted(manifest.items()):
            slot_dir = entries_dir / slot
            name = str(meta.get("name") or "")
            original = str(meta.get("original") or name)
            if not slot_dir.is_dir() or not name:
                continue
            target = slot_dir / name
            if not target.exists() and not target.is_symlink():
                continue
            is_dir = target.is_dir()
            items.append(
                {
                    "slot": slot,
                    "name": name,
                    "original": original,
                    "kind": "directory" if is_dir else "file",
                    "size_bytes": None if is_dir else target.stat().st_size,
                }
            )
        if items:
            batches.append({"batch": entry.name, "items": items})
    return {"batches": batches}


def restore_entry(
    service: ContentWorkspaceService,
    binding: WorkspaceBinding,
    batch: str,
    slot: str,
    destination: str = "",
) -> dict[str, Any]:
    """Restore one trashed entry.

    ``destination`` re-targets the restore; left empty, the entry returns to the
    exact folder it was deleted from. A parent folder removed by the same delete
    is recreated — otherwise restoring a file out of a trashed folder would fail
    because the folder no longer exists.
    """
    file_grants.require_file_grant(binding.workspace_id)
    batch_name = str(batch or "").strip()
    if not batch_name or any(ch in batch_name for ch in {"/", "\\", ".."}):
        raise FileManagerError("The trash batch is invalid.")
    slot_name = str(slot or "").strip()
    if not slot_name or any(ch in slot_name for ch in {"/", "\\", ".."}):
        raise FileManagerError("The trash entry is invalid.")

    batch_dir = (_trash_root(service, binding) / batch_name).resolve()
    try:
        batch_dir.relative_to(_trash_root(service, binding).resolve())
    except ValueError as exc:
        raise FileManagerError("The trash entry is invalid.") from exc
    manifest = _slot_manifest(batch_dir)
    meta = manifest.get(slot_name)
    if not meta:
        raise FileManagerError("The trashed entry no longer exists.")
    name = _guard_name(str(meta.get("name") or ""))
    original = str(meta.get("original") or name)
    candidate = (batch_dir / "entries" / slot_name / name).resolve()
    try:
        candidate.relative_to(batch_dir)
    except ValueError as exc:
        raise FileManagerError("The trash entry is invalid.") from exc
    if not candidate.exists() and not candidate.is_symlink():
        raise FileManagerError("The trashed entry no longer exists.")

    # Restore under the recorded name verbatim. The slot is a UUID, so the
    # trash never needs collision suffixes any more — and stripping a trailing
    # ``.N`` would corrupt a file legitimately named ``report.1`` or ``v1.10``.
    restore_name = name
    if destination:
        target_dir = _resolve_target_dir(service, binding, destination)
        if not target_dir.is_dir():
            raise FileManagerError("The restore folder does not exist.")
    else:
        parent_rel = PurePosixPath(original).parent.as_posix()
        if parent_rel in {"", "."}:
            target_dir = binding.root
        else:
            # Recreate parents removed by the same delete (trashing a folder
            # takes its children's directories with it).
            rebuilt = binding.root / Path(*PurePosixPath(parent_rel).parts)
            try:
                rebuilt.relative_to(binding.root)
            except ValueError as exc:
                raise FileManagerError("The restore path leaves the workspace.") from exc
            if _protected_parts(tuple(PurePosixPath(parent_rel).parts)):
                raise FileManagerError(
                    "DeepTutor's internal workspace files cannot be restored here."
                )
            rebuilt.mkdir(parents=True, exist_ok=True)
            target_dir = rebuilt

    target = (target_dir / restore_name).resolve()
    try:
        target.relative_to(binding.root)
    except ValueError as exc:
        raise FileManagerError("The restore path leaves the workspace.") from exc
    counter = 1
    while target.exists():
        target = (target_dir / f"{restore_name}.{counter}").resolve()
        counter += 1
    try:
        shutil.move(str(candidate), str(target))
    except OSError as exc:
        raise FileManagerError(f"The entry could not be restored: {exc}") from exc

    manifest.pop(slot_name, None)
    _write_slot_manifest(batch_dir, manifest)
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
    # The listing hides ``.db``/``.sqlite`` files, and writes refuse them; the
    # preview must match or a caller could read a database through it.
    if parts and _protected_file(parts[-1]):
        raise FileManagerError("Database files cannot be read in the file manager.")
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

"""
Knowledge Base API Router
=========================

Handles knowledge base CRUD operations, file uploads, and initialization.
"""

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import errno
import json
import logging
import mimetypes
import os
from pathlib import Path
import shutil
import sys
import tempfile
import traceback
from typing import TYPE_CHECKING, Annotated, Any, Literal
import unicodedata
from uuid import uuid4

if TYPE_CHECKING:
    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import IndexingPolicySnapshot

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from deeptutor.api.routers.auth import require_admin
from deeptutor.api.utils.http_headers import inline_file_sandbox_headers
from deeptutor.api.utils.progress_broadcaster import ProgressBroadcaster
from deeptutor.api.utils.task_id_manager import TaskIDManager
from deeptutor.api.utils.task_log_stream import capture_task_logs, get_task_stream_manager
from deeptutor.core.errors import AccessError
from deeptutor.knowledge.add_documents import (
    DocumentAdder,
    hashes_for_indexed_files,
    relocate_raw_document_metadata,
    remove_raw_document,
)
from deeptutor.knowledge.initializer import KnowledgeBaseInitializer
from deeptutor.knowledge.kb_types import IMA_KB_TYPE, is_connected_kb, supports_local_raw_files
from deeptutor.knowledge.linked_folders import (
    LinkedFolderUnavailableError,
    find_folder_changes,
    kb_append_parser,
    parser_upload_extensions,
    run_scan,
    scan_link_target,
)
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.metadata_lock import edit_metadata
from deeptutor.knowledge.naming import validate_knowledge_base_name
from deeptutor.knowledge.progress_tracker import ProgressStage, ProgressTracker
from deeptutor.knowledge.staging import (
    BASENAME_KEYED_PROVIDERS,
    stage_source,
)
from deeptutor.knowledge.staging import (
    raw_staging_lock as _kb_upload_lock,
)
from deeptutor.logging import PROCESS_LOG_PRIVATE_ATTR
from deeptutor.multi_user.context import (
    get_current_user,
    get_current_user_or_none,
    reset_current_user,
    set_current_user,
)
from deeptutor.multi_user.knowledge_access import (
    assert_writable,
    current_kb_base_dir,
    current_kb_manager,
    manager_for_resource,
    resolve_kb,
)
from deeptutor.multi_user.knowledge_access import (
    list_visible_knowledge_bases as list_visible_kb_access,
)
from deeptutor.services.config import PROJECT_ROOT, load_config_with_main
from deeptutor.services.config.kb_catalog import KnowledgeBaseCatalogError
from deeptutor.services.rag.factory import (
    DEFAULT_PROVIDER,
    GRAPHRAG_PROVIDER,
    LIGHTRAG_PROVIDER,
    PAGEINDEX_OSS_PROVIDER,
    PAGEINDEX_PROVIDER,
    normalize_provider_name,
    provider_uses_embedding_versions,
)
from deeptutor.services.rag.linked_kb import (
    LINKABLE_PROVIDERS,
    assert_path_allowed,
    probe_linked_folder,
)
from deeptutor.services.rag.pipelines.ima.client import (
    MAX_PAGE_LIMIT,
    ImaAPIError,
    ImaAuthError,
    ImaClient,
    ImaRateLimitError,
)
from deeptutor.services.rag.pipelines.ima.config import (
    ImaConfig,
    ImaCredentials,
    ImaNotConfiguredError,
    get_account_credentials,
    resolve_kb_config,
)
from deeptutor.services.rag.visual_assets import VisualAssetStore
from deeptutor.services.web_source.scheduler import get_web_source_sync_scheduler
from deeptutor.services.workspace.knowledge import workspace_id_for_kb_base_dir
from deeptutor.services.workspace.models import WorkspaceError
from deeptutor.utils.document_extractor import (
    MAX_EXTRACTED_CHARS_PER_DOC,
    DocumentExtractionError,
    extract_text_from_path,
    extract_text_from_path_isolated,
)
from deeptutor.utils.document_validator import DocumentValidator
from deeptutor.utils.error_utils import format_exception_message
from deeptutor.utils.file_types import FileTypeRouter

# Initialize logger with config
config = load_config_with_main("main.yaml", PROJECT_ROOT)
log_dir = config.get("paths", {}).get("user_log_dir") or config.get("logging", {}).get("log_dir")
logger = logging.getLogger(__name__)

router = APIRouter()
ws_router = APIRouter()

_DEFAULT_EXTRACT_TEXT_FROM_PATH = extract_text_from_path

# Constants for byte conversions
BYTES_PER_GB = 1024**3
BYTES_PER_MB = 1024**2


def format_bytes_human_readable(size_bytes: int) -> str:
    """Format bytes into human-readable string (GB, MB, or bytes)."""
    if size_bytes >= BYTES_PER_GB:
        return f"{size_bytes / BYTES_PER_GB:.1f} GB"
    elif size_bytes >= BYTES_PER_MB:
        return f"{size_bytes / BYTES_PER_MB:.1f} MB"
    else:
        return f"{size_bytes} bytes"


_kb_base_dir = PROJECT_ROOT / "data" / "knowledge_bases"
DEFAULT_KB_ALIASES = {"", "default", "current", "selected", "默认", "默认知识库", "当前知识库"}

# Lazy initialization
kb_manager = None


def get_kb_manager():
    """Get KnowledgeBaseManager instance (lazy init)"""
    if kb_manager is not None:
        return kb_manager
    return current_kb_manager()


@contextmanager
def _connected_kb_registration(name: str):
    """Register a connected KB in the workspace viewing the library."""
    from contextlib import nullcontext

    from deeptutor.services.workspace.context import current_workspace_id, workspace_context
    from deeptutor.services.workspace.knowledge import (
        canonical_kb_id,
        library_request,
        library_viewer,
        qualified_kb_id,
    )
    from deeptutor.services.workspace.models import WorkspaceError

    viewer = library_viewer.get() if library_request.get() else None
    try:
        with workspace_context(viewer) if viewer is not None else nullcontext() as scope:
            if scope is not None and scope.archived:
                raise WorkspaceError(
                    "Restore the storage workspace before creating a knowledge base."
                )
            token = library_request.set(False) if viewer is not None else None
            try:
                workspace_id = "" if library_request.get() else current_workspace_id()
                resource_id = qualified_kb_id(validate_knowledge_base_name(name), workspace_id)
                if canonical_kb_id(resource_id) != resource_id:
                    raise WorkspaceError("This knowledge base ID is reserved by an earlier move.")
                yield get_kb_manager(), resource_id
            finally:
                if token is not None:
                    library_request.reset(token)
    except WorkspaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _overridden_kb_manager() -> KnowledgeBaseManager | None:
    """Return the legacy/test manager when the route-level getter is patched.

    Production multi-user access control goes through ``assert_writable`` and
    ``resolve_kb``. Older tests and single-module integrations patch
    ``get_kb_manager`` directly, so we keep that seam without weakening the
    normal write guard.
    """
    manager = get_kb_manager()
    if kb_manager is not None or manager is not current_kb_manager():
        return manager
    return None


def _current_kb_base_dir() -> Path:
    manager = _overridden_kb_manager()
    if manager is not None:
        return Path(manager.base_dir)
    return current_kb_base_dir()


def _writable_kb(kb_name: str) -> tuple[KnowledgeBaseManager, str, Path]:
    manager = _overridden_kb_manager()
    if manager is not None:
        resolved_name = _resolve_registered_kb_name(manager, kb_name)
        return manager, resolved_name, Path(manager.base_dir)
    resource = assert_writable(kb_name)
    return manager_for_resource(resource), resource.name, resource.base_dir


class KnowledgeBaseInfo(BaseModel):
    id: str | None = None
    name: str
    is_default: bool
    statistics: dict
    metadata: dict | None = None
    path: str | None = None
    status: str | None = None
    progress: dict | None = None
    source: str | None = None
    assigned: bool = False
    read_only: bool = False
    provenance_label: str | None = None
    available: bool = True


class LinkFolderRequest(BaseModel):
    """Request model for linking a local folder to a KB."""

    folder_path: str


class LinkedFolderInfo(BaseModel):
    """Response model for linked folder information."""

    id: str
    path: str
    added_at: str
    file_count: int
    last_sync: str | None = None


class SyncFolderResponse(BaseModel):
    """Response model for a linked-folder sync request."""

    message: str
    folder_path: str | None = None
    files: list[str]
    new_files: int
    modified_files: int
    file_count: int
    task_id: str | None


class SupportedFileTypesInfo(BaseModel):
    """Upload constraints exposed to the web client."""

    extensions: list[str]
    accept: str
    max_file_size_bytes: int
    allow_any_extension: bool = False
    # Set when these are the formats of a KB's own parser, not the global one.
    parse_engine: str | None = None
    # Create and append expand these containers before indexing their members.
    archive_extensions: list[str] = Field(default_factory=list)


from deeptutor.services.config.lightrag_roles import (
    LightRagIndexingSelection,
    LightRagRoleModels,
)


class IndexingLLMSelectionRequest(BaseModel):
    """Secret-free catalog identity for an empty LightRAG knowledge base."""

    profile_id: str = Field(min_length=1)
    model_id: str = Field(min_length=1)
    reasoning_effort: str | None = None


IMAGE_ACCEPT_MIME_TYPES = {
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".webp": "image/webp",
}


def _build_unique_task_id(task_type: str, task_key_prefix: str) -> str:
    task_manager = TaskIDManager.get_instance()
    task_key = f"{task_key_prefix}_{datetime.now().isoformat()}_{uuid4().hex[:8]}"
    return task_manager.generate_task_id(task_type, task_key)


async def _claim_kb_worker(base_dir: Path, kb_name: str):
    from deeptutor.services.web_source.ownership import SyncBusyError, SyncOwnership

    try:
        return await SyncOwnership(base_dir / kb_name).acquire()
    except SyncBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _run_owned_worker(lease, worker, **kwargs):
    try:
        await worker(**kwargs)
    finally:
        lease.close()


def _mark_kb_queued_for_processing(
    manager: KnowledgeBaseManager,
    kb_name: str,
    task_id: str,
    message: str,
    *,
    status: str = "processing",
) -> None:
    """Flip an existing KB to a live processing status before its background task is dispatched.

    ``run_upload_processing_task`` only writes status once it starts running;
    without this pre-dispatch update the KB keeps reporting ``ready`` between
    the accepted upload/sync response and the task's first progress write.
    Mirrors the pre-dispatch update ``create_knowledge_base`` already does.
    ``stage`` must be a member of the frontend's ``LIVE_PROGRESS_STAGES`` set
    (web/lib/knowledge-helpers.ts).
    """
    from contextlib import nullcontext

    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import IndexingPolicyError
    from deeptutor.services.rag.pipelines.lightrag.write_lock import write_ownership

    entry = manager.config.get("knowledge_bases", {}).get(kb_name) or {}
    ownership = (
        write_ownership(Path(manager.base_dir) / kb_name)
        if entry.get("rag_provider") == LIGHTRAG_PROVIDER
        else nullcontext()
    )
    try:
        with ownership:
            manager.update_kb_status(
                name=kb_name,
                status=status,
                progress={
                    "stage": "starting",
                    "message": message,
                    "percent": 0,
                    "task_id": task_id,
                    "timestamp": datetime.now().isoformat(),
                },
            )
    except IndexingPolicyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@dataclass
class UploadImportReport:
    """Per-file outcome of the archives in one upload, for the response.

    Stored files are the response's ``files``; this lists the rest so a
    re-imported course download is visibly a no-op instead of a silent one.
    """

    # KB paths that already held the member's exact content.
    duplicates: list[str] = field(default_factory=list)
    # Members whose path held a *different* document: stored beside it.
    renamed: list[dict[str, str]] = field(default_factory=list)
    # Members that were not stored, with one of ``_REJECT_REASONS`` (OS junk
    # is not listed).
    rejected: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, list]:
        return {"duplicates": self.duplicates, "renamed": self.renamed, "rejected": self.rejected}


# Extractor skip reasons → the short English sentence the response carries.
# The web client translates it (the sentence is its i18n key), so keep this
# vocabulary small and fixed; anything unlisted becomes "Could not be stored".
_REJECT_REASONS = {
    "unsafe path": "Unsafe path",
    "path escapes target directory": "Unsafe path",
    "path too long": "Path too long",
    "path conflict": "A file and a folder have the same name",
    "duplicate path in archive": "Duplicate path in the archive",
    "nested archive": "Archive inside the archive",
}
_UNSTORED_REASON = "Could not be stored"


def _reject_reason(reason: str) -> str:
    if reason.startswith("Unsupported file type"):
        return "Unsupported file type"
    return _REJECT_REASONS.get(reason, _UNSTORED_REASON)


def _remove_written(files: list[Path], dirs: list[Path]) -> None:
    """Best-effort rollback: delete ``files``, then the now-empty ``dirs``."""
    for path in files:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    for folder in reversed(dirs):
        try:
            folder.rmdir()
        except OSError:
            pass


class _UploadBasenames:
    """Detect collisions across folders using the volume's own alias rules."""

    def __init__(self, root: Path) -> None:
        self._paths: dict[str, list[Path]] = {}
        for path in root.rglob("*"):
            if path.is_file():
                self.add(path)

    def add(self, path: Path) -> None:
        self._paths.setdefault(_caseless_name(path.name), []).append(path)

    def __contains__(self, name: object) -> bool:
        if not isinstance(name, str):
            return False
        return any(
            path.name == name or (path.parent / name).is_file()
            for path in self._paths.get(_caseless_name(name), ())
        )


@dataclass
class _UploadBatch:
    """Bookkeeping shared by every file of one upload request."""

    # Files this request created. A failed request removes exactly these, plus
    # the folders it made, and never a file it only reused.
    written: list[Path] = field(default_factory=list)
    written_set: set[Path] = field(default_factory=set)
    created_dirs: list[Path] = field(default_factory=list)
    # Reused paths already counted in the report, so one file that several
    # archives (or a direct file and an archive) hold is reported once.
    reported_reused: set[Path] = field(default_factory=set)
    # Basenames in use anywhere in the KB, for basename-keyed engines.
    basenames: _UploadBasenames | None = None
    # One directory snapshot per upload. Add entries only after creation succeeds.
    stored_names: dict[Path, dict[str, set[str]]] = field(default_factory=dict)

    def candidates(self, directory: Path, key: str) -> set[str]:
        index = self.stored_names.get(directory)
        if index is None:
            index = {}
            for entry in os.listdir(directory):
                index.setdefault(_caseless_name(entry), set()).add(entry)
            self.stored_names[directory] = index
        return index.get(key, set())

    def remember(self, root: Path, path: Path) -> Path:
        path = _created_path(root, path)
        index = self.stored_names.get(path.parent)
        if index is not None:
            index.setdefault(_caseless_name(path.name), set()).add(path.name)
        return path


def _created_path(root: Path, path: Path) -> Path:
    """Recover the spelling of a new entry on decomposing macOS volumes."""
    relative = path.relative_to(root)
    if sys.platform != "darwin" or str(relative).isascii():
        return path

    import fcntl

    # F_GETPATH includes the stored parents without rescanning on every write.
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
        finally:
            os.close(fd)
    except OSError:
        return root / _existing_rel_path(root, relative.as_posix())
    parts = Path(os.fsdecode(raw.split(b"\0", 1)[0])).parts
    stored = Path(*parts[-len(relative.parts) :])
    if unicodedata.normalize("NFC", str(stored)) == unicodedata.normalize("NFC", str(relative)):
        return root / stored
    return path


def _caseless_name(name: str) -> str:
    # Case folding can introduce combining characters even for normalized input.
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


def _existing_rel_path(
    root: Path, rel: str, *, exact: bool = False, batch: _UploadBatch | None = None
) -> str:
    """Spell each segment of ``rel`` the way it is stored under ``root``.

    Exact spellings take precedence; otherwise a unique NFC-equivalent
    sibling is reused. Containment is checked by ``_safe_join_raw``.
    """
    if not rel:
        return ""
    current = root
    segments: list[str] = []
    for segment in rel.split("/"):
        # Folded keys narrow the candidates only. The filesystem decides which
        # case aliases are valid, and exact mutations never use the batch cache.
        key = _caseless_name(segment)
        try:
            if batch is not None and not exact:
                candidates = batch.candidates(current, key)
            else:
                candidates = set(os.listdir(current))
        except OSError:
            candidates = set()

        name = segment
        if segment not in candidates:
            if exact:
                raise HTTPException(status_code=404, detail="File not found")
            requested = current / segment
            if requested.exists():
                matches = [
                    entry
                    for entry in candidates
                    if _caseless_name(entry) == key and (current / entry).samefile(requested)
                ]
            else:
                normalized = unicodedata.normalize("NFC", segment)
                matches = [
                    entry
                    for entry in candidates
                    if unicodedata.normalize("NFC", entry) == normalized
                ]
            if len(matches) > 1:
                raise HTTPException(status_code=409, detail="Ambiguous folder path")
            if matches:
                name = matches[0]
        segments.append(name)
        current = current / name
    return "/".join(segments)


def _spool_upload(file: UploadFile, sanitized_filename: str) -> Path:
    """Copy one uploaded file to a temp file, enforcing the per-file size cap."""
    import tempfile

    max_size = DocumentValidator.MAX_FILE_SIZE
    file.file.seek(0)
    tmp = tempfile.NamedTemporaryFile(
        suffix=Path(sanitized_filename).suffix, prefix="kb-upload-", delete=False
    )
    tmp_path = Path(tmp.name)
    try:
        with tmp:
            written = 0
            for chunk in iter(lambda: file.file.read(8192), b""):
                written += len(chunk)
                if written > max_size:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"File '{sanitized_filename}' exceeds maximum size "
                            f"limit of {format_bytes_human_readable(max_size)}"
                        ),
                    )
                tmp.write(chunk)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path


def _store_member(
    source: Path,
    requested: Path,
    *,
    batch: _UploadBatch,
    kb_root: Path,
    report: UploadImportReport,
) -> tuple[Path, bool]:
    """Store one upload under the collision rule every upload path shares.

    Direct files, folder picks and archive members all come through here, so
    a batch cannot hold two different documents at one path and the later
    writer always takes a free sibling name. Returns ``(placed, copied)``;
    ``copied`` is False when identical content already sat at the name.
    """

    def resolve_existing(candidate: Path) -> Path:
        stored = candidate.parent / _existing_rel_path(
            candidate.parent, candidate.name, batch=batch
        )
        if not stored.resolve().is_relative_to(kb_root.resolve()):
            raise OSError("Unsafe upload path")
        return stored

    placed, copied = stage_source(
        source, requested, taken_names=batch.basenames, resolve_existing=resolve_existing
    )
    if copied:
        staged = placed
        batch.written.append(staged)
        placed = batch.remember(kb_root, staged)
        batch.written_set.add(placed)
        if batch.basenames is not None:
            batch.basenames.add(placed)
        if staged != requested:
            report.renamed.append(
                {
                    "path": placed.relative_to(kb_root).as_posix(),
                    "conflicts_with": requested.relative_to(kb_root).as_posix(),
                }
            )
    elif placed not in batch.written_set and placed not in batch.reported_reused:
        batch.reported_reused.add(placed)
        report.duplicates.append(placed.relative_to(kb_root).as_posix())
    return placed, copied


def _save_zip_archive(
    file: UploadFile,
    sanitized_filename: str,
    target_dir: Path,
    allowed_extensions: set[str] | None,
    kb_root: Path,
    report: UploadImportReport,
    batch: _UploadBatch,
    name_encoding: str | None = None,
) -> tuple[list[Path], list[Path]]:
    """Safely expand an uploaded ``.zip`` into ``target_dir``.

    The archive itself is never persisted; each member is validated and
    extracted via :func:`safe_extract_zip` (Zip Slip / zip-bomb / extension
    guards) with its folders kept, exactly like a folder upload. Members are
    then placed with :func:`_store_member`: a path already holding the same
    content is reused, one holding a different document is left alone and the
    member takes a free sibling name. Re-importing an updated course download
    therefore stores only what changed and never fails the whole archive on
    one existing file.

    A member that cannot be placed (a file is where its folder should be,
    the path is too long, or it would resolve outside ``kb_root`` through a
    symlink) is rejected on its own.

    Returns ``(stored, placed)``: the files this call wrote, and every path
    the archive resolved to, new or reused, for indexing. Outcomes are
    recorded in ``report`` relative to ``kb_root``.
    """
    import tempfile
    import zipfile

    from deeptutor.utils.archive_extractor import (
        ArchiveTooLargeError,
        make_dirs_recorded,
        safe_extract_zip,
    )

    file.file.seek(0)
    max_size = DocumentValidator.MAX_FILE_SIZE
    tmp_path: Path | None = None
    stored: list[Path] = []
    placed_all: list[Path] = []
    created_dirs: list[Path] = []
    kb_root_resolved = kb_root.resolve()
    try:
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            written = 0
            for chunk in iter(lambda: file.file.read(8192), b""):
                written += len(chunk)
                if written > max_size:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"Archive '{sanitized_filename}' exceeds maximum size limit of "
                            f"{format_bytes_human_readable(max_size)}. {_archive_size_hint()}"
                        ),
                    )
                tmp.write(chunk)

        with tempfile.TemporaryDirectory(prefix="kb-zip-") as staging_dir:
            staging_root = Path(staging_dir).resolve()
            try:
                result = safe_extract_zip(
                    tmp_path,
                    staging_root,
                    allowed_extensions=allowed_extensions or set(),
                    keep_subdirs=True,
                    name_encoding=name_encoding,
                )
            except ArchiveTooLargeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Rejected archive '{sanitized_filename}': {exc}",
                ) from exc
            except zipfile.BadZipFile as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"'{sanitized_filename}' is not a valid zip archive.",
                ) from exc
            except OSError as exc:
                # Never echo the OS error: it carries the server's temp path.
                logger.warning("Extracting '%s' failed: %s", sanitized_filename, exc)
                raise HTTPException(
                    status_code=400,
                    detail=f"Archive '{sanitized_filename}' could not be unpacked on the server.",
                ) from exc

            def reject(member: str, reason: str) -> None:
                report.rejected.append({"file": f"{sanitized_filename}/{member}", "reason": reason})

            archive_rejected_from = len(report.rejected)

            for member, reason in result.skipped:
                if reason != "system file or dotfile":
                    reject(member, _reject_reason(reason))
            placed_any = False
            for extracted in result.extracted:
                # Folders already stored under another spelling (NFD) are reused
                # so a member never opens a second folder beside them.
                member = extracted.relative_to(staging_root).as_posix()
                member_dirs: list[Path] = []
                try:
                    folder, _, filename = member.rpartition("/")
                    directory = target_dir / _existing_rel_path(target_dir, folder, batch=batch)
                    requested = directory / filename
                    if not requested.resolve().is_relative_to(kb_root_resolved):
                        reject(member, "Unsafe path")  # a symlinked folder under raw/
                        continue
                    make_dirs_recorded(requested.parent, kb_root, member_dirs)
                    placed, copied = _store_member(
                        extracted, requested, batch=batch, kb_root=kb_root, report=report
                    )
                except OSError as exc:
                    # A file or folder in the way, a too-long path. Never echo
                    # the OS error: it carries the server's path.
                    logger.debug("Could not store '%s': %s", member, exc)
                    _remove_written([], member_dirs)
                    reject(member, _UNSTORED_REASON)
                    continue
                created_dirs.extend(member_dirs)
                batch.created_dirs.extend(member_dirs)
                for folder in member_dirs:
                    batch.remember(kb_root, folder)
                placed_any = True
                placed_all.append(placed)
                if copied:
                    stored.append(placed)

        if not placed_any:
            reasons = "; ".join(
                f"{item['file'].removeprefix(sanitized_filename + '/')} ({item['reason']})"
                for item in report.rejected[archive_rejected_from:][:5]
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Archive '{sanitized_filename}' contained no supported files"
                    + (f": {reasons}" if reasons else "")
                    + "."
                ),
            )
        return stored, placed_all
    except BaseException:
        # A rejected archive leaves none of its members behind in the KB; the
        # batch-level rollback covers the rest.
        _remove_written(stored, created_dirs)
        raise
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


# A member name in a ZIP without the UTF-8 flag is bare bytes: the archive
# does not record which code page wrote it, so the server does not guess.
# ``auto`` keeps ``zipfile``'s own reading; the caller can name the codec.
ZipNameEncoding = Literal["auto", "gbk", "utf-8"]
_ZIP_NAME_ENCODING_HELP = (
    "How to read .zip member names stored without the UTF-8 flag: 'auto' keeps "
    "the default reading, 'gbk' or 'utf-8' reads them in that encoding."
)


def _zip_metadata_encoding(choice: object) -> str | None:
    """The ``zipfile`` ``metadata_encoding`` for a form choice; ``auto`` is ``None``."""
    # Direct callers that omit the field pass FastAPI's Form marker, not a str.
    return choice if choice in ("gbk", "utf-8") else None


def _is_zip_upload(sanitized_filename: str) -> bool:
    """Whether an upload is expanded as an archive rather than stored as a document."""
    return Path(sanitized_filename).suffix.lower() == ".zip"


def _zip_names_decode(file: UploadFile, encoding: str | None) -> bool:
    """False only when ``zipfile`` cannot decode a member name with ``encoding``."""
    import zipfile

    file.file.seek(0)
    try:
        with zipfile.ZipFile(file.file, metadata_encoding=encoding):
            return True
    except UnicodeDecodeError:
        return False
    except Exception:
        # Not a naming problem: extraction reports it as it always has.
        return True
    finally:
        file.file.seek(0)


def _check_zip_name_encoding(
    files: list[UploadFile], validated: list[dict[str, Any]], encoding: str | None
) -> None:
    """Reject a ``.zip`` whose member names do not decode in ``encoding``.

    ``validated`` is :func:`_validate_upload_batch`'s result for ``files``.
    This runs with those checks, before the KB is touched. ``zipfile`` decodes
    every name when it opens the archive, so a mismatch fails there, even for
    a member whose Unicode Path field holds the right name. An archive the
    default reading cannot open either (a UTF-8-flagged name that is not
    UTF-8) is left to extraction, since switching to ``auto`` would not help.
    """
    for file, entry in zip(files, validated, strict=True):
        filename = str(entry["sanitized_filename"])
        if not _is_zip_upload(filename):
            continue
        if not _zip_names_decode(file, encoding) and _zip_names_decode(file, None):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Some file names in '{filename}' are not valid {encoding}. "
                    "Set zip_name_encoding to 'auto' (the default) and upload it again."
                ),
            )


async def _check_zip_name_encoding_off_loop(
    files: list[UploadFile], validated: list[dict[str, Any]], encoding: str | None
) -> None:
    """:func:`_check_zip_name_encoding` on a worker thread.

    Opening an archive parses its whole central directory, which is too slow
    for the event loop on a large upload (#777).
    """
    if encoding is None:
        return
    await asyncio.to_thread(_check_zip_name_encoding, files, validated, encoding)


# Folder organization is purely a human-facing layout: folders are real
# subdirectories under ``raw/`` (no manifest, no retrieval effect). User-supplied
# relative paths go through ``DocumentValidator.sanitize_relative_dir`` — the
# same rule archive members use — before they touch the FS.
def _sanitize_rel_subdir(rel_path: str | None) -> str:
    """Return a safe POSIX relative subdir (folders only, no traversal).

    A leading/trailing or interior ``..``/absolute marker raises 400 so a
    crafted directory upload can never escape ``raw/``.
    """
    try:
        return DocumentValidator.sanitize_relative_dir(rel_path, normalize=False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid folder path") from exc


def _normalize_source_rel_path(rel_path: str | None) -> str:
    """Return a safe POSIX relative source path without altering stored names.

    Unlike ``_sanitize_rel_subdir`` (used when creating destination folders),
    moving an existing entry must preserve leading/trailing spaces, leading
    dots, exact Unicode spelling, and full filename length so lookup and
    journal retries address the exact stored path rather than a sibling.
    """
    if not rel_path or not str(rel_path).strip():
        return ""
    raw = str(rel_path)
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise HTTPException(status_code=400, detail="Invalid source path")
    parts: list[str] = []
    for seg in raw.replace("\\", "/").split("/"):
        if seg in ("", "."):
            continue
        if seg.strip() in ("", ".", ".."):
            raise HTTPException(status_code=400, detail="Invalid source path")
        parts.append(seg)
    return "/".join(parts)


def _safe_join_raw(raw_dir: Path, rel_path: str) -> Path:
    """Resolve ``rel_path`` under ``raw_dir``, rejecting traversal."""
    target = (raw_dir / rel_path).resolve()
    try:
        target.relative_to(raw_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Access denied") from exc
    return target


def _save_uploaded_files(
    files: list[UploadFile],
    target_dir: Path,
    allowed_extensions: set[str] | None = None,
    kb_name: str | None = None,
    rel_paths: list[str] | None = None,
    dest_subdir: str = "",
    import_report: UploadImportReport | None = None,
    basename_unique: bool = False,
    zip_name_encoding: str | None = None,
) -> tuple[list[str], list[str]]:
    """
    Save uploaded files to the local raw/ directory.

    Direct files, folder picks and ``.zip`` members (expanded by
    :func:`_save_zip_archive`) all use one collision rule, :func:`_store_member`.
    Identical content already at a path is reused, a different document is
    kept beside it under a sibling name, and nothing is overwritten. Reused
    files are returned in the path list (so indexing can retry one that never
    got indexed) but not in the stored-name list, and are never removed when
    the batch fails. Skipped, reused or renamed files are recorded in
    ``import_report`` when one is given.

    ``basename_unique`` is set for engines that index by file name: a file
    whose name is already used elsewhere in the KB then gets a free sibling
    name in its own folder.

    The whole batch runs under the KB's upload lock, so a concurrent request
    can never reuse a file that this batch might still roll back.

    When PocketBase is enabled and ``kb_name`` is supplied, each file is also
    uploaded to the PocketBase knowledge_bases record as a file attachment
    (best-effort — local write is always the primary path).
    """
    with _kb_upload_lock(target_dir):
        return _save_uploaded_files_locked(
            files,
            target_dir,
            allowed_extensions=allowed_extensions,
            kb_name=kb_name,
            rel_paths=rel_paths,
            dest_subdir=dest_subdir,
            import_report=import_report,
            basename_unique=basename_unique,
            zip_name_encoding=zip_name_encoding,
        )


def _save_uploaded_files_locked(
    files: list[UploadFile],
    target_dir: Path,
    allowed_extensions: set[str] | None,
    kb_name: str | None,
    rel_paths: list[str] | None,
    dest_subdir: str,
    import_report: UploadImportReport | None,
    basename_unique: bool,
    zip_name_encoding: str | None = None,
) -> tuple[list[str], list[str]]:
    from deeptutor.services.pocketbase_client import is_pocketbase_enabled
    from deeptutor.utils.archive_extractor import make_dirs_recorded

    uploaded_files: list[str] = []
    uploaded_file_paths: list[str] = []
    _pb_sync = is_pocketbase_enabled() and bool(kb_name)
    report = import_report if import_report is not None else UploadImportReport()
    batch = _UploadBatch(basenames=_UploadBasenames(target_dir) if basename_unique else None)

    try:
        for idx, file in enumerate(files):
            original_filename = file.filename or "upload"
            try:
                sanitized_filename = DocumentValidator.validate_upload_safety(
                    original_filename,
                    _get_upload_file_size(file),
                    allowed_extensions=allowed_extensions,
                )
                file.filename = sanitized_filename

                # Directory uploads carry a relative path (folder/sub/file); the
                # folder portion is preserved under raw/ so nested structure is
                # kept verbatim. Single-file uploads have no rel path → root.
                rel = (
                    rel_paths[idx].replace("\\", "/")
                    if rel_paths and idx < len(rel_paths) and rel_paths[idx]
                    else ""
                )
                own_subdir = _sanitize_rel_subdir(rel.rsplit("/", 1)[0]) if "/" in rel else ""
                # A browser folder pick reports paths relative to the chosen
                # directory, so its ancestors are simply not in the payload.
                # dest_subdir is how the caller re-attaches the batch to the
                # place it belongs inside the KB (#866).
                subdir = _existing_rel_path(
                    target_dir,
                    "/".join(part for part in (dest_subdir, own_subdir) if part),
                    batch=batch,
                )
                dest_dir = target_dir / subdir if subdir else target_dir
                before = len(batch.created_dirs)
                make_dirs_recorded(dest_dir, target_dir, batch.created_dirs)
                for folder in batch.created_dirs[before:]:
                    dest_dir = batch.remember(target_dir, folder)

                if _is_zip_upload(sanitized_filename):
                    # Expand the archive in place; register each extracted
                    # member instead of the zip itself.
                    stored, placed_all = _save_zip_archive(
                        file,
                        sanitized_filename,
                        dest_dir,
                        allowed_extensions,
                        kb_root=target_dir,
                        report=report,
                        batch=batch,
                        name_encoding=zip_name_encoding,
                    )
                    uploaded_file_paths.extend(str(path) for path in placed_all)
                    for dest in stored:
                        uploaded_files.append(dest.relative_to(target_dir).as_posix())
                        if _pb_sync and kb_name:
                            try:
                                _upload_file_to_pb(kb_name, dest.name, dest)
                            except Exception as pb_exc:
                                logger.debug(
                                    "PocketBase file upload failed for '%s': %s",
                                    dest.name,
                                    pb_exc,
                                )
                    continue

                source = _spool_upload(file, sanitized_filename)
                try:
                    DocumentValidator.validate_upload_safety(
                        sanitized_filename,
                        source.stat().st_size,
                        allowed_extensions=allowed_extensions,
                    )
                    placed, copied = _store_member(
                        source,
                        dest_dir / sanitized_filename,
                        batch=batch,
                        kb_root=target_dir,
                        report=report,
                    )
                finally:
                    source.unlink(missing_ok=True)
                uploaded_file_paths.append(str(placed))
                if copied:
                    uploaded_files.append(placed.relative_to(target_dir).as_posix())

                # Mirror file to PocketBase when enabled (best-effort, non-blocking).
                if copied and _pb_sync and kb_name:
                    try:
                        _upload_file_to_pb(kb_name, placed.name, placed)
                    except Exception as pb_exc:
                        logger.debug(
                            "PocketBase file upload failed for '%s': %s",
                            placed.name,
                            pb_exc,
                        )
            except Exception as e:
                error_message = _validation_error(original_filename, e, _get_upload_file_size(file))
                logger.error(error_message, exc_info=True)
                raise HTTPException(status_code=400, detail=error_message) from e
    except Exception:
        _remove_written(batch.written, batch.created_dirs)
        raise

    return list(dict.fromkeys(uploaded_files)), list(dict.fromkeys(uploaded_file_paths))


def _publish_staged_files(staged_raw: Path, raw_dir: Path, *, basename_unique: bool) -> list[str]:
    """Copy a validated staging tree into a KB's ``raw/`` like an upload.

    Each staged file goes through :func:`_store_member` under the KB's upload
    lock: identical content is reused and a different document takes a sibling
    name. The caller holds the same lock from registration through publication.
    Returns the names actually stored, as :func:`_save_uploaded_files` does.
    """
    from deeptutor.utils.archive_extractor import make_dirs_recorded

    stored_names: list[str] = []
    report = UploadImportReport()
    with _kb_upload_lock(raw_dir):
        batch = _UploadBatch(basenames=_UploadBasenames(raw_dir) if basename_unique else None)
        try:
            for source in sorted(path for path in staged_raw.rglob("*") if path.is_file()):
                rel_dir = source.parent.relative_to(staged_raw).as_posix()
                subdir = _existing_rel_path(raw_dir, "" if rel_dir == "." else rel_dir, batch=batch)
                dest_dir = raw_dir / subdir if subdir else raw_dir
                before = len(batch.created_dirs)
                make_dirs_recorded(dest_dir, raw_dir, batch.created_dirs)
                for folder in batch.created_dirs[before:]:
                    dest_dir = batch.remember(raw_dir, folder)
                placed, copied = _store_member(
                    source,
                    dest_dir / source.name,
                    batch=batch,
                    kb_root=raw_dir,
                    report=report,
                )
                if copied:
                    stored_names.append(placed.relative_to(raw_dir).as_posix())
        except BaseException:
            _remove_written(batch.written, batch.created_dirs)
            raise
    return stored_names


async def _save_uploaded_files_off_loop(
    files: list[UploadFile],
    target_dir: Path,
    allowed_extensions: set[str] | None = None,
    kb_name: str | None = None,
    rel_paths: list[str] | None = None,
    dest_subdir: str = "",
    import_report: UploadImportReport | None = None,
    basename_unique: bool = False,
    zip_name_encoding: str | None = None,
    *,
    private_staging: bool = False,
) -> tuple[list[str], list[str]]:
    """:func:`_save_uploaded_files` on a worker thread.

    That function blocks end to end — a chunked write of every uploaded byte,
    zip extraction for archive members, and (when PocketBase is enabled) one
    synchronous HTTP upload per file. Called inline from an ``async def``
    route it held the event loop for the whole batch, so every other request
    — chat WebSockets included — stalled until the upload finished (#777).

    Safe to hand to a thread: it only touches ``UploadFile.file``, the plain
    ``SpooledTemporaryFile`` underneath, never the async ``UploadFile`` API.
    """
    # A request-owned temporary directory has no competing writers. Avoid
    # registering a permanent per-KB lock for each disposable staging path.
    save = _save_uploaded_files_locked if private_staging else _save_uploaded_files
    return await asyncio.to_thread(
        save,
        files,
        target_dir,
        allowed_extensions=allowed_extensions,
        kb_name=kb_name,
        rel_paths=rel_paths,
        dest_subdir=dest_subdir,
        import_report=import_report,
        basename_unique=basename_unique,
        zip_name_encoding=zip_name_encoding,
    )


def _get_upload_file_size(file: UploadFile) -> int | None:
    """Best-effort byte size detection without consuming the uploaded stream."""
    try:
        current_position = file.file.tell()
        file.file.seek(0, os.SEEK_END)
        size = file.file.tell()
        file.file.seek(current_position)
        return size
    except Exception:
        return None


def _archive_size_hint() -> str:
    """Point an oversized ``.zip`` at folder upload, whose cap is per file."""
    limit = format_bytes_human_readable(DocumentValidator.MAX_FILE_SIZE)
    return f"Unzip it and upload the folder instead (each file may be up to {limit})."


def _validation_error(filename: str, exc: Exception, size_bytes: int | None) -> str:
    """The 400 detail for a file that failed validation before it was stored."""
    message = f"Validation failed for file '{filename}': {format_exception_message(exc)}"
    if (
        filename.lower().endswith(".zip")
        and size_bytes is not None
        and size_bytes > DocumentValidator.MAX_FILE_SIZE
    ):
        message = f"{message}. {_archive_size_hint()}"
    return message


def _validate_upload_batch(
    files: list[UploadFile],
    allowed_extensions: set[str] | None = None,
    rel_paths: list[str] | None = None,
) -> list[dict[str, int | str | None]]:
    """Validate upload metadata before mutating KB state or writing any files."""
    validated: list[dict[str, int | str | None]] = []
    seen_names: set[str] = set()

    for idx, file in enumerate(files):
        original_filename = file.filename or "upload"
        size_bytes = _get_upload_file_size(file)
        try:
            sanitized_filename = DocumentValidator.validate_upload_safety(
                original_filename,
                size_bytes,
                allowed_extensions=allowed_extensions,
            )
        except Exception as e:
            error_message = _validation_error(original_filename, e, size_bytes)
            raise HTTPException(status_code=400, detail=error_message) from e

        rel = (
            rel_paths[idx].replace("\\", "/")
            if rel_paths and idx < len(rel_paths) and rel_paths[idx]
            else ""
        )
        subdir = _sanitize_rel_subdir(rel.rsplit("/", 1)[0]) if "/" in rel else ""
        duplicate_key = f"{subdir}/{sanitized_filename}" if subdir else sanitized_filename

        if duplicate_key in seen_names:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Duplicate filename after sanitization: '{duplicate_key}'. "
                    "Rename one of the files and try again."
                ),
            )

        seen_names.add(duplicate_key)
        validated.append(
            {
                "original_filename": original_filename,
                "sanitized_filename": sanitized_filename,
                "path": duplicate_key,
                "size_bytes": size_bytes,
            }
        )

    return validated


def _upload_file_to_pb(kb_name: str, filename: str, file_path: Path) -> None:
    """Upload a single file to the PocketBase knowledge_bases record."""
    try:
        from deeptutor.services.pocketbase_client import get_pb_client

        pb = get_pb_client()
        records = pb.collection("knowledge_bases").get_full_list(
            query_params={"filter": f'kb_name="{kb_name}"'}
        )
        if not records:
            logger.debug(f"PocketBase KB record not found for '{kb_name}', skipping file upload")
            return
        with open(file_path, "rb") as fh:
            pb.collection("knowledge_bases").update(
                records[0].id,
                body={"kb_name": kb_name},
                files={"raw_files": (filename, fh)},
            )
        logger.debug(f"Uploaded '{filename}' to PocketBase KB '{kb_name}'")
    except Exception as exc:
        logger.debug(f"_upload_file_to_pb failed: {exc}")


def _task_log(task_id: str, message: str, level: str = "info") -> None:
    manager = get_task_stream_manager()
    manager.ensure_task(task_id)
    manager.emit_log(task_id, message)

    log_method = getattr(logger, level, None)
    if callable(log_method):
        log_method(f"[{task_id}] {message}", extra={PROCESS_LOG_PRIVATE_ATTR: True})
    else:
        logger.info(f"[{task_id}] {message}", extra={PROCESS_LOG_PRIVATE_ATTR: True})


def _server_task_trace(task_id: str, trace: str) -> None:
    """Keep a traceback in server logs while excluding it from browser streams."""
    logger.error(
        "[%s] Stack trace:\n%s",
        task_id,
        trace,
        extra={PROCESS_LOG_PRIVATE_ATTR: True},
    )


def _exception_failure_metadata(exc: Exception) -> dict:
    """Extract stable, user-facing failure metadata from a typed exception."""
    metadata = {}
    error_code = getattr(exc, "code", None)
    retryable = getattr(exc, "retryable", None)
    if isinstance(error_code, str) and error_code:
        metadata["error_code"] = error_code
    if isinstance(retryable, bool):
        metadata["retryable"] = retryable
    return metadata


def _validate_registered_provider(raw_provider: str | None) -> str:
    """Resolve a requested provider to a known engine.

    Empty / legacy / unknown strings coerce to the default (so a stale config or
    a removed engine never selects a missing pipeline). Returning the real,
    canonical provider is what makes the per-KB lock meaningful: the upload route
    compares the requested provider against the KB's bound provider, so asking to
    add to a ``pageindex`` KB with ``llamaindex`` (or vice versa) is rejected.
    """
    return normalize_provider_name(raw_provider)


def _freeze_append_indexing(
    kb_name: str, base_dir: str | Path, provider: str, image_analysis: bool | None = None
) -> "IndexingPolicySnapshot | None":
    if provider != LIGHTRAG_PROVIDER:
        return None
    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import (
        IndexingPolicyError,
        bind_target,
        resolve_write_snapshot,
        with_image_analysis,
    )

    kb_dir = Path(base_dir) / kb_name
    try:
        return with_image_analysis(
            bind_target(
                resolve_write_snapshot(kb_dir, base_dir=str(base_dir), kb_name=kb_name), kb_dir
            ),
            image_analysis,
        )
    except (ValueError, PermissionError, IndexingPolicyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _freeze_default_indexing_llm() -> "IndexingPolicySnapshot":
    """Freeze the released LightRAG model default for one create or rebuild."""
    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import (
        IndexingPolicyError,
        freeze_default_snapshot,
        with_embedding,
    )

    try:
        return with_embedding(freeze_default_snapshot())
    except (ValueError, PermissionError, IndexingPolicyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _assert_provider_ready(provider: str) -> None:
    """Block creating/using a KB whose engine isn't ready.

    PageIndex needs an API key; GraphRAG needs the optional package installed.
    """
    if provider == PAGEINDEX_PROVIDER:
        from deeptutor.services.rag.pipelines.pageindex.config import is_pageindex_configured

        if not is_pageindex_configured():
            raise HTTPException(
                status_code=400,
                detail=(
                    "PageIndex API key is not configured. Add it under "
                    "Knowledge → RAG pipeline settings before creating a PageIndex "
                    "knowledge base."
                ),
            )

    if provider == PAGEINDEX_OSS_PROVIDER:
        from deeptutor.services.rag.preflight import engine_preflight

        report = engine_preflight(provider)
        failed_checks = [
            check
            for check in report.get("checks", [])
            if not check.get("optional") and not check.get("ok")
        ]
        if failed_checks:
            details = "; ".join(
                str(check.get("detail") or check.get("label") or "Requirement not met")
                for check in failed_checks
            )
            raise HTTPException(
                status_code=409, detail=f"PageIndex OSS preflight failed: {details}"
            )

    if provider == GRAPHRAG_PROVIDER:
        from deeptutor.services.rag.pipelines.graphrag.config import is_graphrag_available

        if not is_graphrag_available():
            raise HTTPException(
                status_code=400,
                detail=(
                    "GraphRAG is not installed. Run "
                    "`pip install 'deeptutor[graphrag]'` on the server before "
                    "creating a GraphRAG knowledge base."
                ),
            )

        from deeptutor.services.rag.preflight import engine_preflight

        report = engine_preflight(provider)
        failed_checks = [
            check
            for check in report.get("checks", [])
            if not check.get("optional") and not check.get("ok")
        ]
        if failed_checks:
            failure_details = "; ".join(
                str(check.get("detail") or check.get("label") or "Requirement not met")
                for check in failed_checks
            )
            raise HTTPException(
                status_code=409,
                detail=f"GraphRAG preflight failed: {failure_details}",
            )

    if provider == LIGHTRAG_PROVIDER:
        from deeptutor.services.rag.pipelines.lightrag.config import is_lightrag_available

        if not is_lightrag_available():
            raise HTTPException(
                status_code=400,
                detail=(
                    "LightRAG is not installed. Run "
                    "`pip install 'deeptutor[rag-lightrag]'` on the server before "
                    "creating a LightRAG knowledge base."
                ),
            )


def _parse_indexing_overrides_form(raw_value: Any, provider: str) -> dict[str, Any]:
    from deeptutor.services.rag.pipelines.llamaindex.indexing_params import (
        SUPPORTED_PROVIDER,
        IndexingOverridesError,
        normalize_overrides,
    )

    if not isinstance(raw_value, str) or not raw_value.strip():
        return {}
    try:
        payload = json.loads(raw_value)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail="indexing_overrides must be valid JSON."
        ) from exc
    try:
        overrides = normalize_overrides(payload)
    except IndexingOverridesError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if overrides and provider != SUPPORTED_PROVIDER:
        raise HTTPException(
            status_code=400,
            detail=(
                "Per-knowledge-base chunking and parsing overrides are only supported "
                "for LlamaIndex knowledge bases."
            ),
        )
    return overrides


def _resolve_embedding_form(value, provider: str, entry: dict | None = None):
    from deeptutor.services.embedding.config import get_embedding_config
    from deeptutor.services.rag.embedding_binding import EMBEDDING_PROVIDERS, default_selection

    value = value if isinstance(value, str) else ""
    if provider not in EMBEDDING_PROVIDERS:
        if value:
            raise HTTPException(
                status_code=400,
                detail="This knowledge engine does not use a local embedding model.",
            )
        return None, None
    try:
        selection = (
            json.loads(value)
            if value
            else (entry or {}).get("embedding_selection") or default_selection()
        )
        if selection is None:
            return None, None  # Old clients keep the existing default behavior.
        if not isinstance(selection, dict) or not all(
            isinstance(selection.get(k), str) and selection[k] for k in ("profile_id", "model_id")
        ):
            raise ValueError("Select a configured embedding model.")
        selection = {k: selection[k] for k in ("profile_id", "model_id")}
        return selection, get_embedding_config(selection)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _upload_extensions(
    provider: str, files: list[UploadFile], parse_engine: str | None = None
) -> set[str]:
    """Use one policy for direct uploads and ZIP members on create and append.

    The extractor removes .zip from the policy and skips nested archives.
    An empty set means content detection, not an empty allow-list.
    """
    allowed = parser_upload_extensions(parse_engine)
    if provider not in {PAGEINDEX_PROVIDER, PAGEINDEX_OSS_PROVIDER}:
        return allowed | {".zip"} if allowed else set()
    from deeptutor.services.rag.pipelines.pageindex.pipeline import (
        OSS_SUPPORTED_EXTENSIONS,
        SUPPORTED_EXTENSIONS,
    )

    extensions = (
        OSS_SUPPORTED_EXTENSIONS if provider == PAGEINDEX_OSS_PROVIDER else SUPPORTED_EXTENSIONS
    )

    unsupported = [
        f.filename
        for f in files
        if f.filename
        and not _is_zip_upload(f.filename)
        and Path(f.filename).suffix.lower() not in extensions
    ]
    if unsupported:
        supported = ", ".join(sorted(extensions))
        raise HTTPException(
            status_code=400,
            detail=(
                f"PageIndex knowledge bases accept: {supported}. "
                f"Unsupported: {', '.join(unsupported[:5])}."
            ),
        )
    members = allowed & extensions if allowed else extensions
    if files and not members:
        raise HTTPException(
            status_code=400,
            detail="The selected parser supports no file formats accepted by PageIndex.",
        )
    return members | {".zip"}


def _resolve_registered_kb_name(manager: KnowledgeBaseManager, kb_name: str | None) -> str:
    """Resolve route-level default aliases to the configured default KB."""
    requested = str(kb_name or "").strip()
    kb_names = manager.list_knowledge_bases()
    if requested and requested in kb_names:
        return requested

    if requested.lower() in DEFAULT_KB_ALIASES:
        default_kb = manager.get_default()
        if default_kb and default_kb in kb_names:
            return default_kb
        raise HTTPException(status_code=404, detail="No default knowledge base is configured")

    raise HTTPException(status_code=404, detail=f"Knowledge base '{requested}' not found")


def _load_kb_entry_or_404(manager: KnowledgeBaseManager, kb_name: str) -> dict:
    manager.config = manager._load_config()
    kb_entry = manager.config.get("knowledge_bases", {}).get(kb_name)
    if kb_entry is None:
        raise HTTPException(status_code=404, detail=f"Knowledge base '{kb_name}' not found")
    return kb_entry


def _assert_not_connected_kb(kb_name: str, kb_entry: dict) -> None:
    """Block writes to connected KBs (Obsidian vaults, linked indexes).

    They are read-only pointers to the user's external files — we never write
    into or re-index them.
    """
    if is_connected_kb(kb_entry):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Knowledge base '{kb_name}' is connected to an external resource and is "
                "read-only. Local file operations and re-indexing are not available for it."
            ),
        )


def _assert_kb_writable_or_409(kb_name: str, kb_entry: dict) -> None:
    _assert_not_connected_kb(kb_name, kb_entry)
    if bool(kb_entry.get("needs_reindex", False)):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Knowledge base '{kb_name}' uses legacy index format and needs reindex "
                "before accepting incremental uploads."
            ),
        )


def _matching_index_is_valid(kb_name: str, matching_version: dict | None) -> bool:
    """Return whether a matching active index can safely satisfy retrieval."""
    if not matching_version:
        return False
    try:
        from deeptutor.services.rag.index_probe import inspect_provider_version
        from deeptutor.services.rag.pipelines.llamaindex.storage import (
            validate_storage_embeddings,
        )

        probe = inspect_provider_version(matching_version, DEFAULT_PROVIDER)
        if not probe.ready:
            logger.warning(
                "Matching index for KB '%s' is not provider-ready; forcing re-index: %s",
                kb_name,
                probe.failure_summary or probe.diagnostics,
            )
            return False
        validate_storage_embeddings(Path(str(matching_version["storage_path"])))
        return True
    except Exception as exc:
        logger.warning(
            "Matching index for KB '%s' is invalid; forcing re-index: %s",
            kb_name,
            exc,
        )
        return False


async def run_initialization_task(
    initializer: KnowledgeBaseInitializer,
    task_id: str,
    *,
    storage_workspace_id: str | None = None,
):
    """Background task for knowledge base initialization"""
    owner = getattr(initializer, "owner", None)
    if owner is not None and get_current_user_or_none() != owner:
        token = set_current_user(owner)
        try:
            return await run_initialization_task(
                initializer, task_id, storage_workspace_id=storage_workspace_id
            )
        finally:
            reset_current_user(token)

    # FastAPI runs BackgroundTasks after the create route has left its
    # workspace_context. Keep the selected storage scope for the parser,
    # indexer, config service, and final status write, including on failure.
    if storage_workspace_id is not None:
        from deeptutor.services.workspace.context import workspace_context
        from deeptutor.services.workspace.knowledge import library_request

        with workspace_context(storage_workspace_id):
            token = library_request.set(False)
            try:
                return await run_initialization_task(initializer, task_id)
            finally:
                library_request.reset(token)

    task_manager = TaskIDManager.get_instance()
    task_stream_manager = get_task_stream_manager()
    task_stream_manager.ensure_task(task_id)

    with capture_task_logs(task_id):
        try:
            if not initializer.progress_tracker:
                initializer.progress_tracker = ProgressTracker(
                    initializer.kb_name, initializer.base_dir
                )

            initializer.progress_tracker.task_id = task_id

            _task_log(task_id, f"Initializing knowledge base '{initializer.kb_name}'")

            await initializer.process_documents()
            _task_log(task_id, "Document processing complete")
            _task_log(task_id, "Finalizing initialization")
            indexed_count = len(
                FileTypeRouter.collect_supported_files(initializer.raw_dir, recursive=True)
            )
            from deeptutor.knowledge.indexing_run import load_run

            receipt = load_run(initializer.raw_dir.parent)
            if receipt and receipt.get("provider") == "llamaindex":
                indexed_count = sum(
                    doc.get("status") == "completed" for doc in receipt["documents"].values()
                )

            initializer.progress_tracker.update(
                ProgressStage.COMPLETED,
                message_key="Knowledge base initialization complete!",
                current=1,
                total=1,
                indexed_count=indexed_count,
                index_changed=True,
                index_action="create",
            )

            manager = get_kb_manager()
            manager.update_kb_status(
                name=initializer.kb_name,
                status="ready",
                progress={
                    "stage": "completed",
                    "message": "Knowledge base initialization complete!",
                    "percent": 100,
                    "current": 1,
                    "total": 1,
                    "task_id": task_id,
                    "timestamp": datetime.now().isoformat(),
                    "indexed_count": indexed_count,
                    "index_changed": True,
                    "index_action": "create",
                },
            )

            _task_log(
                task_id, f"Knowledge base '{initializer.kb_name}' initialized", level="success"
            )
            task_manager.update_task_status(task_id, "completed")
            task_stream_manager.emit_complete(
                task_id, f"Knowledge base '{initializer.kb_name}' initialization complete"
            )
        except Exception as e:
            import traceback as _tb

            error_msg = str(e)
            trace = _tb.format_exc()
            if getattr(initializer, "index_published", False):
                _task_log(
                    task_id,
                    "LightRAG index was published; final status bookkeeping will be reconciled.",
                    level="warning",
                )
                _server_task_trace(task_id, trace)
                task_manager.update_task_status(task_id, "completed")
                task_stream_manager.emit_complete(
                    task_id,
                    f"Knowledge base '{initializer.kb_name}' index published",
                )
                return
            failure_metadata = _exception_failure_metadata(e)

            _task_log(task_id, f"Initialization failed: {error_msg}", level="error")
            _server_task_trace(task_id, trace)

            task_manager.update_task_status(task_id, "error", error=error_msg)

            manager = get_kb_manager()
            manager.update_kb_status(
                name=initializer.kb_name,
                status="error",
                progress={
                    "stage": "error",
                    "message": f"Initialization failed: {error_msg}",
                    "percent": 0,
                    "error": error_msg,
                    **failure_metadata,
                    "task_id": task_id,
                    "timestamp": datetime.now().isoformat(),
                },
            )

            if initializer.progress_tracker:
                initializer.progress_tracker.update(
                    ProgressStage.ERROR,
                    message_key="Initialization failed: {{error}}",
                    message_params={"error": error_msg},
                    error=error_msg,
                    **failure_metadata,
                )
            task_stream_manager.emit_failed(task_id, error_msg, **failure_metadata)


async def run_upload_processing_task(
    kb_name: str,
    base_dir: str,
    uploaded_file_paths: list[str],
    task_id: str,
    rag_provider: str = None,
    folder_id: str = None,
    folder_root: str = None,
    owner=None,
    accepted_indexing_snapshot=None,
    storage_workspace_id: str | None = None,
):
    """Background task for processing uploaded files.

    Args:
        kb_name: Knowledge base name
        base_dir: Base directory for knowledge bases
        uploaded_file_paths: List of file paths to process
        rag_provider: RAG provider already matched against the KB binding
        folder_id: Optional folder ID for sync state update
        folder_root: Linked folder's own root path, when these files came
            from a folder sync. Preserves each file's path relative to it
            instead of flattening to the bare filename.
    """
    if owner is not None and get_current_user_or_none() != owner:
        token = set_current_user(owner)
        try:
            return await run_upload_processing_task(
                kb_name=kb_name,
                base_dir=base_dir,
                uploaded_file_paths=uploaded_file_paths,
                task_id=task_id,
                rag_provider=rag_provider,
                folder_id=folder_id,
                folder_root=folder_root,
                accepted_indexing_snapshot=accepted_indexing_snapshot,
                storage_workspace_id=storage_workspace_id,
            )
        finally:
            reset_current_user(token)

    if storage_workspace_id is not None:
        from deeptutor.services.workspace.context import workspace_context
        from deeptutor.services.workspace.knowledge import library_request

        with workspace_context(storage_workspace_id):
            token = library_request.set(False)
            try:
                return await run_upload_processing_task(
                    kb_name=kb_name,
                    base_dir=base_dir,
                    uploaded_file_paths=uploaded_file_paths,
                    task_id=task_id,
                    rag_provider=rag_provider,
                    folder_id=folder_id,
                    folder_root=folder_root,
                    accepted_indexing_snapshot=accepted_indexing_snapshot,
                )
            finally:
                library_request.reset(token)

    task_manager = TaskIDManager.get_instance()
    task_stream_manager = get_task_stream_manager()
    task_stream_manager.ensure_task(task_id)
    index_published = False

    progress_tracker = ProgressTracker(kb_name, Path(base_dir))
    progress_tracker.task_id = task_id

    with capture_task_logs(task_id):
        try:
            # Snapshot before staging: changes made while indexing must still
            # appear as modified on the next linked-folder sync.
            source_mtimes = {}
            if folder_id:
                for source_path in uploaded_file_paths:
                    try:
                        source_mtimes[source_path] = datetime.fromtimestamp(
                            Path(source_path).stat().st_mtime
                        ).isoformat()
                    except OSError:
                        pass
            _task_log(task_id, f"Processing {len(uploaded_file_paths)} file(s) for KB '{kb_name}'")
            progress_tracker.update(
                ProgressStage.PROCESSING_DOCUMENTS,
                message_key="Validating {{count}} file(s)...",
                message_params={"count": len(uploaded_file_paths)},
                current=0,
                total=len(uploaded_file_paths),
            )

            adder = DocumentAdder(
                kb_name=kb_name,
                base_dir=base_dir,
                progress_tracker=progress_tracker,
                rag_provider=rag_provider,
                accepted_indexing_snapshot=accepted_indexing_snapshot,
            )

            # Staging blocks: a full-content hash per file, plus a copy for
            # anything not already under raw/. A BackgroundTasks entry declared
            # ``async def`` is awaited ON the event loop — starlette only routes
            # *sync* callables to its threadpool — so doing this inline stalled
            # every other request for the length of the batch (#777).
            staged_files = await asyncio.to_thread(
                adder.add_documents,
                uploaded_file_paths,
                allow_duplicates=False,
                source_root=folder_root,
            )
            _task_log(task_id, f"Staged {len(staged_files)} new file(s)")
            progress_tracker.update(
                ProgressStage.PROCESSING_DOCUMENTS,
                message_key="Staged {{count}} new file(s)",
                message_params={"count": len(staged_files)},
                current=0,
                total=len(staged_files),
            )

            async def record_folder_sync() -> None:
                if not folder_id:
                    return
                try:
                    # Change detection uses the original source paths and mtimes,
                    # including duplicates that were already indexed.
                    await asyncio.to_thread(
                        get_kb_manager().update_folder_sync_state,
                        kb_name,
                        folder_id,
                        uploaded_file_paths,
                        source_mtimes,
                    )
                    _task_log(task_id, f"Updated folder sync state: {folder_id}")
                except Exception as sync_err:
                    _task_log(
                        task_id, f"Folder sync state update failed: {sync_err}", level="warning"
                    )

            if not staged_files:
                _task_log(task_id, "No new files to process (all duplicates or invalid)")
                await record_folder_sync()
                progress_tracker.update(
                    ProgressStage.COMPLETED,
                    message_key="No new files to process (all duplicates or invalid)",
                    current=0,
                    total=0,
                )
                task_manager.update_task_status(task_id, "completed")
                task_stream_manager.emit_complete(
                    task_id, "No new files to process (all duplicates or invalid)"
                )
                return

            index_result = await adder.process_new_documents(staged_files)
            _task_log(task_id, f"Indexed {index_result.processed_count} file(s)")

            if index_result.has_failures:
                failure_summary = index_result.failure_summary()
                error_msg = (
                    f"Indexed {index_result.processed_count}/{len(staged_files)} file(s); "
                    f"{index_result.failed_count} failed: {failure_summary}"
                )
                _task_log(task_id, error_msg, level="error")
                for failure in index_result.failures:
                    _task_log(
                        task_id,
                        f"Failed to index {failure.file_path.name}: {failure.error}",
                        level="error",
                    )
                progress_tracker.update(
                    ProgressStage.ERROR,
                    message_key="Processing failed: {{error}}",
                    message_params={"error": error_msg},
                    current=index_result.processed_count,
                    total=len(staged_files),
                    error=error_msg,
                    indexed_count=index_result.processed_count,
                    index_changed=index_result.processed_count > 0,
                    index_action="upload",
                )
                task_manager.update_task_status(task_id, "error", error=error_msg)
                task_stream_manager.emit_failed(
                    task_id,
                    error_msg,
                    details="\n".join(
                        f"{failure.file_path}: {failure.error}" for failure in index_result.failures
                    ),
                )
                return

            index_published = rag_provider == LIGHTRAG_PROVIDER and bool(
                index_result.processed_count
            )

            progress_tracker.update(
                ProgressStage.PROCESSING_DOCUMENTS,
                message_key="Saving metadata...",
                current=index_result.processed_count,
                total=len(staged_files),
            )
            await asyncio.to_thread(adder.update_metadata, index_result.processed_count)

            await record_folder_sync()

            num_processed = index_result.processed_count
            progress_tracker.update(
                ProgressStage.COMPLETED,
                message_key="Successfully processed {{count}} files!",
                message_params={"count": num_processed},
                current=num_processed,
                total=num_processed,
                indexed_count=num_processed,
                index_changed=num_processed > 0,
                index_action="upload",
            )

            _task_log(
                task_id, f"Processed {num_processed} file(s) for '{kb_name}'", level="success"
            )
            task_manager.update_task_status(task_id, "completed")
            task_stream_manager.emit_complete(
                task_id, f"Successfully processed {num_processed} files for '{kb_name}'"
            )
        except Exception as e:
            import traceback as _tb

            error_msg = f"Upload processing failed (KB '{kb_name}'): {e}"
            trace = _tb.format_exc()
            if index_published:
                _task_log(
                    task_id,
                    "LightRAG index changes were published; final upload bookkeeping "
                    "will be reconciled.",
                    level="warning",
                )
                _server_task_trace(task_id, trace)
                task_manager.update_task_status(task_id, "completed")
                task_stream_manager.emit_complete(
                    task_id, f"LightRAG changes for '{kb_name}' published"
                )
                return
            failure_metadata = _exception_failure_metadata(e)
            _task_log(task_id, error_msg, level="error")
            _server_task_trace(task_id, trace)

            task_manager.update_task_status(task_id, "error", error=error_msg)

            progress_tracker.update(
                ProgressStage.ERROR,
                message_key="Processing failed: {{error}}",
                message_params={"error": error_msg},
                error=error_msg,
                **failure_metadata,
            )
            task_stream_manager.emit_failed(task_id, error_msg, **failure_metadata)


@router.get("/knowledge-bases/health")
async def health_check():
    """Count registered KBs without constructing/probing the catalog (#1711)."""
    return await asyncio.to_thread(_knowledge_health)


def _knowledge_health():
    try:
        base_dir = current_kb_base_dir()
        config_file = base_dir / "kb_config.json"
        config_exists = config_file.exists()
        from deeptutor.services.config.kb_catalog import KnowledgeBaseCatalog

        config = KnowledgeBaseCatalog(config_file).read()
        kb_count = len(config.get("knowledge_bases", {}))
        return {
            "status": "ok",
            "config_file": str(config_file),
            "config_exists": config_exists,
            "base_dir": str(base_dir),
            "base_dir_exists": base_dir.exists(),
            "knowledge_bases_count": kb_count,
        }
    except Exception as e:
        return {"status": "error", "error": str(e), "traceback": traceback.format_exc()}


def _rag_providers_payload() -> dict:
    from deeptutor.services.config import get_kb_config_service
    from deeptutor.services.rag.service import RAGService

    providers = RAGService.list_providers()
    kb_config = get_kb_config_service()
    for provider in providers:
        modes = provider.get("modes") or []
        if modes:
            stored = kb_config.get_provider_mode(provider["id"])
            if stored in modes:
                provider["default_mode"] = stored
        # Whether an existing index for this engine can be linked in place
        # (self-contained on disk). Drives the "link existing folder" UI.
        provider["linkable"] = provider.get("id") in LINKABLE_PROVIDERS
    return {"providers": providers}


@router.get("/knowledge-bases/rag-providers")
async def get_rag_providers():
    """Get list of available RAG providers (with the active per-engine mode)."""
    try:
        # Engine discovery probes packages and config files; keep it off the
        # event loop so health checks stay responsive (#3374).
        return await asyncio.to_thread(_rag_providers_payload)
    except Exception as e:
        logger.error(f"Error getting RAG providers: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class ProviderModeUpdate(BaseModel):
    """Set an engine's global default retrieval mode (from its engine card)."""

    mode: str


@router.put("/knowledge-bases/rag-providers/{provider}/mode")
async def set_rag_provider_mode(provider: str, payload: ProviderModeUpdate):
    """Persist the default retrieval mode for a mode-aware engine.

    The mode must be one the engine supports; a KB's own ``search_mode`` still
    overrides this per-KB default.
    """
    from deeptutor.services.config import get_kb_config_service
    from deeptutor.services.rag.service import RAGService

    entry = next((p for p in RAGService.list_providers() if p["id"] == provider), None)
    modes = (entry or {}).get("modes") or []
    if entry is None or not modes:
        raise HTTPException(status_code=404, detail=f"No retrieval modes for engine '{provider}'.")

    mode = (payload.mode or "").strip().lower()
    if mode not in modes:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid mode '{payload.mode}' for {provider}. Choose one of: {', '.join(modes)}.",
        )

    get_kb_config_service().set_provider_mode(provider, mode)
    return {"provider": provider, "mode": mode}


class PageIndexConfigUpdate(BaseModel):
    # Tri-state api_key: omit/None keeps the stored key, "" clears it, any other
    # value replaces it — so the masked UI never round-trips the real secret.
    api_key: str | None = None


def _pageindex_config_payload() -> dict:
    """PageIndex pipeline settings for the UI, with the API key redacted."""
    from deeptutor.services.config import get_runtime_settings_service

    settings = get_runtime_settings_service().load_pageindex()
    return {
        "api_key_set": bool(settings.get("api_key")),
        "configured": bool(settings.get("api_key")),
    }


@router.get("/knowledge-bases/rag-pipelines/pageindex/config")
async def get_pageindex_pipeline_config():
    """Read the PageIndex credential state (key redacted to a boolean)."""
    try:
        return _pageindex_config_payload()
    except Exception as e:
        logger.error(f"Error reading PageIndex config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/knowledge-bases/rag-pipelines/pageindex/config", dependencies=[Depends(require_admin)]
)
async def update_pageindex_pipeline_config(payload: PageIndexConfigUpdate):
    """Persist the deployment-level PageIndex Cloud credential."""
    try:
        from deeptutor.services.config import get_runtime_settings_service

        updates = payload.model_dump(exclude_none=True)
        get_runtime_settings_service().update_rag_pipeline("pageindex", updates)
        return _pageindex_config_payload()
    except Exception as e:
        logger.error(f"Error updating PageIndex config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class ImaConfigUpdate(BaseModel):
    # Same tri-state as PageIndex for the secret half of the pair: omit/None
    # keeps the stored key, "" clears it, any other value replaces it. The
    # Client ID is not a secret and round-trips in the clear.
    client_id: str | None = None
    api_key: str | None = None


def _ima_config_payload() -> dict:
    """Account-level IMA credential state for the UI, with the key redacted."""
    from deeptutor.services.config import get_runtime_settings_service

    settings = get_runtime_settings_service().load_ima()
    client_id = str(settings.get("client_id") or "")
    api_key_set = bool(settings.get("api_key"))
    return {
        "client_id": client_id,
        "api_key_set": api_key_set,
        "configured": bool(client_id) and api_key_set,
    }


@router.get("/knowledge-bases/rag-pipelines/ima/config")
async def get_ima_pipeline_config():
    """Read the account-level IMA credentials (key redacted to a boolean)."""
    try:
        return _ima_config_payload()
    except Exception as e:
        logger.error(f"Error reading IMA config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/knowledge-bases/rag-pipelines/ima/config", dependencies=[Depends(require_admin)])
async def update_ima_pipeline_config(payload: ImaConfigUpdate):
    """Persist the account-level IMA Client ID / API key."""
    try:
        from deeptutor.services.config import get_runtime_settings_service

        updates = payload.model_dump(exclude_none=True)
        get_runtime_settings_service().update_rag_pipeline("ima", updates)
        return _ima_config_payload()
    except Exception as e:
        logger.error(f"Error updating IMA config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class ZoteroConfigUpdate(BaseModel):
    """Account-level Zotero credentials (omitted fields stay unchanged)."""

    user_id: str | None = None
    api_key: str | None = None


class ZoteroConfigInfo(BaseModel):
    user_id: str = ""
    api_key_set: bool = False
    configured: bool = False


class ZoteroCollectionInfo(BaseModel):
    key: str
    name: str
    parent_key: str = ""


def _zotero_config_payload() -> ZoteroConfigInfo:
    from deeptutor.services.config.runtime_settings import load_zotero_settings

    settings = load_zotero_settings()
    user_id = str(settings.get("user_id") or "").strip()
    api_key_set = bool(str(settings.get("api_key") or "").strip())
    return ZoteroConfigInfo(
        user_id=user_id,
        api_key_set=api_key_set,
        configured=bool(user_id) and api_key_set,
    )


@router.get(
    "/knowledge-bases/zotero/config",
    response_model=ZoteroConfigInfo,
    dependencies=[Depends(require_admin)],
)
async def get_zotero_config():
    """Read account-level Zotero credentials (API key redacted to a boolean)."""
    return _zotero_config_payload()


@router.put(
    "/knowledge-bases/zotero/config",
    response_model=ZoteroConfigInfo,
    dependencies=[Depends(require_admin)],
)
async def update_zotero_config(payload: ZoteroConfigUpdate):
    """Persist account-level Zotero User ID and API key in runtime settings."""
    from deeptutor.services.config import get_runtime_settings_service

    updates = payload.model_dump(exclude_none=True)
    get_runtime_settings_service().update_zotero(updates)
    return _zotero_config_payload()


@router.get(
    "/knowledge-bases/zotero/collections",
    response_model=list[ZoteroCollectionInfo],
    dependencies=[Depends(require_admin)],
)
async def list_zotero_collections(
    library_type: Literal["user", "group"] = "user",
    library_id: str = "",
):
    """Fetch available collections for the configured Zotero user or group library."""
    from deeptutor.services.config.runtime_settings import load_zotero_settings
    from deeptutor.services.github_source.sync import redact_sync_error
    from deeptutor.services.zotero_source.client import ZoteroAPIError, ZoteroClient

    saved = load_zotero_settings()
    resolved_id = library_id.strip() or (
        str(saved.get("user_id") or "").strip() if library_type == "user" else ""
    )
    if not resolved_id:
        raise HTTPException(
            status_code=400,
            detail="Zotero library ID is required (configure your User ID in Zotero settings first).",
        )
    api_key = str(saved.get("api_key") or "").strip()
    try:
        collections = await ZoteroClient().list_collections(
            library_type, resolved_id, api_key=api_key
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ZoteroAPIError as exc:
        status = 401 if exc.status_code in {401, 403} else 502
        raise HTTPException(status_code=status, detail=redact_sync_error(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=redact_sync_error(exc)) from exc
    return [
        ZoteroCollectionInfo(key=c.key, name=c.name, parent_key=c.parent_key) for c in collections
    ]


class LlamaIndexConfigUpdate(BaseModel):
    """Partial update for the LlamaIndex engine knobs (omitted fields kept)."""

    retrieval_profile: str | None = None
    top_k: int | None = None
    vector_top_k_multiplier: int | None = None
    bm25_top_k_multiplier: int | None = None
    reranker_model: str | None = None
    rerank_top_k: int | None = None
    vector_index_type: str | None = None
    hnsw_m: int | None = None
    hnsw_ef_construction: int | None = None
    hnsw_ef_search: int | None = None
    chunk_size: int | None = None
    chunk_overlap: int | None = None
    image_description_concurrency: int | None = None
    image_description_batch_size: int | None = None
    image_description_timeout_seconds: int | None = None


@router.get("/knowledge-bases/rag-pipelines/llamaindex/config")
async def get_llamaindex_pipeline_config():
    """Read the LlamaIndex engine's retrieval + chunking knobs.

    ``retrieval_profile`` is what is *configured*; ``effective_retrieval_profile``
    reflects installed dependencies — a hybrid configuration degrades to vector-only
    when the BM25 package is missing (e.g. Python 3.14 installs, #1792).
    """
    try:
        from deeptutor.services.config import get_runtime_settings_service
        from deeptutor.services.rag.pipelines.llamaindex.config import (
            effective_retrieval_profile,
        )

        settings = get_runtime_settings_service().load_llamaindex()
        payload = dict(settings)
        payload["effective_retrieval_profile"] = effective_retrieval_profile(
            settings.get("retrieval_profile")
        )
        return payload
    except Exception as e:
        logger.error(f"Error reading LlamaIndex config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/knowledge-bases/rag-pipelines/llamaindex/config", dependencies=[Depends(require_admin)]
)
async def update_llamaindex_pipeline_config(payload: LlamaIndexConfigUpdate):
    """Persist the LlamaIndex engine knobs.

    Retrieval knobs take effect on the next query; indexing knobs only affect
    documents processed after the save.
    """
    try:
        from deeptutor.services.config import get_runtime_settings_service

        updates = payload.model_dump(exclude_none=True)
        return get_runtime_settings_service().update_rag_pipeline("llamaindex", updates)
    except Exception as e:
        logger.error(f"Error updating LlamaIndex config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class GraphRagConfigUpdate(BaseModel):
    """Partial update for GraphRAG query knobs (omitted fields kept)."""

    response_type: str | None = None
    community_level: int | None = None
    dynamic_community_selection: bool | None = None


@router.get("/knowledge-bases/rag-pipelines/graphrag/config")
async def get_graphrag_pipeline_config():
    """Read GraphRAG's query knobs (response style, community granularity)."""
    try:
        from deeptutor.services.config import get_runtime_settings_service

        return get_runtime_settings_service().load_graphrag()
    except Exception as e:
        logger.error(f"Error reading GraphRAG config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/knowledge-bases/rag-pipelines/graphrag/config", dependencies=[Depends(require_admin)])
async def update_graphrag_pipeline_config(payload: GraphRagConfigUpdate):
    """Persist GraphRAG's query knobs. Takes effect on the next query."""
    try:
        from deeptutor.services.config import get_runtime_settings_service

        updates = payload.model_dump(exclude_none=True)
        return get_runtime_settings_service().update_rag_pipeline("graphrag", updates)
    except Exception as e:
        logger.error(f"Error updating GraphRAG config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class LightRagConfigUpdate(BaseModel):
    """Partial update for LightRAG query + indexing knobs (omitted fields kept)."""

    role_models: LightRagRoleModels | None = None
    reranker_model: str | None = None
    top_k: int | None = None
    response_type: str | None = None
    max_concurrent_files: int | None = None
    llm_model_max_async: int | None = None
    entity_extract_max_gleaning: int | None = None
    llm_timeout: int | None = None
    llm_profile_id: str | None = None
    llm_model_id: str | None = None


def _validate_lightrag_llm_selection(profile_id: str, model_id: str) -> None:
    """Keep stored LightRAG references inside the configured model catalog."""
    if bool(profile_id) != bool(model_id):
        raise HTTPException(
            status_code=422,
            detail="LightRAG model selection requires both profile_id and model_id.",
        )
    if not profile_id:
        return
    try:
        from deeptutor.services.config import get_model_catalog_service
        from deeptutor.services.model_selection import (
            LLMSelection,
            apply_llm_selection_to_catalog,
        )

        selection = LLMSelection.from_payload({"profile_id": profile_id, "model_id": model_id})
        apply_llm_selection_to_catalog(get_model_catalog_service().load(), selection)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/knowledge-bases/rag-pipelines/lightrag/config")
async def get_lightrag_pipeline_config():
    """Read LightRAG's query knobs plus its indexing concurrency/extraction knobs."""
    try:
        from deeptutor.services.config import get_runtime_settings_service

        return get_runtime_settings_service().load_lightrag()
    except Exception as e:
        logger.error(f"Error reading LightRAG config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/knowledge-bases/rag-pipelines/lightrag/model-options", response_model=None)
async def get_lightrag_model_options() -> dict[str, Any]:
    """Return accessible catalog models with supported role capabilities."""
    from deeptutor.services.rag.pipelines.lightrag.roles import model_options

    # Catalog reads take an inter-process file lock and may write migrated
    # defaults; run them off the event loop so health probes stay live (#3374).
    return await asyncio.to_thread(model_options)


@router.put("/knowledge-bases/rag-pipelines/lightrag/config", dependencies=[Depends(require_admin)])
async def update_lightrag_pipeline_config(payload: LightRagConfigUpdate):
    """Persist LightRAG's knobs.

    The next query uses the saved ``top_k``, ``response_type`` and ``reranker_model``.
    Indexing settings apply to the next build or rebuild.
    """
    try:
        from deeptutor.services.config import get_runtime_settings_service

        def validate(current: dict, candidate: dict) -> None:
            if "role_models" in payload.model_fields_set and payload.role_models is None:
                raise HTTPException(status_code=422, detail="Role models cannot be cleared.")
            if (
                current.get("version") == 2
                and {"llm_profile_id", "llm_model_id"} & payload.model_fields_set
            ):
                raise HTTPException(
                    status_code=422, detail="Use role_models for this configuration."
                )
            if candidate.get("role_models") is not None:
                from deeptutor.services.rag.pipelines.lightrag.roles import validate_models

                if {"llm_profile_id", "llm_model_id"} & payload.model_fields_set:
                    raise HTTPException(
                        status_code=422, detail="Use role_models for this configuration."
                    )
                validate_models(LightRagRoleModels.model_validate(candidate["role_models"]))
            else:
                _validate_lightrag_llm_selection(
                    str(candidate.get("llm_profile_id") or ""),
                    str(candidate.get("llm_model_id") or ""),
                )

        return get_runtime_settings_service().update_rag_pipeline(
            "lightrag", payload.model_dump(exclude_none=True), validate=validate
        )
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Error updating LightRAG config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class LightRagServerConfigUpdate(BaseModel):
    """Reusable LightRAG Server defaults (individual KBs may override them)."""

    server_url: str | None = None
    api_key: str | None = None


def _lightrag_server_config_payload() -> dict:
    from deeptutor.services.config import get_runtime_settings_service

    settings = get_runtime_settings_service().load_lightrag_server()
    server_url = str(settings.get("server_url") or "")
    api_key_set = bool(settings.get("api_key"))
    return {
        "server_url": server_url,
        "api_key_set": api_key_set,
        "configured": bool(server_url),
    }


@router.get("/knowledge-bases/rag-pipelines/lightrag-server/config")
async def get_lightrag_server_pipeline_config():
    """Read reusable server defaults with the API key redacted."""
    try:
        return _lightrag_server_config_payload()
    except Exception as e:
        logger.error(f"Error reading LightRAG Server config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put(
    "/knowledge-bases/rag-pipelines/lightrag-server/config", dependencies=[Depends(require_admin)]
)
async def update_lightrag_server_pipeline_config(payload: LightRagServerConfigUpdate):
    """Persist reusable defaults without changing existing KB bindings."""
    try:
        from deeptutor.services.config import get_runtime_settings_service
        from deeptutor.services.rag.pipelines.lightrag_server.config import normalize_base_url

        updates = payload.model_dump(exclude_none=True)
        if "server_url" in updates:
            updates["server_url"] = normalize_base_url(updates["server_url"])
        get_runtime_settings_service().update_rag_pipeline("lightrag_server", updates)
        return _lightrag_server_config_payload()
    except Exception as e:
        logger.error(f"Error updating LightRAG Server config: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/knowledge-bases/rag-pipelines/{provider}/preflight")
async def get_rag_pipeline_preflight(provider: str):
    """Check whether ``provider`` can run in the current environment.

    Returns ``{ok, checks:[{key,label,ok,detail,optional}]}`` — package
    install, API key, and active model requirements per engine.
    """
    try:
        from deeptutor.services.rag.preflight import engine_preflight

        # Preflight imports optional engine packages (e.g. llama_index for
        # BM25), which can take a long time on a cold start (#3374).
        return await asyncio.to_thread(engine_preflight, provider)
    except Exception as e:
        logger.error(f"Error running preflight for '{provider}': {e}")
        raise HTTPException(status_code=500, detail=str(e))


# Model kinds an engine page is allowed to read/switch. ``vision`` is not a
# catalog service (it rides on the active chat model), so it is intentionally
# excluded here.
_ENGINE_MODEL_KINDS = ("llm", "embedding")


def _model_options_payload(kinds: list[str]) -> dict:
    """Secret-free model options per kind for the engine page picker.

    Exposes only ids / display labels / dimensions — never provider URLs or
    API keys (those stay behind the admin-only catalog endpoint).
    """
    from deeptutor.services.config import get_model_catalog_service

    catalog = get_model_catalog_service().load()
    services = catalog.get("services", {})
    out: dict = {}
    for kind in kinds:
        svc = services.get(kind) or {}
        options = []
        for profile in svc.get("profiles", []) or []:
            pid = profile.get("id")
            pname = profile.get("name") or pid
            for model in profile.get("models", []) or []:
                detail = ""
                if kind == "embedding" and model.get("dimension"):
                    detail = f"{model.get('dimension')}d"
                options.append(
                    {
                        "profile_id": pid,
                        "profile_name": pname,
                        "model_id": model.get("id"),
                        "label": model.get("name") or model.get("model") or model.get("id"),
                        "model": model.get("model") or "",
                        "detail": detail,
                    }
                )
        out[kind] = {
            "active": {
                "profile_id": svc.get("active_profile_id"),
                "model_id": svc.get("active_model_id"),
            },
            "options": options,
        }
    return out


@router.get("/knowledge-bases/rag-pipelines/model-options")
async def get_rag_model_options(kinds: str = "llm,embedding"):
    """List configured models (secret-free) for the requested model kinds."""
    try:
        requested = [
            k.strip() for k in kinds.split(",") if k.strip() in _ENGINE_MODEL_KINDS
        ] or list(_ENGINE_MODEL_KINDS)
        # The catalog read takes an inter-process file lock; keep it off the
        # event loop (#3374).
        return await asyncio.to_thread(_model_options_payload, requested)
    except Exception as e:
        logger.error(f"Error reading model options: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/knowledge-bases/embedding-usage")
async def get_embedding_usage():
    """References in this account's workspaces; no provider secrets or other users' KBs."""
    from deeptutor.multi_user.paths import get_account_path_service
    from deeptutor.services.config.knowledge_base_config import KnowledgeBaseConfigService
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.rag.embedding_binding import (
        load_catalog,
        migrate_binding,
        uses_bound_embedding,
    )
    from deeptutor.services.workspace import get_content_workspace_service
    from deeptutor.services.workspace.context import workspace_context

    roots = {str(_current_kb_base_dir()): ""}
    roots[str(get_account_path_service().get_knowledge_bases_root())] = ""
    for workspace in get_content_workspace_service().list_workspaces():
        # System folders hold configuration, not learning data, and cannot be
        # entered as an application data scope. Archived content still counts.
        if (
            workspace.get("kind") not in {"general", "workspace"}
            or workspace.get("status") != "ready"
        ):
            continue
        with workspace_context(workspace["workspace_id"]):
            roots[str(get_path_service().get_knowledge_bases_root())] = (
                workspace.get("display_name") or ""
            )
    catalog = load_catalog()
    usage = []
    for root, workspace_name in roots.items():
        entries = (
            KnowledgeBaseConfigService(Path(root) / "kb_config.json")
            .get_all_configs()
            .get("knowledge_bases", {})
        )
        for name, entry in entries.items():
            if not uses_bound_embedding(entry):
                continue
            migrate_binding(entry, Path(root) / name, catalog)
            if selection := entry.get("embedding_selection"):
                usage.append({"name": name, "workspace_name": workspace_name, **selection})
    return {"knowledge_bases": usage}


class GraphRagModelCompatibilityRequest(BaseModel):
    """Configured chat-model candidate to test without activating it."""

    profile_id: str
    model_id: str


async def _probe_graphrag_model_compatibility(profile_id: str, model_id: str) -> dict:
    """Resolve and probe a configured GraphRAG chat-model candidate."""
    from deeptutor.services.rag.pipelines.graphrag.compatibility import (
        probe_configured_completion_model,
    )

    return await probe_configured_completion_model(profile_id, model_id)


@router.post("/knowledge-bases/rag-pipelines/graphrag/model-compatibility")
async def test_graphrag_model_compatibility(payload: GraphRagModelCompatibilityRequest):
    """Test GraphRAG structured output without changing the active chat model."""
    try:
        return await _probe_graphrag_model_compatibility(payload.profile_id, payload.model_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("Unexpected error testing GraphRAG model compatibility")
        raise HTTPException(
            status_code=500,
            detail="GraphRAG compatibility could not be tested because of an internal error.",
        ) from e


class ActiveModelUpdate(BaseModel):
    """Switch the globally-active model for a kind (llm / embedding)."""

    kind: str
    profile_id: str
    model_id: str


@router.put("/knowledge-bases/rag-pipelines/active-model", dependencies=[Depends(require_admin)])
async def set_rag_active_model(payload: ActiveModelUpdate):
    """Set the active model for an engine's required kind, applied immediately.

    This is the same active selection the model catalog manages; switching it
    here affects every engine that uses that kind (the active model is global).
    """
    if payload.kind not in _ENGINE_MODEL_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported model kind '{payload.kind}'. Choose one of: {', '.join(_ENGINE_MODEL_KINDS)}.",
        )
    try:
        from deeptutor.services.config import get_model_catalog_service

        service = get_model_catalog_service()

        def select_model(catalog: dict) -> None:
            svc = (catalog.get("services") or {}).get(payload.kind)
            if not svc:
                raise HTTPException(
                    status_code=404, detail=f"No '{payload.kind}' models configured."
                )
            profile = next(
                (p for p in svc.get("profiles", []) if p.get("id") == payload.profile_id), None
            )
            if profile is None:
                raise HTTPException(status_code=400, detail="Unknown profile for this kind.")
            if not any(m.get("id") == payload.model_id for m in profile.get("models", [])):
                raise HTTPException(status_code=400, detail="Unknown model for this profile.")
            svc["active_profile_id"] = payload.profile_id
            svc["active_model_id"] = payload.model_id

        service.update(select_model)
        return _model_options_payload([payload.kind])[payload.kind]
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Error setting active model: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _readable_kb(kb_name: str) -> tuple[KnowledgeBaseManager, str]:
    manager = _overridden_kb_manager()
    if manager is not None:
        return manager, _resolve_registered_kb_name(manager, kb_name)
    resource = resolve_kb(kb_name)
    manager = manager_for_resource(resource)
    if resource.name not in manager.list_knowledge_bases():
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return manager, resource.name


@router.get("/knowledge-bases/supported-file-types", response_model=SupportedFileTypesInfo)
async def get_supported_file_types(parse_engine: str | None = None, kb_name: str | None = None):
    """Return the upload policy so the web client stays in sync.

    ``parse_engine`` asks about a KB about to be created with that parser;
    ``kb_name`` asks about adding files to an existing one.
    """
    from deeptutor.services.rag.pipelines.llamaindex.indexing_params import (
        IndexingOverridesError,
        normalize_overrides,
    )

    try:
        engine = normalize_overrides({"parse_engine": parse_engine}).get("parse_engine")
    except IndexingOverridesError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if kb_name:
        manager, name = _readable_kb(kb_name)
        entry = _load_kb_entry_or_404(manager, name)
        engine = await asyncio.to_thread(
            kb_append_parser, manager.get_knowledge_base_path(name), entry
        )
    accepted = parser_upload_extensions(engine)
    allow_any_extension = not accepted
    extensions = sorted(accepted)
    accept_items = (
        []
        if allow_any_extension
        else extensions
        + [
            mime
            for extension, mime in sorted(IMAGE_ACCEPT_MIME_TYPES.items())
            if extension in FileTypeRouter.IMAGE_EXTENSIONS
        ]
    )
    return SupportedFileTypesInfo(
        extensions=extensions,
        accept=",".join(dict.fromkeys(accept_items)),
        max_file_size_bytes=DocumentValidator.MAX_FILE_SIZE,
        allow_any_extension=allow_any_extension,
        parse_engine=engine,
        archive_extensions=[".zip"],
    )


def _public_kb_config(entry: dict) -> dict:
    # Connected KB records may include access credentials and local paths.
    fields = {
        "description",
        "rag_provider",
        "search_mode",
        "default_kb",
        "needs_reindex",
        "status",
        "type",
        "embedding_selection",
        "embedding_model",
        "embedding_dim",
        "embedding_mismatch",
        "embedding_signature",
        "indexing_overrides",
    }
    return {key: value for key, value in entry.items() if key in fields}


@router.get("/knowledge-bases/configs")
async def get_all_kb_configs():
    """Get public configuration for the current workspace."""
    data = get_kb_manager().config_service.get_all_configs()
    return {
        "defaults": {
            k: v
            for k, v in data["defaults"].items()
            if k in {"default_kb", "search_mode", "rag_provider", "provider_modes"}
        },
        "knowledge_bases": {
            name: _public_kb_config(entry) for name, entry in data["knowledge_bases"].items()
        },
    }


@router.get("/knowledge-bases/{kb_name}/config")
async def get_kb_config(kb_name: str):
    """Read the resolved library, including explicitly shared knowledge bases."""
    resource = resolve_kb(kb_name)
    service = manager_for_resource(resource).config_service
    config = _public_kb_config(service.get_kb_config(resource.name))
    if resource.assigned:
        config.pop("default_kb", None)
    return {"kb_name": kb_name, "config": config}


@router.put("/knowledge-bases/{kb_name}/config")
async def update_kb_config(kb_name: str, config: dict):
    """Accept partial edits and unchanged fields echoed by legacy clients."""
    from deeptutor.services.config.knowledge_base_config import BindingConflict

    manager, name, _ = _writable_kb(kb_name)
    try:
        saved = manager.config_service.update_preferences(name, config)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Knowledge base not found") from exc
    except BindingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_input=False)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response = {"status": "success", "kb_name": kb_name, "config": _public_kb_config(saved)}
    if "indexing_overrides" in config:
        response["indexing_params"] = _indexing_params_status(manager, name)
    return response


def _indexing_params_status(manager: KnowledgeBaseManager, name: str) -> dict[str, Any]:
    from deeptutor.services.rag.kb_paths import resolve_kb_dir
    from deeptutor.services.rag.pipelines.llamaindex.indexing_params import params_status

    entry = manager.config_service.get_kb_config(name)
    return params_status(resolve_kb_dir(str(manager.base_dir), name), entry)


class IndexingParamsUpdate(BaseModel):
    """Full replacement of a KB's overrides; ``null`` fields inherit globals."""

    model_config = ConfigDict(extra="forbid")

    chunk_size: int | None = None
    chunk_overlap: int | None = None
    parse_engine: str | None = None


@router.get("/knowledge-bases/{kb_name}/indexing-params")
async def get_kb_indexing_params(kb_name: str):
    """Per-KB chunking/parsing overrides plus effective and published values."""
    manager, resolved_name = _readable_kb(kb_name)
    status = await asyncio.to_thread(_indexing_params_status, manager, resolved_name)
    return {"kb_name": kb_name, **status}


@router.put("/knowledge-bases/{kb_name}/indexing-params")
async def update_kb_indexing_params(kb_name: str, payload: IndexingParamsUpdate):
    """Save overrides. Existing indexes keep their parameters until re-indexed;
    ``reindex_recommended`` tells the client to offer a rebuild."""
    manager, name, _ = _writable_kb(kb_name)
    overrides = payload.model_dump(exclude_none=True)
    try:
        manager.config_service.update_preferences(name, {"indexing_overrides": overrides})
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Knowledge base not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    status = await asyncio.to_thread(_indexing_params_status, manager, name)
    return {"status": "success", "kb_name": kb_name, **status}


@router.post("/knowledge-bases/configs/sync")
async def sync_configs_from_metadata():
    """Sync all KB configurations from their metadata.json files to centralized config."""
    try:
        manager = get_kb_manager()
        manager.config_service.sync_all_from_metadata(manager.base_dir)
        return {"status": "success", "message": "Configurations synced from metadata files"}
    except Exception as e:
        logger.error(f"Error syncing configs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/knowledge-bases/default")
async def get_default_kb():
    """Get the default knowledge base."""
    try:
        manager = get_kb_manager()
        default_kb = manager.get_default()
        return {"default_kb": default_kb}
    except Exception as e:
        logger.error(f"Error getting default KB: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/knowledge-bases/default/{kb_name}")
async def set_default_kb(kb_name: str):
    """Set the default knowledge base."""
    try:
        manager, kb_name, _ = _writable_kb(kb_name)

        # Verify KB exists
        if kb_name not in manager.list_knowledge_bases():
            raise HTTPException(status_code=404, detail=f"Knowledge base '{kb_name}' not found")

        manager.set_default(kb_name)
        return {"status": "success", "default_kb": kb_name}
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Error setting default KB: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class ConnectObsidianRequest(BaseModel):
    name: str
    vault_path: str


@router.post("/knowledge-bases/connect-obsidian")
async def connect_obsidian_vault(payload: ConnectObsidianRequest):
    """Connect an existing Obsidian vault as a knowledge base.

    Registers a pointer to the user's vault directory (``type: obsidian``) — no
    upload, no index. The vault must be a directory the server can reach (i.e. a
    local/self-hosted deployment); the Obsidian capability reads it live.
    """
    name = (payload.name or "").strip()
    vault_path = (payload.vault_path or "").strip()
    if not name or not vault_path:
        raise HTTPException(status_code=400, detail="Both name and vault_path are required.")
    try:
        folder = assert_path_allowed(vault_path)
        with _connected_kb_registration(name) as (manager, resource_id):
            entry = manager.register_obsidian_vault(name, str(folder))
        return {
            "status": "connected",
            "id": resource_id,
            "name": name,
            "vault_path": entry["vault_path"],
        }
    except ValueError as e:
        # Missing/invalid path, disallowed location, or a name clash → 400.
        raise HTTPException(status_code=400, detail=str(e))
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Error connecting Obsidian vault: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class ConnectMarginNote4Request(BaseModel):
    name: str
    db_path: str = ""
    description: str = ""


@router.post("/knowledge-bases/connect-marginnote4")
async def connect_marginnote4(payload: ConnectMarginNote4Request):
    """Register a connected MarginNote 4 library as a knowledge base.

    Creates a ``type: marginnote4`` pointer so the MarginNote capability can
    bind to it on turns where the user selects this KB. When ``db_path`` is
    omitted the capability derives a default SQLite path from the KB name.
    """
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required.")
    try:
        with _connected_kb_registration(name) as (manager, resource_id):
            entry = manager.register_marginnote4_kb(
                name,
                db_path=(payload.db_path or "").strip(),
                description=(payload.description or "").strip(),
            )
        result = {"status": "connected", "id": resource_id, "name": name}
        if entry.get("db_path"):
            result["db_path"] = entry["db_path"]
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Error connecting MarginNote 4 library: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class ProbeFolderRequest(BaseModel):
    folder_path: str
    rag_provider: str = DEFAULT_PROVIDER


class ConnectFolderRequest(BaseModel):
    name: str
    folder_path: str
    rag_provider: str = DEFAULT_PROVIDER


@router.post("/knowledge-bases/probe-folder")
async def probe_linked_folder_route(payload: ProbeFolderRequest):
    """Inspect a local folder for a ready engine index before linking it.

    Returns the probe verdict (ready index? embedding compatible? warnings?) so
    the UI can present and confirm before any registration happens. Does not
    create a knowledge base.
    """
    folder_path = (payload.folder_path or "").strip()
    if not folder_path:
        raise HTTPException(status_code=400, detail="folder_path is required.")
    try:
        folder = assert_path_allowed(folder_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    result = probe_linked_folder(str(folder), payload.rag_provider)
    return result.to_dict()


@router.post("/knowledge-bases/connect-folder")
async def connect_linked_folder_route(payload: ConnectFolderRequest):
    """Mount an existing engine index as a read-only ``linked`` knowledge base.

    Re-probes server-side (never trusts the client's verdict), then registers a
    pointer to the folder. Retrieval reads the index in place — no copy, no
    re-index. Embedding-mismatch warnings do not block the link (the user may
    switch embedding models later); a missing/invalid index does.
    """
    name = (payload.name or "").strip()
    folder_path = (payload.folder_path or "").strip()
    if not name or not folder_path:
        raise HTTPException(status_code=400, detail="Both name and folder_path are required.")
    try:
        folder = assert_path_allowed(folder_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    result = probe_linked_folder(str(folder), payload.rag_provider)
    if not result.ok:
        raise HTTPException(status_code=400, detail=result.error or "Folder is not linkable.")

    stats = {
        "embedding_model": result.embedding.index_model,
        "doc_count": result.doc_count,
    }
    try:
        with _connected_kb_registration(name) as (manager, resource_id):
            entry = manager.register_linked_kb(
                name,
                str(folder),
                result.provider,
                stats=stats,
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Error connecting linked folder: {e}")
        raise HTTPException(status_code=500, detail=str(e))

    return {
        "status": "connected",
        "id": resource_id,
        "name": name,
        "external_path": entry["external_path"],
        "rag_provider": entry["rag_provider"],
        "warnings": result.warnings,
    }


class ProbeLightRagServerRequest(BaseModel):
    server_url: str
    api_key: str = ""
    use_saved_api_key: bool = False


class ConnectLightRagServerRequest(BaseModel):
    name: str
    server_url: str
    api_key: str = ""
    search_mode: str = ""


class ProbeWeKnoraRequest(BaseModel):
    server_url: str
    api_key: str
    knowledge_base_id: str


class ConnectWeKnoraRequest(BaseModel):
    name: str
    server_url: str
    api_key: str
    knowledge_base_id: str


@router.post("/knowledge-bases/probe-lightrag-server")
async def probe_lightrag_server_route(payload: ProbeLightRagServerRequest):
    """Test-connect to an external LightRAG server before binding a KB to it.

    Returns the verdict (reachable? is it a LightRAG server? API key accepted?)
    so the UI can confirm before any registration happens. Creates nothing.
    """
    from deeptutor.services.rag.pipelines.lightrag_server.probe import probe_server

    server_url = (payload.server_url or "").strip()
    if not server_url:
        raise HTTPException(status_code=400, detail="server_url is required.")
    api_key = payload.api_key or ""
    if payload.use_saved_api_key and not api_key:
        from deeptutor.services.config import load_lightrag_server_settings
        from deeptutor.services.rag.pipelines.lightrag_server.config import normalize_base_url

        defaults = load_lightrag_server_settings()
        if normalize_base_url(defaults.get("server_url")) == normalize_base_url(server_url):
            api_key = str(defaults.get("api_key") or "")
    result = await probe_server(server_url, api_key)
    return result.to_dict()


@router.post("/knowledge-bases/connect-lightrag-server")
async def connect_lightrag_server_route(payload: ConnectLightRagServerRequest):
    """Connect an external LightRAG server as a retrieval-only knowledge base.

    Re-probes server-side (never trusts the client's verdict), then registers a
    pointer (``type: lightrag_server``). Retrieval is offloaded to the server's
    ``/query`` endpoint — no copy, no local index.
    """
    from deeptutor.services.rag.pipelines.lightrag_server.config import SUPPORTED_MODES
    from deeptutor.services.rag.pipelines.lightrag_server.probe import probe_server

    name = (payload.name or "").strip()
    server_url = (payload.server_url or "").strip()
    if not name or not server_url:
        raise HTTPException(status_code=400, detail="Both name and server_url are required.")

    api_key = payload.api_key or ""
    if not api_key:
        from deeptutor.services.config import load_lightrag_server_settings
        from deeptutor.services.rag.pipelines.lightrag_server.config import normalize_base_url

        defaults = load_lightrag_server_settings()
        if normalize_base_url(defaults.get("server_url")) == normalize_base_url(server_url):
            api_key = str(defaults.get("api_key") or "")

    result = await probe_server(server_url, api_key)
    if not result.ok:
        raise HTTPException(
            status_code=400, detail=result.error or "Could not connect to the LightRAG server."
        )

    search_mode = (payload.search_mode or "").strip().lower()
    if search_mode and search_mode not in SUPPORTED_MODES:
        search_mode = ""

    try:
        with _connected_kb_registration(name) as (manager, resource_id):
            entry = manager.register_lightrag_server_kb(
                name,
                result.base_url,
                api_key=api_key,
                search_mode=search_mode,
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Error connecting LightRAG server: {e}")
        raise HTTPException(status_code=500, detail=str(e))

    return {
        "status": "connected",
        "id": resource_id,
        "name": name,
        "server_url": entry["server_url"],
        "rag_provider": entry["rag_provider"],
    }


class ProbeMcpRequest(BaseModel):
    source: str = Field(min_length=1, max_length=512)
    repository: str = Field(default="", max_length=2048)


class ConnectMcpRequest(ProbeMcpRequest):
    name: str


@router.get("/knowledge-bases/mcp-sources")
async def list_mcp_sources():
    from deeptutor.services.rag.pipelines.mcp.source import sources

    return [{"id": s.id, "name": s.name, "catalog_entry": s.catalog} for s in sources().values()]


async def _probe_mcp(payload: ProbeMcpRequest):
    from deeptutor.services.rag.pipelines.mcp.source import SourceError, resolve

    try:
        source = resolve(payload.source)
        binding = source.binding(payload.repository.strip())
        await source.connect()
        return binding
    except SourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/knowledge-bases/probe-mcp")
async def probe_mcp_route(payload: ProbeMcpRequest):
    await _probe_mcp(payload)
    return {"ok": True}


@router.post("/knowledge-bases/connect-mcp")
async def connect_mcp_route(payload: ConnectMcpRequest):
    name = payload.name.strip()
    try:
        with _connected_kb_registration(name) as (manager, resource_id):
            binding = await _probe_mcp(payload)
            manager.register_mcp_kb(name, **binding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "connected", "id": resource_id, "name": name, "rag_provider": "mcp"}


@router.post("/knowledge-bases/probe-weknora", dependencies=[Depends(require_admin)])
async def probe_weknora_route(payload: ProbeWeKnoraRequest):
    """Validate a WeKnora server and knowledge-base binding without registering."""
    from deeptutor.services.rag.pipelines.weknora.probe import probe_weknora

    server_url = (payload.server_url or "").strip()
    knowledge_base_id = (payload.knowledge_base_id or "").strip()
    if not server_url or not knowledge_base_id:
        raise HTTPException(
            status_code=400,
            detail="Both server_url and knowledge_base_id are required.",
        )
    result = await probe_weknora(
        server_url,
        payload.api_key or "",
        knowledge_base_id,
    )
    return result.to_dict()


@router.post("/knowledge-bases/connect-weknora", dependencies=[Depends(require_admin)])
async def connect_weknora_route(payload: ConnectWeKnoraRequest):
    """Connect a self-hosted WeKnora knowledge base for retrieval only."""
    from deeptutor.services.rag.pipelines.weknora.probe import probe_weknora

    name = (payload.name or "").strip()
    server_url = (payload.server_url or "").strip()
    knowledge_base_id = (payload.knowledge_base_id or "").strip()
    if not name or not server_url or not knowledge_base_id:
        raise HTTPException(
            status_code=400,
            detail="name, server_url, and knowledge_base_id are required.",
        )

    result = await probe_weknora(
        server_url,
        payload.api_key or "",
        knowledge_base_id,
    )
    if not result.ok:
        raise HTTPException(
            status_code=400,
            detail=result.error or "Could not connect to the WeKnora knowledge base.",
        )

    try:
        with _connected_kb_registration(name) as (manager, resource_id):
            entry = manager.register_weknora_kb(
                name,
                result.base_url,
                payload.api_key or "",
                result.knowledge_base_id,
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Error connecting WeKnora knowledge base: {e}")
        raise HTTPException(status_code=500, detail=str(e))

    return {
        "status": "connected",
        "id": resource_id,
        "name": name,
        "server_url": entry["server_url"],
        "knowledge_base_id": entry["knowledge_base_id"],
        "rag_provider": entry["rag_provider"],
    }


class ListImaRequest(BaseModel):
    # Empty means "use the account-level credentials from the engine settings",
    # so the connect flow never has to re-send what is already stored.
    client_id: str = ""
    api_key: str = ""
    cursor: str = ""
    # IMA documents this call's page size as 1..50; the picker asks for one
    # screenful and pages for the rest.
    limit: int = Field(default=20, ge=1, le=MAX_PAGE_LIMIT)


class ImaKnowledgeBaseSummary(BaseModel):
    id: str
    name: str
    description: str | None = None


class ListImaResponse(BaseModel):
    knowledge_bases: list[ImaKnowledgeBaseSummary]
    next_cursor: str
    is_end: bool


def _resolve_ima_credentials(client_id: str, api_key: str) -> ImaCredentials:
    """A request's credentials, falling back to the account-level pair.

    A request that supplies only one half is not silently completed from the
    account pair: mixing two accounts' halves would fail at IMA with a confusing
    verdict.
    """
    supplied = ImaCredentials(client_id=(client_id or "").strip(), api_key=(api_key or "").strip())
    if supplied.client_id or supplied.api_key:
        return supplied
    return get_account_credentials()


@router.post("/knowledge-bases/list-ima", response_model=ListImaResponse)
async def list_ima_route(payload: ListImaRequest):
    """List IMA knowledge bases without storing or echoing credentials."""
    credentials = _resolve_ima_credentials(payload.client_id, payload.api_key)
    if not credentials.complete:
        raise HTTPException(status_code=400, detail="Client ID and API key are required.")

    client = ImaClient(
        ImaConfig(
            client_id=credentials.client_id,
            api_key=credentials.api_key,
            knowledge_base_id="",
        )
    )
    try:
        return await client.search_knowledge_bases(
            query="",
            cursor=payload.cursor.strip(),
            limit=payload.limit,
        )
    except ImaAuthError:
        raise HTTPException(status_code=401, detail="IMA rejected the supplied credentials.")
    except ImaRateLimitError:
        raise HTTPException(status_code=429, detail="IMA rate limit reached. Try again shortly.")
    except ImaAPIError:
        raise HTTPException(status_code=502, detail="IMA returned an invalid response.")
    except Exception:
        raise HTTPException(status_code=502, detail="Could not reach Tencent IMA.")


class ProbeImaRequest(BaseModel):
    client_id: str = ""
    api_key: str = ""
    knowledge_base_id: str


class ConnectImaRequest(BaseModel):
    name: str
    client_id: str = ""
    api_key: str = ""
    knowledge_base_id: str


class KiwixConnectionRequest(BaseModel):
    server_url: str
    zim_name: str


class ConnectKiwixRequest(KiwixConnectionRequest):
    name: str


@router.get("/knowledge-bases/kiwix-catalog", dependencies=[Depends(require_admin)])
async def list_kiwix_catalog(
    server_url: str = Query(min_length=1, max_length=2048),
    q: str = Query(default="", max_length=100),
) -> dict[str, Any]:
    """List exact ZIM names from legacy OPDS; v2 can omit loaded archives."""
    from deeptutor.services.rag.pipelines.kiwix.client import KiwixClient, KiwixError

    try:
        archives = await KiwixClient.list_archives(server_url, q)
    except KiwixError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "archives": [{"zim_name": archive.zim_name, "title": archive.title} for archive in archives]
    }


@router.post("/knowledge-bases/probe-kiwix", dependencies=[Depends(require_admin)])
async def probe_kiwix_route(payload: KiwixConnectionRequest) -> dict[str, Any]:
    """Verify that one archive is readable without copying its ZIM file."""
    from deeptutor.services.rag.pipelines.kiwix.client import KiwixClient, KiwixError

    try:
        client = KiwixClient(payload.server_url, payload.zim_name)
        title = await client.probe()
    except KiwixError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "zim_name": client.zim_name, "title": title}


@router.post("/knowledge-bases/connect-kiwix", dependencies=[Depends(require_admin)])
async def connect_kiwix_route(payload: ConnectKiwixRequest) -> dict[str, Any]:
    """Bind a KB to a kiwix-serve archive; no ingest or index is created."""
    from deeptutor.services.rag.pipelines.kiwix.client import KiwixClient, KiwixError

    try:
        client = KiwixClient(payload.server_url, payload.zim_name)
        title = await client.probe()
        with _connected_kb_registration(payload.name) as (manager, resource_id):
            entry = manager.register_kiwix_kb(
                payload.name,
                client.base_url,
                client.zim_name,
                zim_title=title,
            )
    except (KiwixError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "connected",
        "id": resource_id,
        "name": payload.name,
        "zim_name": entry["zim_name"],
        "title": entry["zim_title"],
        "rag_provider": entry["rag_provider"],
    }


@router.get("/knowledge-bases/kiwix-articles")
async def search_kiwix_articles(
    kb_ref: str = Query(min_length=1, max_length=300),
    q: str = Query(min_length=1, max_length=500),
) -> dict[str, Any]:
    """List bounded article matches for Knowledge Center and Reading import."""
    from deeptutor.multi_user.knowledge_access import resolve_kb_metadata
    from deeptutor.tools.rag_tool import rag_search

    entry = resolve_kb_metadata(kb_ref)
    if not entry or entry.get("type") != "kiwix":
        raise HTTPException(status_code=404, detail="Kiwix knowledge base not found.")
    result = await rag_search(q, kb_ref, top_k=10)
    if result.get("error_type"):
        raise HTTPException(status_code=502, detail=result.get("answer") or "Kiwix search failed.")
    return {
        "articles": [
            {
                "title": source.get("title") or "",
                "article_path": source.get("article_path") or "",
                "excerpt": str(source.get("content") or "")[:500],
            }
            for source in result.get("sources") or []
            if isinstance(source, dict) and source.get("article_path")
        ]
    }


@router.post("/knowledge-bases/probe-ima")
async def probe_ima_route(payload: ProbeImaRequest):
    """Test-connect to a Tencent IMA knowledge base before binding a KB to it.

    Returns the verdict (credentials accepted? does the library id resolve, and
    what is it called?) so the UI can confirm before any registration happens.
    Creates nothing.
    """
    from deeptutor.services.rag.pipelines.ima.probe import probe_knowledge_base

    credentials = _resolve_ima_credentials(payload.client_id, payload.api_key)
    result = await probe_knowledge_base(
        credentials.client_id,
        credentials.api_key,
        payload.knowledge_base_id,
    )
    return result.to_dict()


@router.post("/knowledge-bases/connect-ima")
async def connect_ima_route(payload: ConnectImaRequest):
    """Connect a Tencent IMA knowledge base as a retrieval-only knowledge base.

    Re-probes server-side (never trusts the client's verdict), then registers a
    pointer (``type: ima``). Retrieval is offloaded to IMA's ``search_knowledge``
    OpenAPI — no copy, no local index.

    Credentials the request omits come from the account-level settings and are
    *not* copied onto the KB, so rotating them there keeps this KB working.
    """
    from deeptutor.services.rag.pipelines.ima.probe import probe_knowledge_base

    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Knowledge base name is required.")

    overrides = ImaCredentials(
        client_id=payload.client_id.strip(),
        api_key=payload.api_key.strip(),
    )
    credentials = _resolve_ima_credentials(payload.client_id, payload.api_key)
    result = await probe_knowledge_base(
        credentials.client_id,
        credentials.api_key,
        payload.knowledge_base_id,
    )
    if not result.ok:
        raise HTTPException(
            status_code=400,
            detail=result.error or "Could not connect to the IMA knowledge base.",
        )

    try:
        with _connected_kb_registration(name) as (manager, resource_id):
            entry = manager.register_ima_kb(
                name,
                overrides.client_id,
                overrides.api_key,
                payload.knowledge_base_id,
                description=result.description or "",
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (HTTPException, AccessError):
        raise
    except Exception as exc:
        # Never echo or log an upstream message from this credential-bearing
        # flow. The exception class is enough for server-side diagnosis.
        logger.error("Error connecting IMA knowledge base (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Could not connect the IMA knowledge base.")

    return {
        "status": "connected",
        "id": resource_id,
        "name": name,
        "knowledge_base_id": entry["knowledge_base_id"],
        "rag_provider": entry["rag_provider"],
    }


def _resource_knowledge_bases() -> list[KnowledgeBaseInfo]:
    result = []
    defaults: dict[Path, str] = {}
    for access in list_visible_kb_access():
        try:
            resource = resolve_kb(access["id"])
            manager = manager_for_resource(resource)
            if manager.base_dir not in defaults:
                # Use the full catalog even for a filtered view. None would trigger
                # another lookup in get_info, and an empty name cannot be a KB.
                defaults[manager.base_dir] = manager.get_default() or ""
            info = manager.get_info(
                resource.name, refresh_config=False, default_name=defaults[manager.base_dir]
            )
            result.append(
                KnowledgeBaseInfo(
                    **{
                        **info,
                        "id": resource.id,
                        "name": resource.name,
                        "is_default": info.get("is_default", False),
                        "statistics": info.get("statistics", {}),
                        "source": resource.source,
                        "assigned": resource.assigned,
                        "read_only": resource.read_only,
                        "provenance_label": access.get("provenance_label", ""),
                    }
                )
            )
        except (HTTPException, ValueError, OSError):
            result.append(
                KnowledgeBaseInfo(
                    id=access["id"],
                    name=access["name"],
                    is_default=False,
                    statistics={},
                    status="unavailable",
                    available=False,
                    read_only=access.get("read_only", False),
                    provenance_label=access.get("provenance_label", ""),
                )
            )
    return result


@router.get("/knowledge-bases", response_model=list[KnowledgeBaseInfo])
async def list_knowledge_bases():
    """Disk probes must not block the async worker or its other requests (#1711)."""
    return await asyncio.to_thread(_list_knowledge_bases)


def _list_knowledge_bases():
    """List all available knowledge bases with their details."""
    from deeptutor.services.workspace.context import current_workspace_id
    from deeptutor.services.workspace.knowledge import library_request
    from deeptutor.services.workspace.resources import current_resources

    if (
        library_request.get()
        or current_resources().knowledge_bases is not None
        or current_workspace_id()
    ):
        return _resource_knowledge_bases()
    try:
        manager = get_kb_manager()
        kb_names = manager.list_knowledge_bases()
        default_name = manager.get_default(available_names=kb_names)
        access_items = list_visible_kb_access()
        access_by_id = {str(item.get("id") or ""): item for item in access_items}
        own_prefix = "admin:kb:" if get_current_user().is_admin else "user:kb:"

        logger.debug(f"Found {len(kb_names)} knowledge bases: {kb_names}")

        result = []
        errors = []

        for name in kb_names:
            try:
                info = manager.get_info(
                    name,
                    refresh_config=False,
                    default_name=default_name,
                )
                logger.debug(f"Successfully got info for KB '{name}': {info.get('statistics', {})}")
                result.append(
                    KnowledgeBaseInfo(
                        id=f"{own_prefix}{info['name']}",
                        name=info["name"],
                        is_default=info["is_default"],
                        statistics=info.get("statistics", {}),
                        metadata=info.get("metadata"),
                        path=info.get("path"),
                        status=info.get("status"),
                        progress=info.get("progress"),
                        source="admin" if get_current_user().is_admin else "user",
                        assigned=False,
                        read_only=False,
                        provenance_label=access_by_id.get(f"{own_prefix}{info['name']}", {}).get(
                            "provenance_label"
                        ),
                    )
                )
            except Exception as e:
                error_msg = f"Error getting info for KB '{name}': {e}"
                errors.append(error_msg)
                logger.warning(f"{error_msg}\n{traceback.format_exc()}")
                try:
                    kb_dir = manager.base_dir / name
                    if kb_dir.exists():
                        logger.debug(f"KB '{name}' directory exists, creating error fallback info")
                        fallback_progress = {
                            "stage": "error",
                            "message": "Failed to load knowledge base info.",
                            "error": error_msg,
                        }
                        result.append(
                            KnowledgeBaseInfo(
                                id=f"{own_prefix}{name}",
                                name=name,
                                is_default=name == default_name,
                                statistics={
                                    "raw_documents": 0,
                                    "images": 0,
                                    "content_lists": 0,
                                    "rag_initialized": False,
                                },
                                metadata={"name": name, "last_error": error_msg},
                                path=str(kb_dir),
                                status="error",
                                progress=fallback_progress,
                                source="admin" if get_current_user().is_admin else "user",
                            )
                        )
                except Exception as fallback_err:
                    logger.error(f"Fallback also failed for KB '{name}': {fallback_err}")

        if errors and not result:
            error_detail = f"Failed to load knowledge bases. Errors: {'; '.join(errors)}"
            logger.error(error_detail)
            raise HTTPException(status_code=500, detail=error_detail)

        if errors:
            logger.warning(
                f"Some KBs had errors, returning {len(result)} results. Errors: {errors}"
            )

        logger.debug(f"Returning {len(result)} knowledge bases")
        if not get_current_user().is_admin:
            assigned_snapshots: dict[str, str | None] = {}
            own_ids = {item.id for item in result}
            for access in access_items:
                if access.get("source") != "admin" or access.get("id") in own_ids:
                    continue
                if not access.get("available", True):
                    result.append(
                        KnowledgeBaseInfo(
                            id=str(access.get("id") or ""),
                            name=str(access.get("name") or ""),
                            is_default=False,
                            statistics={},
                            metadata={},
                            path=None,
                            status="unavailable",
                            progress=None,
                            source="admin",
                            assigned=True,
                            read_only=True,
                            provenance_label=str(access.get("provenance_label") or ""),
                            available=False,
                        )
                    )
                    continue
                resource = resolve_kb(str(access.get("id") or access.get("name") or ""))
                assigned_manager = manager_for_resource(resource)
                try:
                    manager_key = str(assigned_manager.base_dir.resolve())
                    if manager_key not in assigned_snapshots:
                        assigned_names = assigned_manager.list_knowledge_bases()
                        assigned_snapshots[manager_key] = assigned_manager.get_default(
                            available_names=assigned_names
                        )
                    info = assigned_manager.get_info(
                        resource.name,
                        refresh_config=False,
                        default_name=assigned_snapshots[manager_key],
                    )
                    result.append(
                        KnowledgeBaseInfo(
                            id=resource.id,
                            name=info["name"],
                            is_default=False,
                            statistics=info.get("statistics", {}),
                            metadata=info.get("metadata"),
                            path=None,
                            status=info.get("status"),
                            progress=info.get("progress"),
                            source="admin",
                            assigned=True,
                            read_only=True,
                            provenance_label=str(access.get("provenance_label") or ""),
                        )
                    )
                except Exception as exc:
                    error_msg = f"Error getting assigned KB '{resource.name}': {exc}"
                    result.append(
                        KnowledgeBaseInfo(
                            id=resource.id,
                            name=resource.name,
                            is_default=False,
                            statistics={},
                            metadata={"name": resource.name, "last_error": error_msg},
                            status="error",
                            progress={
                                "stage": "error",
                                "message": "Failed to load assigned knowledge base info.",
                                "error": error_msg,
                            },
                            source="admin",
                            assigned=True,
                            read_only=True,
                            provenance_label=str(access.get("provenance_label") or ""),
                        )
                    )
        return result
    except (HTTPException, AccessError):
        raise
    except KnowledgeBaseCatalogError as e:
        logger.error("Unreadable knowledge base catalog: %s", e.__cause__)
        raise HTTPException(status_code=500, detail=str(e)) from e
    except Exception as e:
        error_msg = f"Error listing knowledge bases: {e}"
        logger.error(f"{error_msg}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail=f"Failed to list knowledge bases: {e!s}")


@router.get(
    "/knowledge-bases/list",
    response_model=list[KnowledgeBaseInfo],
    include_in_schema=False,
)
async def list_knowledge_bases_proxy_alias():
    """Proxy-safe alias for the KB list.

    The collection URL is reserved by the frontend's streaming multipart
    create route, which bypasses Next's request-buffering proxy. Browser list
    requests use this path so GET traffic can use the normal backend rewrite.
    """
    return await list_knowledge_bases()


@router.get("/knowledge-bases/{kb_name}")
async def get_knowledge_base_details(kb_name: str):
    """Get detailed info for a specific KB."""
    try:
        resource = resolve_kb(kb_name)
        manager = manager_for_resource(resource)
        info = manager.get_info(resource.name)
        info.update(
            {
                "id": resource.id,
                "source": resource.source,
                "assigned": resource.assigned,
                "read_only": resource.read_only,
            }
        )
        if resource.assigned:
            info.pop("path", None)
        return info
    except (HTTPException, AccessError):
        raise
    except (HTTPException, AccessError):
        raise
    except ValueError:
        raise HTTPException(status_code=404, detail=f"Knowledge base '{kb_name}' not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _resolve_kb_raw_dir(kb_name: str, *, allow_unsupported: bool = False) -> Path | None:
    """Resolve a KB's managed ``raw/`` directory without inventing one.

    Connected KBs are external-resource pointers and intentionally have no
    DeepTutor-managed raw directory.  File listing treats that as an empty
    collection for backwards compatibility; endpoints that require a local
    file receive an explicit conflict response.
    """
    manager = _overridden_kb_manager()
    if manager is not None:
        resolved_name = _resolve_registered_kb_name(manager, kb_name)
    else:
        resource = resolve_kb(kb_name)
        manager = manager_for_resource(resource)
        resolved_name = resource.name

    kb_entry = _load_kb_entry_or_404(manager, resolved_name)
    if not supports_local_raw_files(kb_entry):
        if allow_unsupported:
            return None
        raise HTTPException(
            status_code=409,
            detail=(
                f"Knowledge base '{resolved_name}' is connected to an external resource "
                "and has no local files."
            ),
        )

    kb_path = manager.get_knowledge_base_path(resolved_name)
    return kb_path / "raw"


def _resolve_raw_file_or_404(raw_dir: Path, filename: str, *, exact: bool = False) -> Path:
    """Resolve a raw KB file within ``raw_dir`` while preventing traversal outside it.

    Reads fall back to a unique NFC-equivalent spelling. Destructive callers
    pass ``exact=True``: once the named file is gone, a retried request must
    not reach a different document that only looks the same.
    """
    if not raw_dir.exists():
        raise HTTPException(status_code=404, detail="File not found")

    raw_resolved = raw_dir.resolve()
    target = (raw_dir / filename).resolve()
    try:
        target.relative_to(raw_resolved)
    except ValueError:
        raise HTTPException(status_code=403, detail="Access denied")

    if exact:
        _existing_rel_path(raw_dir, filename, exact=True)
    elif not target.exists():
        target = _safe_join_raw(raw_dir, _existing_rel_path(raw_dir, filename))
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    return target


def _resolve_kb_raw_file_or_404(kb_name: str, filename: str) -> Path:
    """Resolve a raw KB file while preventing traversal outside raw/."""
    raw_dir = _resolve_kb_raw_dir(kb_name)
    assert raw_dir is not None  # allow_unsupported=False guarantees a path
    return _resolve_raw_file_or_404(raw_dir, filename)


@router.get("/knowledge-bases/{kb_name}/ima-files")
async def list_ima_kb_files(
    kb_name: str,
    folder_id: Annotated[str, Query(max_length=512)] = "",
    cursor: Annotated[str, Query(max_length=4096)] = "",
):
    """Browse one page of a connected IMA library using its stored credentials."""
    resource = resolve_kb(kb_name)
    entry = _load_kb_entry_or_404(manager_for_resource(resource), resource.name)
    if entry.get("type") != IMA_KB_TYPE:
        raise HTTPException(status_code=409, detail="This knowledge base is not connected to IMA.")
    try:
        config = resolve_kb_config(entry)
        page = await ImaClient(config, timeout=10.0).get_knowledge_list(
            folder_id=folder_id, cursor=cursor, limit=MAX_PAGE_LIMIT
        )
    except ImaNotConfiguredError as exc:
        raise HTTPException(
            status_code=409, detail="Configure IMA credentials to browse files."
        ) from exc
    except ImaAuthError as exc:
        raise HTTPException(status_code=403, detail="IMA denied access to this library.") from exc
    except ImaRateLimitError as exc:
        raise HTTPException(
            status_code=429, detail="IMA rate limit reached. Try again shortly."
        ) from exc
    except (ImaAPIError, httpx.RequestError) as exc:
        raise HTTPException(
            status_code=502, detail="Could not read files from Tencent IMA."
        ) from exc

    return {
        "folders": [{"id": folder.folder_id, "name": folder.name} for folder in page.folders],
        "files": [
            {"id": doc.media_id, "name": doc.title} for doc in page.documents if doc.media_id
        ],
        "next_cursor": "" if page.is_end or page.next_cursor == cursor else page.next_cursor,
    }


@router.get("/knowledge-bases/{kb_name}/files")
async def list_kb_raw_files(kb_name: str):
    """List raw documents under <kb>/raw/, recursing into folders.

    ``name`` is the POSIX path relative to ``raw/`` so the web client can
    rebuild the folder tree. Folders (including empty ones) are returned as
    ``type: "folder"`` entries so user-created/uploaded structure shows even
    before it holds any files. Folders are purely organizational and have no
    effect on indexing or retrieval.
    """
    raw_dir = _resolve_kb_raw_dir(kb_name, allow_unsupported=True)
    if raw_dir is None:
        return {"files": []}
    if not raw_dir.exists() or not raw_dir.is_dir():
        return {"files": []}

    files = []
    for entry in sorted(raw_dir.rglob("*"), key=lambda p: str(p).lower()):
        rel = entry.relative_to(raw_dir).as_posix()
        if entry.is_dir():
            files.append({"name": rel, "type": "folder"})
            continue
        if not entry.is_file():
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        media_type, _ = mimetypes.guess_type(entry.name)
        files.append(
            {
                "name": rel,
                "type": "file",
                "size": stat.st_size,
                "modified": stat.st_mtime,
                "mime_type": media_type,
            }
        )
    return {"files": files}


class CreateFolderPayload(BaseModel):
    path: str


class MoveFilePayload(BaseModel):
    source: str
    dest_folder: str = ""


@router.post("/knowledge-bases/{kb_name}/folders")
async def create_kb_folder(kb_name: str, payload: CreateFolderPayload):
    """Create an (organizational) folder under <kb>/raw/. No retrieval effect."""
    manager, kb_name, _ = _writable_kb(kb_name)
    _assert_kb_writable_or_409(kb_name, _load_kb_entry_or_404(manager, kb_name))
    raw_dir = manager.get_knowledge_base_path(kb_name) / "raw"
    return await asyncio.to_thread(_create_kb_folder_locked, raw_dir, payload.path)


def _create_kb_folder_locked(raw_dir: Path, path: str):
    with _kb_upload_lock(raw_dir):
        subdir = _sanitize_rel_subdir(path)
        if not subdir:
            raise HTTPException(status_code=400, detail="Folder name is required")
        subdir = _existing_rel_path(raw_dir, subdir)
        target = _safe_join_raw(raw_dir, subdir)
        target.mkdir(parents=True, exist_ok=True)
        return {"status": "ok", "path": _existing_rel_path(raw_dir, subdir)}


@router.post("/knowledge-bases/{kb_name}/files/move")
async def move_kb_file(kb_name: str, payload: MoveFilePayload):
    """Move a file/folder between organizational folders under ``raw/``.

    Moving never re-indexes: after relocating the filesystem entry, stored
    document paths (``file_hashes``, visual assets, ``source_pages.json``,
    ``docstore.json``, and any persisted BM25 corpus) are updated in place.
    """
    manager, kb_name, _ = _writable_kb(kb_name)
    _assert_kb_writable_or_409(kb_name, _load_kb_entry_or_404(manager, kb_name))
    kb_dir = manager.get_knowledge_base_path(kb_name)
    return await asyncio.to_thread(_move_kb_file_with_ownership, kb_dir, payload)


def _move_kb_file_with_ownership(kb_dir: Path, payload: MoveFilePayload):
    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import IndexingPolicyError
    from deeptutor.services.rag.pipelines.lightrag.write_lock import write_ownership

    try:
        with (
            write_ownership(kb_dir),
            _kb_upload_lock(kb_dir / "raw"),
            VisualAssetStore(kb_dir).transaction(),
        ):
            return _move_indexed_kb_file(kb_dir, payload)
    except IndexingPolicyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _move_indexed_kb_file(kb_dir: Path, payload: MoveFilePayload):
    from deeptutor.services.file_io import atomic_write_json

    raw_dir = kb_dir / "raw"

    source_rel = _normalize_source_rel_path(payload.source)
    if not source_rel:
        raise HTTPException(status_code=400, detail="Source path is required")
    requested_dest = _sanitize_rel_subdir(payload.dest_folder)
    journal = kb_dir / ".pending-raw-move.json"
    pending = json.loads(journal.read_text(encoding="utf-8")) if journal.exists() else None
    request = {"source": source_rel, "dest_folder": requested_dest}
    if pending is not None and pending.get("request") == request:
        source_rel = pending["source"]
        dest_folder = Path(pending["destination"]).parent.as_posix()
        if dest_folder == ".":
            dest_folder = ""
    elif (
        pending is not None
        and "request" not in pending
        and pending.get("source") == source_rel
        and Path(pending["destination"]).parent.as_posix() == (requested_dest or ".")
    ):
        dest_folder = requested_dest
    else:
        # A fresh move names its source exactly. Once that path is gone, a
        # retry must not pick a sibling that differs only in Unicode form.
        dest_folder = _existing_rel_path(raw_dir, requested_dest)
    try:
        src = _safe_join_raw(raw_dir, source_rel)
        source_exists = src.exists()
    except OSError as exc:
        if exc.errno == errno.ENAMETOOLONG:
            raise HTTPException(status_code=404, detail="Source not found") from exc
        raise
    if pending is None and source_exists:
        _existing_rel_path(raw_dir, source_rel, exact=True)

    dest_dir = _safe_join_raw(raw_dir, dest_folder) if dest_folder else raw_dir.resolve()
    dest = dest_dir / src.name

    if dest.resolve() == src.resolve():
        if not src.exists():
            raise HTTPException(status_code=404, detail="Source not found")
        return {"status": "ok", "path": source_rel}
    if src.is_dir() and dest_dir.resolve().is_relative_to(src.resolve()):
        raise HTTPException(status_code=400, detail="Cannot move a folder into itself")
    new_rel = dest.relative_to(raw_dir.resolve()).as_posix()
    if pending is not None and (
        pending.get("source") != source_rel
        or pending.get("destination") != new_rel
        or ("request" in pending and pending["request"] != request)
    ):
        raise HTTPException(status_code=409, detail="Retry the unfinished file move first")
    if src.exists():
        if dest.exists():
            raise HTTPException(status_code=409, detail="Destination already exists")
        dest_dir.mkdir(parents=True, exist_ok=True)
        if pending is None:
            # A newly created parent may have a different on-disk spelling.
            dest = _created_path(raw_dir.resolve(), dest_dir) / src.name
            new_rel = dest.relative_to(raw_dir.resolve()).as_posix()
            atomic_write_json(
                journal, {"source": source_rel, "destination": new_rel, "request": request}
            )
        shutil.move(str(src), str(dest))
    elif pending is None or not dest.exists():
        raise HTTPException(status_code=404, detail="Source not found")

    # Each index rewrite maps old to new and can be resumed after a partial write.
    relocate_raw_document_metadata(kb_dir, source_rel, new_rel)
    journal.unlink()
    return {"status": "ok", "path": new_rel}


@router.get("/knowledge-bases/{kb_name}/file-preview-text/{filename:path}")
async def serve_kb_raw_file_text_preview(kb_name: str, filename: str):
    """Serve extracted plain text for a raw KB document preview."""
    target = _resolve_kb_raw_file_or_404(kb_name, filename)
    try:
        extraction_kwargs = {
            "max_bytes": DocumentValidator.MAX_FILE_SIZE,
            "max_chars": MAX_EXTRACTED_CHARS_PER_DOC,
        }
        if extract_text_from_path is _DEFAULT_EXTRACT_TEXT_FROM_PATH:
            text = await extract_text_from_path_isolated(target, **extraction_kwargs)
        else:
            # Preserve the router's long-standing monkeypatch/integration seam.
            text = await asyncio.to_thread(extract_text_from_path, target, **extraction_kwargs)
    except DocumentExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=404, detail="File not found") from exc

    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")


@router.get("/knowledge-bases/{kb_name}/files/{filename:path}")
async def serve_kb_raw_file(kb_name: str, filename: str):
    """Serve a single raw document for inline preview / download.

    Resolution is sandboxed to the KB's raw/ directory; any path that
    escapes via traversal yields 403.
    """
    target = _resolve_kb_raw_file_or_404(kb_name, filename)
    media_type, _ = mimetypes.guess_type(target.name)
    return FileResponse(
        target,
        media_type=media_type or "application/octet-stream",
        filename=target.name,
        content_disposition_type="inline",
        headers=inline_file_sandbox_headers(target.name),
    )


@router.get("/knowledge-bases/{kb_name}/visual-assets/{asset_id}")
async def serve_kb_visual_asset(kb_name: str, asset_id: str):
    """Serve a verified source image from an access checked local KB."""
    raw_dir = _resolve_kb_raw_dir(kb_name)
    assert raw_dir is not None

    def read_current_asset():
        from deeptutor.services.rag.source_visuals import source_state

        store = VisualAssetStore(raw_dir.parent)
        with store.transaction():
            loaded = store.read(asset_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail="Visual asset not found")
            record, data = loaded
            if source_state(raw_dir.parent, record) in {"changed", "missing"}:
                raise HTTPException(
                    status_code=409,
                    detail="The referenced source changed or is missing. Select its current version explicitly.",
                )
            return record, data

    try:
        record, data = await asyncio.to_thread(read_current_asset)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Visual asset not found") from exc
    return Response(
        content=data,
        media_type=record["mime_type"],
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/knowledge-bases/{kb_name}/visual-coverage")
async def kb_visual_coverage(
    kb_name: str,
    source_path: str = "",
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
):
    from deeptutor.services.rag.visual_coverage import coverage_overview

    raw_dir = _resolve_kb_raw_dir(kb_name)
    assert raw_dir is not None
    try:
        return await asyncio.to_thread(
            coverage_overview, raw_dir.parent, source_path=source_path, offset=offset, limit=limit
        )
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail="Visual coverage is unreadable; original evidence files have been preserved.",
        ) from exc


@router.get("/knowledge-bases/{kb_name}/source-page")
async def kb_source_page(
    kb_name: str,
    source_path: str,
    page: int = Query(..., ge=1),
    source_hash: str = "",
    region: str = "",
):
    from deeptutor.services.rag.source_visuals import page_image

    raw_dir = _resolve_kb_raw_dir(kb_name)
    assert raw_dir is not None
    try:
        crop = [float(value) for value in region.split(",")] if region else None
        record, image = await asyncio.to_thread(
            page_image, raw_dir.parent, source_path, page, expected_hash=source_hash, region=crop
        )
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=image,
        media_type=record["mime_type"],
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Source-Document-ID": record["source_document_id"],
        },
    )


@router.delete("/knowledge-bases/{kb_name}/files/{filename:path}")
async def delete_kb_file(kb_name: str, filename: str):
    """Remove a single raw document from a knowledge base.

    Unlike deleting the whole KB, this works while the KB is in an *error*
    state — that is the point: a file that failed to parse (e.g. one that
    exceeds the cloud parser's page limit) can be dropped without deleting and
    rebuilding everything. Connected (read-only) and legacy KBs are still
    rejected. For compatible indexes the document is pruned immediately.
    Otherwise, was_indexed tells the caller whether a re-index is needed.
    """
    manager, resolved_name, base_dir = _writable_kb(kb_name)
    lease = await _claim_kb_worker(base_dir, resolved_name)
    try:
        kb_entry = _load_kb_entry_or_404(manager, resolved_name)
        _assert_kb_writable_or_409(resolved_name, kb_entry)
        provider = _validate_registered_provider(kb_entry.get("rag_provider") or DEFAULT_PROVIDER)
        # Serialize with uploads through publication, even if the request is cancelled.
        return await lease.remove(
            _delete_kb_file_locked,
            Path(manager.get_knowledge_base_path(resolved_name)),
            filename,
            provider,
            resolved_name,
            str(base_dir),
            kb_entry,
        )
    finally:
        lease.close()


def _stage_llamaindex_prune(
    kb_dir: Path, kb_name: str, base_dir: str, rel_path: str, kb_entry: dict[str, Any] | None
):
    from deeptutor.services.rag.embedding_binding import entry_signature
    from deeptutor.services.rag.factory import get_pipeline
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    if isinstance(kb_entry, dict) and kb_entry.get("embedding_selection"):
        try:
            sig = entry_signature(kb_entry, kb_dir=kb_dir)
        except (OSError, ValueError):
            return None
        if sig is None:
            return None
        pipeline = LlamaIndexPipeline(kb_base_dir=base_dir, signature_provider=lambda: sig)
    else:
        pipeline = get_pipeline(DEFAULT_PROVIDER, kb_base_dir=base_dir)
    return asyncio.run(pipeline.stage_remove_document(kb_name, rel_path))


def _delete_kb_file_locked(
    kb_dir: Path,
    filename: str,
    provider: str,
    kb_name: str,
    base_dir: str,
    kb_entry: dict[str, Any] | None = None,
):
    from contextlib import ExitStack

    from deeptutor.knowledge.indexing_run import IndexingBusyError, indexing_lease
    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import IndexingPolicyError
    from deeptutor.services.rag.pipelines.lightrag.write_lock import write_ownership
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import IndexingStallError

    try:
        with ExitStack() as stack:
            if provider == DEFAULT_PROVIDER:
                stack.enter_context(write_ownership(kb_dir))
                # CLI uploads take this lease before selecting the index to append to.
                if not kb_dir.is_dir():
                    raise HTTPException(status_code=404, detail="File not found")
                stack.enter_context(indexing_lease(kb_dir))
            stack.enter_context(_kb_upload_lock(kb_dir / "raw"))
            target = _resolve_raw_file_or_404(kb_dir / "raw", filename, exact=True)
            staged_prune = None
            if provider in {PAGEINDEX_PROVIDER, PAGEINDEX_OSS_PROVIDER}:
                from deeptutor.services.rag.factory import get_pipeline

                asyncio.run(
                    get_pipeline(provider, kb_base_dir=base_dir).remove_document(
                        kb_name, target.name
                    )
                )
            elif provider == DEFAULT_PROVIDER:
                rel_path = target.resolve().relative_to((kb_dir / "raw").resolve()).as_posix()
                try:
                    staged_prune = _stage_llamaindex_prune(
                        kb_dir, kb_name, base_dir, rel_path, kb_entry
                    )
                except IndexingStallError:
                    raise
                except Exception as exc:
                    raise HTTPException(
                        status_code=500,
                        detail=f"Failed to remove document from index: {exc}",
                    ) from exc

            try:
                removal = remove_raw_document(kb_dir, target)
                vectors_removed = False
                if staged_prune is not None:
                    try:
                        staged_prune.commit()
                        vectors_removed = True
                    except Exception as exc:
                        logger.warning(
                            "Removed raw file '%s' from KB '%s' but failed to publish pruned index; "
                            "preserving previous index version for re-index: %s",
                            removal.rel_path,
                            kb_name,
                            exc,
                        )
                return {
                    "status": "ok",
                    "path": removal.rel_path,
                    "was_indexed": (
                        (staged_prune is not None or removal.was_indexed) and not vectors_removed
                    ),
                }
            finally:
                if staged_prune is not None:
                    staged_prune.abort()
    except (IndexingBusyError, IndexingPolicyError, IndexingStallError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _delete_kb(kb_name: str) -> dict[str, str]:
    """Delete ``kb_name``, whichever route addressed it."""
    from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE

    try:
        manager, resolved_name, _ = _writable_kb(kb_name)
        meta = manager.get_metadata(resolved_name) if hasattr(manager, "get_metadata") else None
        if isinstance(meta, dict) and meta.get("type") == SUBAGENT_KB_TYPE:
            success = manager.delete_knowledge_base(
                resolved_name,
                confirm=True,
                expected_type=SUBAGENT_KB_TYPE,
                expected_connection_id=meta.get("connection_id"),
            )
        elif isinstance(meta, dict):
            # Bind to the observed type (None for ordinary or missing config entries)
            # so a same-name replacement subagent cannot be deleted unconditionally.
            success = manager.delete_knowledge_base(
                resolved_name,
                confirm=True,
                expected_type=meta.get("type"),
            )
        else:
            success = manager.delete_knowledge_base(resolved_name, confirm=True)
    except (HTTPException, AccessError):
        # Re-raised before the catch-all below, which used to turn a 404 from
        # ``_writable_kb`` into a 500 whose detail read "404: ... not found".
        raise
    except ValueError:
        raise HTTPException(status_code=404, detail=f"Knowledge base '{kb_name}' not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    if not success:
        raise HTTPException(status_code=400, detail="Failed to delete knowledge base")
    logger.info(f"KB '{kb_name}' deleted")
    return {"message": f"Knowledge base '{kb_name}' deleted successfully"}


class DeleteKnowledgeBaseRequest(BaseModel):
    name: str


@router.post("/knowledge-bases/delete")
async def delete_knowledge_base_by_name(payload: DeleteKnowledgeBaseRequest):
    """Delete a knowledge base named in the body rather than in the path.

    The path route below cannot reach every registered name. A name is a
    ``kb_config.json`` key, and until the ``register_*`` methods validated it
    the connect-* endpoints wrote whatever the user typed — including a ``/``.
    uvicorn percent-decodes the path before routing, so ``%2F`` becomes a real
    separator and ``{kb_name}`` (compiled to ``[^/]+``) cannot span it: every
    per-KB route 404s and the KB is visible in the list but unreachable.

    A body is never split into path segments, so this reaches those entries.
    Widening the path route to ``{kb_name:path}`` would not do — it is
    declared ahead of the DELETE routes for linked folders, GitHub sources and
    web sources, and a greedy converter would silently swallow all three.
    """
    return await asyncio.to_thread(_delete_kb, payload.name)


@router.delete("/knowledge-bases/{kb_name}")
async def delete_knowledge_base(kb_name: str):
    """Delete a knowledge base."""
    return await asyncio.to_thread(_delete_kb, kb_name)


@router.get("/knowledge-bases/tasks/{task_id}/stream")
async def stream_task_logs(task_id: str):
    """Stream task-specific logs for knowledge-base operations."""
    manager = get_task_stream_manager()
    manager.ensure_task(task_id)
    return StreamingResponse(
        manager.stream(task_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/knowledge-bases/{kb_name}/upload")
async def upload_files(
    kb_name: str,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    rag_provider: str = Form(None),
    rel_paths: list[str] = Form(None),
    dest_subdir: str = Form(None),
    image_analysis: bool | None = Form(
        None,
        description="Require image analysis with the pinned VLM; false skips images, omitted follows the pinned policy.",
    ),
    zip_name_encoding: ZipNameEncoding = Form("auto", description=_ZIP_NAME_ENCODING_HELP),
):
    """Upload files to a knowledge base and process them in background.

    ``dest_subdir`` places the whole batch under that folder inside the KB.
    A browser folder pick reports each file's path relative to the chosen
    directory, so the directory's own ancestors never reach the server; this
    is how a caller adding one subtree at a time re-attaches it where it
    belongs instead of piling every batch at the root (#866).
    """
    lease = None
    try:
        manager, kb_name, kb_base_dir = _writable_kb(kb_name)
        lease = await _claim_kb_worker(kb_base_dir, kb_name)
        # Resolve the storage scope before copying anything or marking the KB
        # queued: this lookup walks the workspace catalog and may fail, and a
        # failure here must not leave a "queued" progress entry whose
        # background task was never registered.
        storage_workspace_id = workspace_id_for_kb_base_dir(kb_base_dir)
        requested_provider = None
        if rag_provider is not None and str(rag_provider).strip():
            requested_provider = _validate_registered_provider(rag_provider)

        kb_entry = _load_kb_entry_or_404(manager, kb_name)
        _assert_kb_writable_or_409(kb_name, kb_entry)
        kb_path = manager.get_knowledge_base_path(kb_name)
        raw_dir = kb_path / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        kb_provider = _validate_registered_provider(
            kb_entry.get("rag_provider") or DEFAULT_PROVIDER
        )
        if requested_provider and requested_provider != kb_provider:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Requested provider '{requested_provider}' does not match KB provider '{kb_provider}'. "
                    "A knowledge base is locked to the engine it was created with."
                ),
            )
        from contextlib import nullcontext

        from deeptutor.services.embedding.config import embedding_config_scope
        from deeptutor.services.rag.embedding_binding import binding_status

        binding_state, bound_config = binding_status(kb_entry, kb_dir=Path(kb_base_dir) / kb_name)
        if binding_state in {"missing", "changed", "unconfigured"}:
            raise HTTPException(
                status_code=409,
                detail="The bound embedding model is unavailable or changed. Check the model settings or select a model to re-index this knowledge base.",
            )
        with embedding_config_scope(bound_config) if bound_config else nullcontext():
            _assert_provider_ready(kb_provider)
            accepted_snapshot = _freeze_append_indexing(
                kb_name, kb_base_dir, kb_provider, image_analysis
            )
        upload_extensions = _upload_extensions(
            kb_provider,
            files,
            await asyncio.to_thread(kb_append_parser, kb_path, kb_entry),
        )
        validated = _validate_upload_batch(
            files, allowed_extensions=upload_extensions, rel_paths=rel_paths
        )
        name_encoding = _zip_metadata_encoding(zip_name_encoding)
        await _check_zip_name_encoding_off_loop(files, validated, name_encoding)
        import_report = UploadImportReport()
        uploaded_files, uploaded_file_paths = await _save_uploaded_files_off_loop(
            files,
            raw_dir,
            allowed_extensions=upload_extensions,
            rel_paths=rel_paths,
            dest_subdir=_sanitize_rel_subdir(dest_subdir),
            import_report=import_report,
            basename_unique=kb_provider in BASENAME_KEYED_PROVIDERS,
            zip_name_encoding=name_encoding,
        )
        task_id = _build_unique_task_id("kb_upload", kb_name)
        get_task_stream_manager().ensure_task(task_id)

        logger.info(f"Uploading {len(uploaded_files)} files to KB '{kb_name}'")

        _mark_kb_queued_for_processing(
            manager,
            kb_name,
            task_id,
            f"Processing {len(uploaded_files)} uploaded file(s)...",
        )

        background_tasks.add_task(
            _run_owned_worker,
            lease,
            run_upload_processing_task,
            accepted_indexing_snapshot=accepted_snapshot,
            kb_name=kb_name,
            base_dir=str(kb_base_dir),
            uploaded_file_paths=uploaded_file_paths,
            task_id=task_id,
            rag_provider=kb_provider,
            owner=get_current_user(),
            storage_workspace_id=storage_workspace_id,
        )
        lease = None  # The background worker now owns the lease.

        return {
            "message": f"Uploaded {len(uploaded_files)} files. Processing in background.",
            "files": uploaded_files,
            "import_report": import_report.as_dict(),
            "task_id": task_id,
        }
    except (HTTPException, AccessError):
        raise
    except WorkspaceError as exc:
        # A workspace problem is not a missing knowledge base; keep the reason.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError:
        raise HTTPException(status_code=404, detail=f"Knowledge base '{kb_name}' not found")
    except Exception as e:
        # Unexpected failure (Server error)
        formatted_error = format_exception_message(e)
        raise HTTPException(status_code=500, detail=formatted_error) from e
    finally:
        if lease is not None:
            lease.close()


@router.post("/knowledge-bases")
async def create_knowledge_base(
    background_tasks: BackgroundTasks,
    name: str = Form(...),
    files: list[UploadFile] = File(default=[]),
    rag_provider: str = Form(DEFAULT_PROVIDER),
    pageindex_mode: str = Form(""),
    search_mode: str = Form(""),
    rel_paths: list[str] = Form(None),
    indexing_llm: str = Form(""),
    embedding_model: str = Form(""),
    storage_workspace_id: str | None = Form(None),
    zip_name_encoding: ZipNameEncoding = Form("auto", description=_ZIP_NAME_ENCODING_HELP),
    indexing_overrides: str = Form(
        "",
        description=(
            "Optional JSON object of LlamaIndex per-KB overrides: "
            '{"chunk_size", "chunk_overlap", "parse_engine"}.'
        ),
    ),
):
    from contextlib import nullcontext

    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import IndexingPolicyError
    from deeptutor.services.rag.pipelines.lightrag.write_lock import write_ownership
    from deeptutor.services.workspace.context import workspace_context
    from deeptutor.services.workspace.knowledge import (
        canonical_kb_id,
        library_request,
        qualified_kb_id,
    )
    from deeptutor.services.workspace.models import WorkspaceError

    # Direct SDK/test callers receive FastAPI's Form marker when this optional
    # field is omitted; only an actual submitted string selects a destination.
    if not isinstance(storage_workspace_id, str):
        storage_workspace_id = None
    if not isinstance(indexing_overrides, str):
        indexing_overrides = ""
    try:
        valid_name = validate_knowledge_base_name(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        scope_manager = (
            workspace_context(storage_workspace_id)
            if storage_workspace_id is not None
            else nullcontext()
        )
        with scope_manager as selected_scope:
            token = library_request.set(False) if storage_workspace_id is not None else None
            try:
                if selected_scope is not None and selected_scope.archived:
                    raise WorkspaceError(
                        "Restore the storage workspace before creating a knowledge base."
                    )
                from deeptutor.services.workspace.context import current_workspace_id

                resource_id = qualified_kb_id(valid_name, current_workspace_id())
                if canonical_kb_id(resource_id) != resource_id:
                    raise WorkspaceError("This knowledge base ID is reserved by an earlier move.")
                ownership = (
                    write_ownership(_current_kb_base_dir() / valid_name)
                    if rag_provider == LIGHTRAG_PROVIDER
                    else nullcontext()
                )
                with ownership:
                    result = await _create_knowledge_base_owned(
                        background_tasks,
                        name,
                        files,
                        rag_provider,
                        pageindex_mode,
                        search_mode,
                        rel_paths,
                        indexing_llm,
                        embedding_model,
                        zip_name_encoding=_zip_metadata_encoding(zip_name_encoding),
                        indexing_overrides=indexing_overrides,
                    )
                result["id"] = resource_id
                return result
            finally:
                if token is not None:
                    library_request.reset(token)
    except IndexingPolicyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except WorkspaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _create_knowledge_base_owned(
    background_tasks: BackgroundTasks,
    name: str = Form(...),
    files: list[UploadFile] = File(default=[]),
    rag_provider: str = Form(DEFAULT_PROVIDER),
    pageindex_mode: str = Form(""),
    search_mode: str = Form(""),
    rel_paths: list[str] = Form(None),
    indexing_llm: str = Form(""),
    embedding_model: str = Form(""),
    zip_name_encoding: str | None = None,
    indexing_overrides: str = "",
) -> dict[str, Any]:
    """Create a new knowledge base and initialize it with files."""
    staging = None
    staged_raw: Path | None = None
    try:
        try:
            name = validate_knowledge_base_name(name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        manager = get_kb_manager()
        kb_base_dir = _current_kb_base_dir()
        if name in manager.list_knowledge_bases():
            raise HTTPException(status_code=400, detail=f"Knowledge base '{name}' already exists")

        rag_provider = _validate_registered_provider(rag_provider)
        parsed_overrides = _parse_indexing_overrides_form(indexing_overrides, rag_provider)
        embedding_selection, embedding_config = _resolve_embedding_form(
            embedding_model, rag_provider
        )
        indexing_snapshot = None
        if indexing_llm:
            raise HTTPException(
                status_code=400,
                detail="Configure LightRAG models in Settings; per-knowledge-base overrides are no longer supported.",
            )
        if rag_provider == LIGHTRAG_PROVIDER:
            from deeptutor.services.embedding.config import embedding_config_scope

            with embedding_config_scope(embedding_config):
                indexing_snapshot = _freeze_default_indexing_llm()
        pageindex_mode = str(pageindex_mode or "").strip().lower()
        if rag_provider == PAGEINDEX_OSS_PROVIDER and pageindex_mode not in {
            "",
            "flash",
            "standard",
        }:
            raise HTTPException(
                status_code=400,
                detail="PageIndex OSS mode must be 'flash', 'standard', or omitted.",
            )
        from contextlib import nullcontext

        from deeptutor.services.embedding.config import embedding_config_scope

        with embedding_config_scope(embedding_config) if embedding_config else nullcontext():
            _assert_provider_ready(rag_provider)
        search_mode = str(search_mode or "").strip().lower()
        if search_mode:
            from deeptutor.services.rag.service import RAGService

            provider_entry = next(
                (item for item in RAGService.list_providers() if item["id"] == rag_provider),
                None,
            )
            supported_modes = (provider_entry or {}).get("modes") or []
            if search_mode not in supported_modes:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Invalid search mode '{search_mode}' for {rag_provider}. "
                        f"Choose one of: {', '.join(supported_modes)}."
                    ),
                )
        upload_extensions = _upload_extensions(
            rag_provider, files, parsed_overrides.get("parse_engine")
        )
        validated = _validate_upload_batch(
            files, allowed_extensions=upload_extensions, rel_paths=rel_paths
        )
        await _check_zip_name_encoding_off_loop(files, validated, zip_name_encoding)

        # Validate and expand the complete batch before creating a catalog entry.
        # A rejected upload must leave the name available for a retry.
        if files:
            staging = tempfile.TemporaryDirectory(prefix="kb-create-")
            staged_raw = Path(staging.name) / "raw"
            staged_raw.mkdir()
            await _save_uploaded_files_off_loop(
                files,
                staged_raw,
                allowed_extensions=upload_extensions,
                rel_paths=rel_paths,
                basename_unique=rag_provider in BASENAME_KEYED_PROVIDERS,
                zip_name_encoding=zip_name_encoding,
                private_staging=True,
            )

        logger.info(f"Creating KB: {name} (provider={rag_provider})")
        task_id = _build_unique_task_id("kb_init", name)
        get_task_stream_manager().ensure_task(task_id)

        progress_tracker = ProgressTracker(name, kb_base_dir)

        initializer = KnowledgeBaseInitializer(
            kb_name=name,
            base_dir=str(kb_base_dir),
            progress_tracker=progress_tracker,
            rag_provider=rag_provider,
            indexing_snapshot=indexing_snapshot,
            owner=get_current_user(),
        )

        def claim_and_publish() -> list[str]:
            # The raw lock must cover the catalog claim as well as publication.
            # An append that sees the new KB can only store its files once the
            # validated create batch is in place. Use one worker thread so the
            # re-entrant lock also covers initializer and publication calls.
            with _kb_upload_lock(initializer.raw_dir):
                with manager.catalog_transaction():
                    if name in manager.list_knowledge_bases():
                        raise HTTPException(
                            status_code=400, detail=f"Knowledge base '{name}' already exists"
                        )
                    manager.update_kb_status(
                        name=name,
                        status="initializing",
                        progress={
                            "stage": "initializing",
                            "message": "Initializing knowledge base...",
                            "percent": 0,
                            "current": 0,
                            "total": len(files),
                            "task_id": task_id,
                        },
                    )
                    kb_entry = manager.config["knowledge_bases"][name]
                    kb_entry["rag_provider"] = rag_provider
                    kb_entry["needs_reindex"] = False
                    if embedding_selection:
                        from deeptutor.services.rag.embedding_binding import binding_fields

                        kb_entry.update(binding_fields(embedding_selection, embedding_config))
                    if rag_provider == PAGEINDEX_OSS_PROVIDER and pageindex_mode:
                        kb_entry["pageindex_mode"] = pageindex_mode
                    if search_mode:
                        kb_entry["search_mode"] = search_mode
                    if parsed_overrides:
                        kb_entry["indexing_overrides"] = parsed_overrides
                    if indexing_snapshot is not None and files:
                        pending_policy = indexing_snapshot.persisted_policy()
                        pending_policy["policy"] = "pending_pinned"
                        kb_entry["pending_indexing_policy"] = pending_policy
                    manager._save_config()

                initializer.create_directory_structure()
                if indexing_snapshot is not None:
                    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import (
                        bind_target,
                    )

                    initializer.indexing_snapshot = bind_target(
                        indexing_snapshot, kb_base_dir / name, protect_contents=True
                    )
                progress_tracker.task_id = task_id

                if name not in manager.list_knowledge_bases():
                    logger.warning(f"KB {name} not found in config, registering manually")
                    initializer._register_to_config()

                if staged_raw is not None:
                    return _publish_staged_files(
                        staged_raw,
                        initializer.raw_dir,
                        basename_unique=rag_provider in BASENAME_KEYED_PROVIDERS,
                    )
                return []

        uploaded_files = await asyncio.to_thread(claim_and_publish)
        manager = get_kb_manager()

        # Fast path: no files uploaded — create an empty KB ready for web
        # sources, GitHub sources, or later document uploads.
        if not files:
            progress_tracker.update(
                ProgressStage.COMPLETED,
                "Knowledge base created (no documents yet).",
                current=0,
                total=0,
            )
            manager.update_kb_status(
                name=name,
                status="ready",
                progress={
                    "stage": "completed",
                    "message": "Knowledge base created (no documents yet).",
                    "percent": 100,
                    "current": 0,
                    "total": 0,
                    "timestamp": datetime.now().isoformat(),
                    "index_changed": True,
                    "index_action": "create",
                },
            )
            logger.info(f"KB '{name}' created (no documents yet)")
            return {
                "message": f"Knowledge base '{name}' created (no documents yet).",
                "name": name,
                "files": [],
                "task_id": None,
            }

        progress_tracker.update(
            ProgressStage.PROCESSING_DOCUMENTS,
            message_key="Saved {{count}} files, preparing to process...",
            message_params={"count": len(uploaded_files)},
            current=0,
            total=len(uploaded_files),
        )

        from deeptutor.services.workspace.context import current_workspace_id

        background_tasks.add_task(
            run_initialization_task,
            initializer,
            task_id,
            storage_workspace_id=current_workspace_id(),
        )

        logger.info(f"KB '{name}' created, processing {len(uploaded_files)} files in background")

        return {
            "message": f"Knowledge base '{name}' created. Processing {len(uploaded_files)} files in background.",
            "name": name,
            "files": uploaded_files,
            "task_id": task_id,
        }

    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Failed to create KB: {e}")
        logger.debug(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if staging is not None:
            staging.cleanup()


async def run_reindex_task(
    kb_name: str,
    base_dir: str,
    task_id: str,
    signature_hash: str,
    indexing_snapshot=None,
    owner=None,
    embedding_selection=None,
    embedding_config=None,
    storage_workspace_id: str | None = None,
) -> None:
    """Re-index a KB's raw documents with its selected embedding configuration.

    The admitted model snapshot travels with the background job. A successful
    build publishes the new binding; a failed build leaves the previous binding
    and index versions intact.
    """
    if owner is not None and get_current_user_or_none() != owner:
        token = set_current_user(owner)
        try:
            return await run_reindex_task(
                kb_name=kb_name,
                base_dir=base_dir,
                task_id=task_id,
                signature_hash=signature_hash,
                indexing_snapshot=indexing_snapshot,
                embedding_selection=embedding_selection,
                embedding_config=embedding_config,
                storage_workspace_id=storage_workspace_id,
            )
        finally:
            reset_current_user(token)

    if storage_workspace_id is not None:
        from deeptutor.services.workspace.context import workspace_context
        from deeptutor.services.workspace.knowledge import library_request

        with workspace_context(storage_workspace_id):
            token = library_request.set(False)
            try:
                return await run_reindex_task(
                    kb_name=kb_name,
                    base_dir=base_dir,
                    task_id=task_id,
                    signature_hash=signature_hash,
                    indexing_snapshot=indexing_snapshot,
                    embedding_selection=embedding_selection,
                    embedding_config=embedding_config,
                )
            finally:
                library_request.reset(token)

    task_manager = TaskIDManager.get_instance()
    task_stream_manager = get_task_stream_manager()
    task_stream_manager.ensure_task(task_id)
    index_published = False

    with capture_task_logs(task_id):
        try:
            base_path = Path(base_dir)
            kb_dir = base_path / kb_name
            raw_dir = kb_dir / "raw"
            if not raw_dir.is_dir():
                raise FileNotFoundError(f"KB '{kb_name}' has no `raw/` directory; cannot reindex.")
            file_paths = [
                str(path)
                for path in FileTypeRouter.collect_supported_files(raw_dir, recursive=True)
            ]
            if not file_paths:
                raise ValueError(f"KB '{kb_name}' has no source files in `raw/` to reindex.")

            _task_log(
                task_id,
                f"Re-indexing '{kb_name}' ({len(file_paths)} files) against signature {signature_hash}",
            )

            progress_tracker = ProgressTracker(kb_name, base_path)
            progress_tracker.task_id = task_id
            progress_tracker.update(
                ProgressStage.PROCESSING_DOCUMENTS,
                message_key="Re-indexing {{count}} document(s) with the selected embedding model...",
                message_params={"count": len(file_paths)},
                current=0,
                total=len(file_paths),
            )

            from deeptutor.services.rag.service import RAGService

            # provider=None → RAGService resolves the KB's DeepTutor-bound
            # engine, so re-indexing a PageIndex/LightRAG/GraphRAG KB stays on
            # that provider rather than forcing the default pipeline.
            rag_service = RAGService(kb_base_dir=str(base_path), provider=None)

            # Only files represented in the completed index may receive a
            # duplicate-detection hash. LlamaIndex may skip one malformed file
            # while successfully indexing its siblings (#1481).
            requested_files = {str(Path(path).resolve()) for path in file_paths}
            indexed_files: set[str] | None = None
            reindexed_hashes: dict[str, str] | None = None

            def remember_indexed_files(paths: list[str]) -> None:
                nonlocal indexed_files
                confirmed: set[str] = set()
                for path in paths:
                    resolved = str(Path(path).resolve())
                    if resolved in requested_files:
                        confirmed.add(resolved)
                indexed_files = (indexed_files or set()) | confirmed

            def _on_progress(batch_num: int, total_batches: int) -> None:
                progress_tracker.update(
                    ProgressStage.PROCESSING_DOCUMENTS,
                    message_key="Embedding batches: {{current}}/{{total}}",
                    message_params={"current": batch_num, "total": total_batches},
                    current=batch_num,
                    total=total_batches,
                )

            # The pipeline now raises the underlying error (embedding API
            # failure, parse error, etc.) so it surfaces in the task log
            # rather than being swallowed into a generic wrapper. A False
            # return is reserved for "no documents to index" — surface that
            # specifically too.
            def persist_terminal_state(candidate_root=None):
                completed_count = (
                    len(indexed_files) if indexed_files is not None else len(file_paths)
                )
                if candidate_root is None:
                    with edit_metadata(kb_dir) as (metadata, save):
                        completed_at = datetime.now().isoformat()
                        metadata["last_updated"] = completed_at
                        metadata["last_indexed_at"] = completed_at
                        metadata["last_indexed_count"] = completed_count
                        metadata["last_indexed_action"] = "reindex"
                        if reindexed_hashes is not None:
                            metadata["file_hashes"] = reindexed_hashes
                        save()

                progress_tracker.update(
                    ProgressStage.COMPLETED,
                    "Re-index complete",
                    current=len(file_paths),
                    total=len(file_paths),
                    indexed_count=completed_count,
                    index_changed=True,
                    index_action="reindex",
                    publication_version=candidate_root.name if candidate_root else None,
                )
                try:
                    with open(progress_tracker.progress_file, encoding="utf-8") as handle:
                        persisted_progress = json.load(handle)
                except Exception as progress_err:
                    raise RuntimeError(
                        f"Re-index terminal state was not persisted for '{kb_name}'."
                    ) from progress_err
                expected_terminal_progress = {
                    "stage": ProgressStage.COMPLETED.value,
                    "task_id": task_id,
                    "progress_percent": 100,
                    "current": len(file_paths),
                    "total": len(file_paths),
                    "indexed_count": completed_count,
                    "index_changed": True,
                    "index_action": "reindex",
                }
                if not isinstance(persisted_progress, dict) or any(
                    persisted_progress.get(key) != value
                    for key, value in expected_terminal_progress.items()
                ):
                    raise RuntimeError(
                        f"Re-index terminal state was not persisted for '{kb_name}'."
                    )
                manager = KnowledgeBaseManager(base_dir=str(base_path))
                # ProgressTracker persists through its own manager instance. Refresh
                # this cached instance before clearing flags so stale processing
                # state cannot overwrite the completed status it just wrote.
                with manager.catalog_transaction():
                    # Clear the legacy mismatch / needs_reindex flags now that an
                    # index version matching the active config exists on disk.
                    kb_entry = manager.config.get("knowledge_bases", {}).get(kb_name) or {}
                    if kb_entry.get("status") != ("processing" if candidate_root else "ready"):
                        raise RuntimeError(
                            f"Re-index terminal state was not persisted for '{kb_name}'."
                        )
                    if candidate_root is not None:
                        return
                    mutated = False
                    if signature_hash != LIGHTRAG_PROVIDER and kb_entry.get("needs_reindex"):
                        kb_entry["needs_reindex"] = False
                        mutated = True
                    if signature_hash != LIGHTRAG_PROVIDER and kb_entry.get("embedding_mismatch"):
                        kb_entry.pop("embedding_mismatch", None)
                        mutated = True
                    if mutated:
                        manager._save_config()

            success = await rag_service.initialize(
                task_id=task_id,
                kb_name=kb_name,
                file_paths=file_paths,
                progress_callback=_on_progress,
                indexing_snapshot=indexing_snapshot,
                indexed_file_callback=remember_indexed_files,
                before_publish=persist_terminal_state
                if signature_hash == LIGHTRAG_PROVIDER
                else None,
                **(
                    {
                        "embedding_selection": embedding_selection,
                        "embedding_config": embedding_config,
                    }
                    if embedding_selection
                    else {}
                ),
            )
            if not success:
                raise RuntimeError(f"Re-index found no valid documents to index in '{kb_name}'.")
            index_published = signature_hash == LIGHTRAG_PROVIDER

            if indexed_files is not None:
                reindexed_hashes = await asyncio.to_thread(
                    hashes_for_indexed_files, sorted(indexed_files), raw_dir
                )

            await asyncio.to_thread(persist_terminal_state)

            if indexed_files is not None and len(indexed_files) < len(file_paths):
                _task_log(
                    task_id,
                    f"Re-index skipped {len(file_paths) - len(indexed_files)} file(s); see parser logs.",
                    level="warning",
                )

            _task_log(task_id, f"Re-index of '{kb_name}' complete", level="success")
            task_manager.update_task_status(task_id, "completed")
            task_stream_manager.emit_complete(task_id, f"Re-index of '{kb_name}' complete")
        except Exception as e:
            import traceback as _tb

            error_msg = str(e)
            trace = _tb.format_exc()
            if index_published:
                _task_log(
                    task_id,
                    "LightRAG version was published; final status bookkeeping will be reconciled.",
                    level="warning",
                )
                _server_task_trace(task_id, trace)
                task_manager.update_task_status(task_id, "completed")
                task_stream_manager.emit_complete(task_id, f"Re-index of '{kb_name}' published")
                return
            failure_metadata = _exception_failure_metadata(e)
            _task_log(task_id, f"Re-index failed: {error_msg}", level="error")
            _server_task_trace(task_id, trace)
            task_manager.update_task_status(task_id, "error", error=error_msg)
            try:
                ProgressTracker(kb_name, Path(base_dir)).update(
                    ProgressStage.ERROR,
                    f"Re-index failed: {error_msg}",
                    error=error_msg,
                    **failure_metadata,
                )
            except Exception as progress_err:
                # The task-level error above stays authoritative; degrade loudly
                # instead of silently, so a stale KB progress view is explainable.
                logger.warning(
                    "[%s] Re-index of '%s' failed, and persisting its error progress "
                    "also failed (%s); the KB progress view may stay stale.",
                    task_id,
                    kb_name,
                    progress_err,
                )
            task_stream_manager.emit_failed(task_id, error_msg, **failure_metadata)


@router.get("/knowledge-bases/{kb_name}/reindex-config")
async def get_reindex_config(kb_name: str, embedding_model: str = "") -> dict[str, Any]:
    """Read selected embedding and current role defaults for rebuild confirmation."""
    manager, kb_name, _ = _writable_kb(kb_name)
    entry = _load_kb_entry_or_404(manager, kb_name)
    _assert_not_connected_kb(kb_name, entry)
    if _validate_registered_provider(entry.get("rag_provider")) != LIGHTRAG_PROVIDER:
        raise HTTPException(status_code=400, detail="Rebuild configuration is only for LightRAG.")
    from deeptutor.services.embedding.config import embedding_config_scope
    from deeptutor.services.rag.pipelines.lightrag.indexing_policy import public_rebuild_config

    selection, config = _resolve_embedding_form(embedding_model, LIGHTRAG_PROVIDER, entry)
    with embedding_config_scope(config):
        return public_rebuild_config(_freeze_default_indexing_llm(), selection)


@router.post("/knowledge-bases/{kb_name}/reindex")
async def reindex_knowledge_base(
    kb_name: str,
    background_tasks: BackgroundTasks,
    indexing_llm: str = Form(""),
    config_fingerprint: Annotated[str, Form()] = "",
    embedding_model: Annotated[str, Form()] = "",
) -> dict[str, Any]:
    """Re-index ``kb_name`` through its bound RAG provider.

    LlamaIndex keys versions by the selected embedding model. The other
    providers keep synthetic provider-keyed versions, so they should rebuild
    without requiring an embedding-signature precheck.
    """
    lease = None
    try:
        manager, kb_name, kb_base_dir = _writable_kb(kb_name)
        lease = await _claim_kb_worker(kb_base_dir, kb_name)
        # See upload_files(): resolve the destination scope before queueing.
        storage_workspace_id = workspace_id_for_kb_base_dir(kb_base_dir)
        kb_entry = _load_kb_entry_or_404(manager, kb_name)
        _assert_not_connected_kb(kb_name, kb_entry)
        force_reindex = str(kb_entry.get("status") or "").lower() == "error"
        from deeptutor.knowledge.indexing_run import visible_run

        previous_run = visible_run(kb_base_dir / kb_name)
        if previous_run:
            if previous_run["state"] == "running":
                raise HTTPException(
                    status_code=409, detail="An indexing worker still owns this knowledge base."
                )
            force_reindex = force_reindex or previous_run["state"] in {
                "partial",
                "failed",
                "cancelled",
                "interrupted",
            }
        kb_provider = _validate_registered_provider(
            kb_entry.get("rag_provider") or DEFAULT_PROVIDER
        )
        embedding_selection, embedding_config = _resolve_embedding_form(
            embedding_model, kb_provider, kb_entry
        )
        if isinstance(embedding_model, str) and embedding_model:
            force_reindex = True
        from contextlib import nullcontext

        from deeptutor.services.embedding.config import embedding_config_scope

        with embedding_config_scope(embedding_config) if embedding_config else nullcontext():
            _assert_provider_ready(kb_provider)
        indexing_snapshot = None
        if indexing_llm:
            raise HTTPException(
                status_code=400,
                detail="Configure LightRAG models in Settings; per-knowledge-base overrides are no longer supported.",
            )
        if kb_provider == LIGHTRAG_PROVIDER:
            if not config_fingerprint:
                raise HTTPException(
                    status_code=409,
                    detail="Review the current rebuild configuration and confirm before rebuilding.",
                )
            with embedding_config_scope(embedding_config):
                indexing_snapshot = _freeze_default_indexing_llm()

        if indexing_snapshot is not None:
            from deeptutor.services.rag.pipelines.lightrag.indexing_policy import (
                public_rebuild_config,
            )

            if (
                public_rebuild_config(indexing_snapshot, embedding_selection)["fingerprint"]
                != config_fingerprint
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Rebuild configuration changed. Review the updated configuration and confirm again.",
                )
        kb_dir = kb_base_dir / kb_name
        if indexing_snapshot is not None:
            from deeptutor.services.rag.pipelines.lightrag.indexing_policy import bind_target

            indexing_snapshot = bind_target(indexing_snapshot, kb_dir, protect_contents=True)
        signature_hash = kb_provider
        from deeptutor.services.rag.index_probe import has_ready_provider_index

        if (
            isinstance(embedding_model, str)
            and embedding_model
            and embedding_selection
            and not has_ready_provider_index(kb_dir, kb_provider)
            and not FileTypeRouter.collect_supported_files(kb_dir / "raw", recursive=True)
        ):
            from deeptutor.services.rag.embedding_binding import binding_fields

            with manager.catalog_transaction() as catalog:
                kb_entry = catalog["knowledge_bases"][kb_name]
                kb_entry.update(binding_fields(embedding_selection, embedding_config))
                kb_entry["needs_reindex"] = False
                kb_entry["status"] = "ready"
                manager._save_config()
            return {
                "message": "Embedding model updated for the empty knowledge base.",
                "task_id": None,
                "noop": True,
            }
        if provider_uses_embedding_versions(kb_provider):
            from deeptutor.services.rag.embedding_signature import (
                signature_from_config,
                signature_from_embedding_config,
            )
            from deeptutor.services.rag.index_versioning import (
                find_matching_version,
            )

            signature = (
                signature_from_config(embedding_config)
                if embedding_config
                else signature_from_embedding_config()
            )
            if signature is None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "No embedding model is configured. Set up the embedding "
                        "profile in Settings before re-indexing."
                    ),
                )

            signature_hash = signature.hash()
            matching_version = find_matching_version(kb_dir, signature)
            matching_valid = _matching_index_is_valid(kb_name, matching_version)
            if (
                matching_version
                and matching_version.get("layout") == "flat"
                and matching_valid
                and not force_reindex
            ):
                return {
                    "message": (
                        f"Knowledge base '{kb_name}' already has an index for the "
                        "active embedding configuration; no reindex needed."
                    ),
                    "task_id": None,
                    "signature": signature_hash,
                    "noop": True,
                }

        task_id = _build_unique_task_id("kb_reindex", kb_name)
        get_task_stream_manager().ensure_task(task_id)

        _mark_kb_queued_for_processing(
            manager, kb_name, task_id, "Queueing re-index...", status="initializing"
        )

        background_tasks.add_task(
            _run_owned_worker,
            lease,
            run_reindex_task,
            kb_name=kb_name,
            base_dir=str(kb_base_dir),
            task_id=task_id,
            signature_hash=signature_hash,
            indexing_snapshot=indexing_snapshot,
            owner=get_current_user(),
            storage_workspace_id=storage_workspace_id,
            **(
                {"embedding_selection": embedding_selection, "embedding_config": embedding_config}
                if embedding_selection
                else {}
            ),
        )
        lease = None  # The background worker now owns the lease.

        return {
            "message": f"Re-indexing '{kb_name}' in the background.",
            "task_id": task_id,
            "signature": signature_hash,
            "noop": False,
        }
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Failed to start reindex for '{kb_name}': {e}")
        raise HTTPException(status_code=500, detail=format_exception_message(e))
    finally:
        if lease is not None:
            lease.close()


@router.put("/knowledge-bases/{kb_name}/indexing-policy")
async def update_pending_indexing_policy(
    kb_name: str,
    payload: LightRagIndexingSelection | IndexingLLMSelectionRequest,
) -> dict[str, Any]:
    """Reject obsolete model edits instead of saving a policy that will not apply."""
    manager, kb_name, _ = _writable_kb(kb_name)
    _load_kb_entry_or_404(manager, kb_name)
    raise HTTPException(
        status_code=409,
        detail="Empty LightRAG knowledge bases follow defaults. Configure models in Settings.",
    )


@router.post("/knowledge-bases/{kb_name}/retry")
async def retry_knowledge_base(
    kb_name: str,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    """Retry a failed KB initialization/indexing run from its stored raw files."""
    try:
        manager, resolved_name, _ = _writable_kb(kb_name)
        kb_entry = _load_kb_entry_or_404(manager, resolved_name)
        status = str(kb_entry.get("status") or "").lower()
        progress = kb_entry.get("progress") if isinstance(kb_entry.get("progress"), dict) else {}
        progress_stage = str(progress.get("stage") or "").lower()
        if status != "error" and progress_stage != "error":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Knowledge base '{resolved_name}' is not in an error state. "
                    "Use re-index when you want to rebuild a healthy knowledge base."
                ),
            )
        if normalize_provider_name(kb_entry.get("rag_provider")) == LIGHTRAG_PROVIDER:
            raise HTTPException(
                status_code=409,
                detail="Review current defaults in Index versions and confirm the LightRAG rebuild.",
            )
        return await reindex_knowledge_base(
            kb_name, background_tasks, indexing_llm="", config_fingerprint="", embedding_model=""
        )
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        logger.error(f"Failed to retry KB '{kb_name}': {e}")
        raise HTTPException(status_code=500, detail=format_exception_message(e))


@router.get("/knowledge-bases/{kb_name}/indexing-run")
async def get_indexing_run(kb_name: str):
    """Pure durable diagnostics; reading never recreates a task or retries work."""
    from deeptutor.knowledge.indexing_run import visible_run

    resource = resolve_kb(kb_name)
    return {"run": visible_run(resource.base_dir / resource.name)}


@router.post("/knowledge-bases/{kb_name}/indexing-run/{task_id}/cancel")
async def cancel_indexing_run(kb_name: str, task_id: str):
    from deeptutor.knowledge.indexing_run import request_cancel

    _, name, base_dir = _writable_kb(kb_name)
    if not request_cancel(base_dir / name, task_id):
        raise HTTPException(status_code=409, detail="This indexing run is no longer active.")
    return {
        "cancel_requested": True,
        "message": "Cancellation takes effect at the next safe boundary; completed parser outputs remain reusable.",
    }


@router.get("/knowledge-bases/{kb_name}/indexing-readiness")
async def get_indexing_readiness(kb_name: str):
    from deeptutor.services.embedding.config import get_embedding_config
    from deeptutor.services.parsing import get_parse_service
    from deeptutor.services.parsing.engines.factory import get_parser
    from deeptutor.services.rag.pipelines.llamaindex.indexing_params import (
        SUPPORTED_PROVIDER,
        overrides_from_entry,
    )

    resource = resolve_kb(kb_name)
    kb_entry = manager_for_resource(resource).config_service.get_kb_config(resource.name)
    override_engine = (
        overrides_from_entry(kb_entry).get("parse_engine")
        if kb_entry.get("rag_provider") == SUPPORTED_PROVIDER
        else None
    )
    engine = override_engine or get_parse_service().active_engine()
    parser = get_parser(engine)
    config = parser.resolve_config()
    report = await asyncio.to_thread(parser.is_ready, config)
    embedding = get_embedding_config()
    return {
        "parser": engine,
        "ready": report.ready,
        "reason": report.reason,
        "message": report.message,
        "formats": sorted(parser.supported_formats()),
        "mode": getattr(config, "mode", None),
        "device": getattr(config, "device", None),
        "embedding_model": embedding.model,
        "embedding_configured": bool(embedding.model),
        "source_count": len(
            FileTypeRouter.collect_supported_files(
                resource.base_dir / resource.name / "raw", recursive=True
            )
        ),
        "note": "Readiness checks configuration and local prerequisites; runtime downloads, resource limits and provider responses can still fail.",
    }


@router.get("/knowledge-bases/{kb_name}/progress")
async def get_progress(kb_name: str):
    """Get initialization progress for a knowledge base"""
    try:
        resource = resolve_kb(kb_name)
        progress_tracker = ProgressTracker(resource.name, resource.base_dir)
        progress = progress_tracker.get_progress()

        if progress is None:
            return {"status": "not_started", "message": "Initialization not started"}

        return progress
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/knowledge-bases/{kb_name}/progress/clear")
async def clear_progress(kb_name: str):
    """Clear progress file for a knowledge base (useful for stuck states)"""
    try:
        _, resolved_name, base_dir = _writable_kb(kb_name)
        progress_tracker = ProgressTracker(resolved_name, base_dir)
        progress_tracker.clear()
        return {"status": "success", "message": f"Progress cleared for {kb_name}"}
    except (HTTPException, AccessError):
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _progress_age_seconds(timestamp: object) -> float | None:
    """Age of a progress snapshot timestamp in seconds, ``None`` if unknown.

    A malformed timestamp means freshness cannot be determined; callers fall
    back to their inactive/stale handling, and the anomaly is logged so a
    corrupt snapshot cannot silently disable liveness detection.
    """
    if not timestamp:
        return None
    try:
        parsed = datetime.fromisoformat(str(timestamp))
        return (datetime.now() - parsed).total_seconds()
    except (TypeError, ValueError) as exc:
        logger.warning("Cannot determine progress age from timestamp %r: %s", timestamp, exc)
        return None


@ws_router.websocket("/knowledge-bases/{kb_name}/progress")
async def websocket_progress(websocket: WebSocket, kb_name: str):
    """WebSocket endpoint for real-time progress updates"""
    from deeptutor.api.routers.auth import ws_auth_failed, ws_require_auth
    from deeptutor.multi_user.context import reset_current_user

    user_token = await ws_require_auth(websocket)
    if user_token is ws_auth_failed:
        return

    await websocket.accept()

    broadcaster = ProgressBroadcaster.get_instance()
    subscription_key = kb_name

    try:
        from deeptutor.services.workspace.knowledge import parse_kb_id

        if parse_kb_id(kb_name) is not None:
            resource = resolve_kb(kb_name)
            base_dir, kb_name = resource.base_dir, resource.name
            # Qualified catalogs use the durable polling path below, avoiding
            # the legacy broadcaster's unqualified name channel.
            subscription_key = f"{base_dir}/{kb_name}"
        else:
            base_dir = _current_kb_base_dir()
        await broadcaster.connect(subscription_key, websocket)
        progress_tracker = ProgressTracker(kb_name, base_dir)
        initial_progress = progress_tracker.get_progress()
        expected_task_id = websocket.query_params.get("task_id")
        task_manager = TaskIDManager.get_instance()

        try:
            kb_info = KnowledgeBaseManager(base_dir=str(base_dir)).get_info(kb_name)
            kb_is_ready = bool(kb_info.get("statistics", {}).get("rag_initialized"))
        except Exception:
            kb_is_ready = False

        if expected_task_id:
            progress_task_id = initial_progress.get("task_id") if initial_progress else None
            stage = initial_progress.get("stage") if initial_progress else None
            task_metadata = task_manager.get_task_metadata(expected_task_id)

            # A terminal snapshot is durable and authoritative. Always replay
            # it, including completed snapshots for already-ready KBs.
            if progress_task_id == expected_task_id and stage in {"completed", "error"}:
                await websocket.send_json({"type": "progress", "data": initial_progress})
                return

            if not task_metadata:
                # Task IDs and background asyncio tasks are process-local. If
                # the browser reconnects with an expected id that this process
                # does not know, the server was restarted (or the task was
                # evicted) and it cannot ever produce another event. Convert
                # that orphan into a durable, retryable terminal state so both
                # SSE and WebSocket consumers settle immediately.
                error_message = (
                    "Knowledge-base processing was interrupted by a server restart. "
                    "Retry the operation to continue."
                )
                if progress_task_id == expected_task_id and stage not in {
                    "completed",
                    "error",
                }:
                    progress_tracker.task_id = expected_task_id
                    progress_tracker.update(
                        ProgressStage.ERROR,
                        message=error_message,
                        error=error_message,
                        error_code="knowledge_task_interrupted",
                        retryable=True,
                    )
                    initial_progress = progress_tracker.get_progress()
                else:
                    initial_progress = {
                        "kb_name": kb_name,
                        "task_id": expected_task_id,
                        "stage": "error",
                        "message": error_message,
                        "error": error_message,
                        "error_code": "knowledge_task_interrupted",
                        "retryable": True,
                        "progress_percent": 0,
                        "timestamp": datetime.now().isoformat(),
                    }
                get_task_stream_manager().emit_failed(
                    expected_task_id,
                    error_message,
                    error_code="knowledge_task_interrupted",
                    retryable=True,
                )
                await websocket.send_json({"type": "progress", "data": initial_progress})
                return

            task_status = str(task_metadata.get("status") or "")
            if task_status in {"completed", "error", "cancelled"}:
                is_completed = task_status == "completed"
                message = (
                    "Knowledge-base processing completed."
                    if is_completed
                    else str(task_metadata.get("error") or "Knowledge-base processing failed.")
                )
                terminal_progress = {
                    "kb_name": kb_name,
                    "task_id": expected_task_id,
                    "stage": "completed" if is_completed else "error",
                    "message": message,
                    "progress_percent": 100 if is_completed else 0,
                    "timestamp": str(
                        task_metadata.get("finished_at") or datetime.now().isoformat()
                    ),
                }
                if not is_completed:
                    terminal_progress.update(
                        {
                            "error": message,
                            "error_code": "knowledge_task_failed",
                            "retryable": True,
                        }
                    )
                await websocket.send_json({"type": "progress", "data": terminal_progress})
                return

        # Fast path: no active task — send current state and close immediately
        # This prevents infinite polling loops for ready or legacy KBs.
        has_active_task = False
        initial_ts: object = None
        initial_age_seconds: float | None = None
        if initial_progress:
            stage = initial_progress.get("stage")
            if stage not in ("completed", "error", None):
                ts = initial_progress.get("timestamp")
                if ts:
                    initial_ts = ts
                    initial_age_seconds = _progress_age_seconds(ts)
                    if initial_age_seconds is not None:
                        has_active_task = initial_age_seconds < 120

        if not has_active_task and not expected_task_id:
            if kb_is_ready:
                await websocket.send_json(
                    {
                        "type": "progress",
                        "data": {
                            "stage": "completed",
                            "message": "Knowledge base is ready.",
                            "percent": 100,
                            "current": 1,
                            "total": 1,
                        },
                    }
                )
            else:
                await websocket.send_json(
                    {
                        "type": "progress",
                        "data": initial_progress
                        or {
                            "stage": "error",
                            "message": "Knowledge base needs reindex or initialization.",
                        },
                    }
                )
            return

        if initial_progress:
            stage = initial_progress.get("stage")
            timestamp = initial_progress.get("timestamp")
            progress_task_id = initial_progress.get("task_id")

            should_send = False
            if expected_task_id and progress_task_id and progress_task_id != expected_task_id:
                should_send = False
            elif expected_task_id and progress_task_id == expected_task_id:
                should_send = True
            elif stage == "error" or not kb_is_ready:
                should_send = True
            elif stage != "completed" and timestamp:
                # The same snapshot timestamp may already have been assessed
                # above; reuse that result so one corrupt timestamp yields one
                # warning instead of one per freshness check.
                age_seconds = (
                    initial_age_seconds
                    if timestamp is initial_ts
                    else _progress_age_seconds(timestamp)
                )
                if age_seconds is not None and age_seconds < 300:
                    should_send = True

            if should_send:
                await websocket.send_json({"type": "progress", "data": initial_progress})

        last_timestamp = initial_progress.get("timestamp") if initial_progress else None

        while True:
            try:
                try:
                    await asyncio.wait_for(websocket.receive_text(), timeout=1.0)
                except asyncio.TimeoutError:
                    current_progress = progress_tracker.get_progress()
                    if current_progress:
                        progress_task_id = current_progress.get("task_id")
                        if (
                            expected_task_id
                            and progress_task_id
                            and progress_task_id != expected_task_id
                        ):
                            continue
                        current_timestamp = current_progress.get("timestamp")
                        if current_timestamp != last_timestamp:
                            await websocket.send_json(
                                {"type": "progress", "data": current_progress}
                            )
                            last_timestamp = current_timestamp

                            if current_progress.get("stage") in ["completed", "error"]:
                                await asyncio.sleep(3)
                                break
                    if expected_task_id:
                        task_metadata = task_manager.get_task_metadata(expected_task_id)
                        task_status = str((task_metadata or {}).get("status") or "")
                        if task_status in {"completed", "error", "cancelled"}:
                            is_completed = task_status == "completed"
                            message = (
                                "Knowledge-base processing completed."
                                if is_completed
                                else str(
                                    (task_metadata or {}).get("error")
                                    or "Knowledge-base processing failed."
                                )
                            )
                            await websocket.send_json(
                                {
                                    "type": "progress",
                                    "data": {
                                        "kb_name": kb_name,
                                        "task_id": expected_task_id,
                                        "stage": "completed" if is_completed else "error",
                                        "message": message,
                                        "error": None if is_completed else message,
                                        "error_code": (
                                            None if is_completed else "knowledge_task_failed"
                                        ),
                                        "retryable": False if is_completed else True,
                                        "progress_percent": 100 if is_completed else 0,
                                        "timestamp": str(
                                            (task_metadata or {}).get("finished_at")
                                            or datetime.now().isoformat()
                                        ),
                                    },
                                }
                            )
                            break
                    continue

            except WebSocketDisconnect:
                break
            except Exception:
                break

    except Exception as e:
        logger.debug(f"Progress WS error: {e}")
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception as send_error:
            # Usually a client that is already gone; trace it so a genuinely
            # broken send path cannot vanish.
            logger.debug("Failed to deliver error frame on progress WS: %s", send_error)
    finally:
        await broadcaster.disconnect(subscription_key, websocket)
        try:
            await websocket.close()
        except Exception as close_error:
            # Closing an already-disconnected socket is expected; keep a trace
            # for anything else.
            logger.debug("Failed to close progress WS: %s", close_error)
        if user_token is not None:
            try:
                reset_current_user(user_token)
            except Exception as reset_error:
                # Leaking the user context is a real fault, not a disconnect.
                logger.warning("Failed to reset user context after progress WS: %s", reset_error)


def _kb_dir_identity(kb_dir: Path) -> tuple | None:
    """Tell a KB's directory from a later one with the same name."""
    try:
        info = kb_dir.stat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, getattr(info, "st_birthtime", None)


def _recheck_kb_after_scan(
    kb_ref: str, kb_name: str, base_dir: Path, identity: tuple | None
) -> tuple[KnowledgeBaseManager, dict]:
    """Resolve ``kb_ref`` again before applying a scan that ran off the event loop.

    Meanwhile the KB may have been deleted, recreated, moved to another
    workspace or taken away from this user.
    """
    manager, current_name, current_base_dir = _writable_kb(kb_ref)
    entry = _load_kb_entry_or_404(manager, current_name)
    if (current_name, Path(current_base_dir)) != (kb_name, Path(base_dir)) or (
        _kb_dir_identity(Path(base_dir) / kb_name) != identity
    ):
        raise HTTPException(
            status_code=409,
            detail=f"Knowledge base '{kb_name}' changed during the folder scan. Try again.",
        )
    return manager, entry


@router.post("/knowledge-bases/{kb_name}/link-folder", response_model=LinkedFolderInfo)
async def link_folder(kb_name: str, request: LinkFolderRequest):
    """
    Link a local folder to a knowledge base.

    This allows syncing documents from a local folder (which can be
    synced with SharePoint, Google Drive, OneLake, etc.) to the KB.

    The folder path supports:
    - Absolute paths: /Users/name/Documents or C:\\Users\\name\\Documents
    - Home directory: ~/Documents
    - Relative paths (resolved from server working directory)
    """
    try:
        manager, resolved_name, base_dir = _writable_kb(kb_name)
        kb_entry = _load_kb_entry_or_404(manager, resolved_name)
        _assert_not_connected_kb(resolved_name, kb_entry)
        kb_dir = Path(base_dir) / resolved_name
        identity = _kb_dir_identity(kb_dir)

        folder, file_count = await run_scan(
            kb_dir, scan_link_target, request.folder_path, kb_entry=kb_entry
        )

        def record_after_scan():
            manager, entry = _recheck_kb_after_scan(kb_name, resolved_name, base_dir, identity)
            _assert_not_connected_kb(resolved_name, entry)
            return manager.record_linked_folder(resolved_name, folder, file_count)

        folder_info = await asyncio.to_thread(record_after_scan)
        logger.info(f"Linked folder '{request.folder_path}' to KB '{kb_name}'")
        return LinkedFolderInfo(**folder_info)
    except (HTTPException, AccessError):
        raise
    except LinkedFolderUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as e:
        error_msg = str(e)
        if "not found" in error_msg.lower():
            raise HTTPException(status_code=404, detail=error_msg)
        raise HTTPException(status_code=400, detail=error_msg)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/knowledge-bases/{kb_name}/linked-folders", response_model=list[LinkedFolderInfo])
async def get_linked_folders(kb_name: str):
    """Get list of linked folders for a knowledge base."""
    try:
        resource = resolve_kb(kb_name)
        manager = manager_for_resource(resource)
        folders = manager.get_linked_folders(resource.name)
        return [LinkedFolderInfo(**f) for f in folders]
    except (HTTPException, AccessError):
        raise
    except ValueError:
        raise HTTPException(status_code=404, detail=f"Knowledge base '{kb_name}' not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/knowledge-bases/{kb_name}/linked-folders/{folder_id}")
async def unlink_folder(kb_name: str, folder_id: str):
    """Unlink a folder from a knowledge base."""
    try:
        manager, resolved_name, _ = _writable_kb(kb_name)
        _assert_not_connected_kb(resolved_name, _load_kb_entry_or_404(manager, resolved_name))
        success = await asyncio.to_thread(manager.unlink_folder, resolved_name, folder_id)
        if not success:
            raise HTTPException(status_code=404, detail=f"Folder '{folder_id}' not found")
        logger.info(f"Unlinked folder '{folder_id}' from KB '{kb_name}'")
        return {"message": "Folder unlinked successfully", "folder_id": folder_id}
    except (HTTPException, AccessError):
        raise
    except ValueError:
        raise HTTPException(status_code=404, detail=f"Knowledge base '{kb_name}' not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/knowledge-bases/{kb_name}/sync-folder/{folder_id}",
    response_model=SyncFolderResponse,
)
async def sync_folder(kb_name: str, folder_id: str, background_tasks: BackgroundTasks):
    """
    Sync files from a linked folder to the knowledge base.

    This scans the linked folder for supported documents and processes
    any new files that haven't been added yet.
    """
    lease = None
    kb_ref = kb_name
    try:
        manager, kb_name, kb_base_dir = _writable_kb(kb_name)
        lease = await _claim_kb_worker(kb_base_dir, kb_name)
        # See upload_files(): resolve the destination scope before queueing so a
        # failing lookup cannot leave a task-less "starting" progress entry.
        storage_workspace_id = workspace_id_for_kb_base_dir(kb_base_dir)
        kb_entry = _load_kb_entry_or_404(manager, kb_name)
        _assert_kb_writable_or_409(kb_name, kb_entry)

        # Get linked folders and find the one with matching ID
        folders = manager.get_linked_folders(kb_name)
        folder_info = next((f for f in folders if f["id"] == folder_id), None)

        if not folder_info:
            raise HTTPException(status_code=404, detail=f"Linked folder '{folder_id}' not found")

        folder_path = folder_info["path"]

        # Check for changes (new or modified files). The scan keeps the KB claimed
        # until its thread ends, even if this request is cancelled first.
        kb_dir = Path(kb_base_dir) / kb_name
        identity = _kb_dir_identity(kb_dir)
        changes = await run_scan(
            kb_dir,
            find_folder_changes,
            folder_path,
            folder_info.get("synced_files", {}),
            kb_entry=kb_entry,
            retain=lease.retain,
        )

        manager, kb_entry = _recheck_kb_after_scan(kb_ref, kb_name, kb_base_dir, identity)
        _assert_kb_writable_or_409(kb_name, kb_entry)
        kb_provider = _validate_registered_provider(
            kb_entry.get("rag_provider") or DEFAULT_PROVIDER
        )
        if folder_info not in manager.get_linked_folders(kb_name):
            raise HTTPException(
                status_code=409,
                detail="This linked folder changed or was unlinked during the scan. Try again.",
            )
        files_to_process = changes["new_files"] + changes["modified_files"]

        if not files_to_process:
            # A completed scan is a successful sync even when it found no work.
            # Persisting this timestamp makes the UI's "last successful sync"
            # truthful for empty and already-current folders as well.
            await asyncio.to_thread(manager.update_folder_sync_state, kb_name, folder_id, [])
            return SyncFolderResponse(
                message="No new or modified files to sync",
                folder_path=folder_path,
                files=[],
                new_files=0,
                modified_files=0,
                file_count=0,
                task_id=None,
            )

        logger.info(
            f"Syncing {len(files_to_process)} files from folder '{folder_path}' to KB '{kb_name}'"
        )
        task_id = _build_unique_task_id("kb_upload", f"{kb_name}_folder_{folder_id}")
        get_task_stream_manager().ensure_task(task_id)

        # NOTE: We DO NOT update sync state here anymore.
        # It is updated in run_upload_processing_task only after successful processing.
        # This prevents marking files as synced if processing fails (race condition fix).

        _mark_kb_queued_for_processing(
            manager,
            kb_name,
            task_id,
            f"Syncing {len(files_to_process)} file(s) from linked folder...",
        )

        # Add background task to process files
        accepted_snapshot = _freeze_append_indexing(kb_name, kb_base_dir, kb_provider)
        background_tasks.add_task(
            _run_owned_worker,
            lease,
            run_upload_processing_task,
            accepted_indexing_snapshot=accepted_snapshot,
            kb_name=kb_name,
            base_dir=str(kb_base_dir),
            uploaded_file_paths=files_to_process,
            task_id=task_id,
            rag_provider=kb_provider,
            folder_id=folder_id,  # Pass folder_id to update state on success
            folder_root=folder_path,  # Preserve each file's path relative to this root
            owner=get_current_user(),
            storage_workspace_id=storage_workspace_id,
        )
        lease = None  # The background worker now owns the lease.

        return SyncFolderResponse(
            message=f"Syncing {len(files_to_process)} files from linked folder",
            folder_path=folder_path,
            files=files_to_process,
            new_files=changes["new_count"],
            modified_files=changes["modified_count"],
            file_count=len(files_to_process),
            task_id=task_id,
        )
    except (HTTPException, AccessError):
        raise
    except LinkedFolderUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except WorkspaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError:
        raise HTTPException(status_code=404, detail=f"Knowledge base '{kb_name}' not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if lease is not None:
            lease.close()


class AddGitHubSourceRequest(BaseModel):
    repo: str
    branch: str = "main"
    path: str = ""
    glob: str = "*.md"


class GitHubSourceInfo(BaseModel):
    id: str
    repo: str
    branch: str
    path: str
    glob: str
    enabled: bool = True
    last_synced_sha: str = ""
    last_synced_at: str = ""
    last_sync_status: str = "pending"
    last_sync_error: str | None = None
    last_sync_truncated: bool = False
    last_sync_warning: str | None = None
    files_synced: int = 0
    added_at: str = ""


class AddZoteroSourceRequest(BaseModel):
    library_type: Literal["user", "group"] = "user"
    library_id: str = ""
    collection_key: str = ""
    collection_name: str = ""


class ZoteroSourceInfo(BaseModel):
    id: str
    library_type: str = "user"
    library_id: str
    collection_key: str = ""
    collection_name: str = ""
    enabled: bool = True
    last_synced_version: int = 0
    last_synced_at: str = ""
    last_sync_status: str = "pending"
    last_sync_error: str | None = None
    last_sync_truncated: bool = False
    last_sync_warning: str | None = None
    files_synced: int = 0
    added_at: str = ""


class AddWebSourceRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    max_depth: int = Field(default=3, ge=1, le=5)
    max_pages: int = Field(default=200, ge=1, le=200)


class BilingualPairingInfo(BaseModel):
    pairing_id: str
    source_url: str
    target_url: str
    source_file: str = ""
    target_file: str = ""
    source_lang: str = ""
    target_lang: str = ""
    pairing_method: str = "hreflang"
    updated_at: int = 0


class WebSourceInfo(BaseModel):
    id: str
    url: str
    max_depth: int = 3
    max_pages: int = 200
    enabled: bool = True
    auto_sync_enabled: bool = True
    sync_interval_hours: int = Field(default=24, ge=1, le=168)
    page_count: int = 0
    last_synced_at: str = ""
    last_sync_status: str = "pending"
    last_sync_error: str | None = None
    added_at: str = ""
    navigation: dict | None = None
    bilingual_pairings: list[dict[str, Any]] = Field(default_factory=list)


class WebSourceScheduleUpdate(BaseModel):
    auto_sync_enabled: bool
    sync_interval_hours: int = Field(default=24, ge=1, le=168)


class WebSourceSyncJobInfo(BaseModel):
    owner_id: str
    kb_name: str
    source_id: str
    state: str
    next_run_at: int
    last_run_at: int | None = None
    attempt: int = 0
    error: str | None = None
    cancel_requested: bool = False


@contextmanager
def _knowledge_source_errors(kb_name: str, *, validation_status: int = 404):
    """Translate source-service failures without duplicating route ladders."""
    try:
        yield
    except (HTTPException, AccessError):
        raise
    except ValueError as exc:
        detail = str(exc)
        status_code = (
            404 if validation_status == 404 or "not found" in detail.lower() else validation_status
        )
        if validation_status == 404:
            detail = f"KB '{kb_name}' not found"
        raise HTTPException(status_code=status_code, detail=detail) from exc
    except Exception as exc:
        logger.exception("Knowledge source operation failed for %s", kb_name)
        raise HTTPException(status_code=500, detail="Knowledge source operation failed") from exc


@router.post("/knowledge-bases/{kb_name}/github-source", response_model=GitHubSourceInfo)
async def add_github_source(kb_name: str, request: AddGitHubSourceRequest):
    with _knowledge_source_errors(kb_name, validation_status=400):
        manager, resolved_name, _ = _writable_kb(kb_name)
        info = await asyncio.to_thread(
            manager.add_github_source,
            resolved_name,
            request.repo,
            request.branch,
            request.path,
            request.glob,
        )
        return GitHubSourceInfo(**info)


@router.get("/knowledge-bases/{kb_name}/github-sources", response_model=list[GitHubSourceInfo])
async def get_github_sources(kb_name: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        return [GitHubSourceInfo(**s) for s in manager.get_github_sources(resolved_name)]


@router.delete("/knowledge-bases/{kb_name}/github-source/{source_id}")
async def remove_github_source(kb_name: str, source_id: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        if not await asyncio.to_thread(manager.remove_github_source, resolved_name, source_id):
            raise HTTPException(status_code=404, detail=f"Source '{source_id}' not found")
        return {"message": "Removed", "source_id": source_id}


class SourceSyncResponse(BaseModel):
    task_id: str | None
    source_count: int
    message: str


async def _queue_source_sync(
    kb_name: str, kind: Literal["github", "web", "zotero"], background_tasks: BackgroundTasks
):
    from deeptutor.api.utils.source_sync import run_source_sync_task

    with _knowledge_source_errors(kb_name):
        manager, name, base_dir = _writable_kb(kb_name)
        workspace_id = workspace_id_for_kb_base_dir(base_dir)
        owner = get_current_user()
        lease = await _claim_kb_worker(base_dir, name)
        try:
            entry = _load_kb_entry_or_404(manager, name)
            _assert_kb_writable_or_409(name, entry)
            if entry.get("status") in {"processing", "initializing"}:
                previous = (entry.get("progress") or {}).get("task_id") or ""
                if not previous.startswith("kb_sync_"):
                    raise HTTPException(
                        status_code=409, detail="Knowledge base is already processing."
                    )
            if kind == "github":
                listed = manager.get_github_sources(name)
            elif kind == "zotero":
                listed = manager.get_zotero_sources(name)
            else:
                listed = manager.get_web_sources(name)
            sources = [source for source in listed if source.get("enabled", True)]
            if not sources:
                return {
                    "message": f"No enabled {kind} sources",
                    "task_id": None,
                    "source_count": 0,
                }
            task_id = _build_unique_task_id(f"kb_sync_{kind}", name)
            get_task_stream_manager().ensure_task(task_id)
            tracker = ProgressTracker(name, base_dir)
            tracker.task_id = task_id
            tracker.update(ProgressStage.INITIALIZING, message_key="Syncing…", total=100)
            background_tasks.add_task(
                run_source_sync_task,
                kind=kind,
                sources=sources,
                tracker=tracker,
                owner=owner,
                storage_workspace_id=workspace_id,
                ownership=lease,
            )
            lease = None
            return {
                "message": "Source sync queued",
                "task_id": task_id,
                "source_count": len(sources),
            }
        finally:
            if lease is not None:
                lease.close()


@router.post("/knowledge-bases/{kb_name}/sync-github", response_model=SourceSyncResponse)
async def sync_github_sources(kb_name: str, background_tasks: BackgroundTasks):
    """Queue enabled GitHub sources. Follow task_id via progress or the task stream."""
    return await _queue_source_sync(kb_name, "github", background_tasks)


@router.post("/knowledge-bases/{kb_name}/zotero-source", response_model=ZoteroSourceInfo)
async def add_zotero_source(kb_name: str, request: AddZoteroSourceRequest):
    with _knowledge_source_errors(kb_name, validation_status=400):
        manager, resolved_name, _ = _writable_kb(kb_name)
        info = await asyncio.to_thread(
            manager.add_zotero_source,
            resolved_name,
            library_type=request.library_type,
            library_id=request.library_id,
            collection_key=request.collection_key,
            collection_name=request.collection_name,
        )
        return ZoteroSourceInfo(**info)


@router.get("/knowledge-bases/{kb_name}/zotero-sources", response_model=list[ZoteroSourceInfo])
async def get_zotero_sources(kb_name: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        return [ZoteroSourceInfo(**s) for s in manager.get_zotero_sources(resolved_name)]


@router.delete("/knowledge-bases/{kb_name}/zotero-source/{source_id}")
async def remove_zotero_source(kb_name: str, source_id: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        if not await asyncio.to_thread(manager.remove_zotero_source, resolved_name, source_id):
            raise HTTPException(status_code=404, detail=f"Source '{source_id}' not found")
        return {"message": "Removed", "source_id": source_id}


@router.post("/knowledge-bases/{kb_name}/sync-zotero", response_model=SourceSyncResponse)
async def sync_zotero_sources(kb_name: str, background_tasks: BackgroundTasks):
    """Queue enabled Zotero sources. Follow task_id via progress or the task stream."""
    return await _queue_source_sync(kb_name, "zotero", background_tasks)


@router.post("/knowledge-bases/{kb_name}/web-source", response_model=WebSourceInfo)
async def add_web_source(kb_name: str, request: AddWebSourceRequest):
    with _knowledge_source_errors(kb_name, validation_status=400):
        manager, resolved_name, _ = _writable_kb(kb_name)
        info = await asyncio.to_thread(
            manager.add_web_source, resolved_name, request.url, request.max_depth, request.max_pages
        )
        scheduler = get_web_source_sync_scheduler()
        scheduler.repo.ensure_source((get_current_user().id, resolved_name, str(info["id"])))
        return WebSourceInfo(**info)


@router.get("/knowledge-bases/{kb_name}/web-sources", response_model=list[WebSourceInfo])
async def get_web_sources(kb_name: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        return [WebSourceInfo(**s) for s in manager.get_web_sources(resolved_name)]


@router.delete("/knowledge-bases/{kb_name}/web-source/{source_id}")
async def remove_web_source(kb_name: str, source_id: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        if not await asyncio.to_thread(manager.remove_web_source, resolved_name, source_id):
            raise HTTPException(status_code=404, detail=f"Source '{source_id}' not found")
        await get_web_source_sync_scheduler().request_cancel(
            get_current_user().id, resolved_name, source_id
        )
        get_web_source_sync_scheduler().repo.delete(
            (get_current_user().id, resolved_name, source_id)
        )
        return {"message": "Removed", "source_id": source_id}


@router.get(
    "/knowledge-bases/{kb_name}/web-source-sync",
    response_model=list[WebSourceSyncJobInfo],
)
async def get_web_source_sync_jobs(kb_name: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        scheduler = get_web_source_sync_scheduler()
        jobs = scheduler.repo.list_jobs(get_current_user().id, resolved_name)
        return [WebSourceSyncJobInfo(**job.public_dict()) for job in jobs]


@router.get(
    "/knowledge-bases/{kb_name}/web-source/{source_id}/pairings",
    response_model=list[BilingualPairingInfo],
)
async def get_web_source_pairings(kb_name: str, source_id: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        source = next(
            (
                item
                for item in manager.get_web_sources(resolved_name)
                if item.get("id") == source_id
            ),
            None,
        )
        if source is None:
            raise HTTPException(status_code=404, detail=f"Source '{source_id}' not found")
        scheduler = get_web_source_sync_scheduler()
        repo_pairings = scheduler.repo.list_pairings(
            get_current_user().id, resolved_name, source_id
        )
        if repo_pairings:
            return [BilingualPairingInfo(**p.public_dict()) for p in repo_pairings]
        meta_pairings = source.get("bilingual_pairings") or []
        return [BilingualPairingInfo(**p) for p in meta_pairings]


@router.put(
    "/knowledge-bases/{kb_name}/web-source/{source_id}/schedule",
    response_model=WebSourceInfo,
)
async def update_web_source_schedule(
    kb_name: str,
    source_id: str,
    request: WebSourceScheduleUpdate,
):
    with _knowledge_source_errors(kb_name, validation_status=400):
        manager, resolved_name, _ = _writable_kb(kb_name)
        info = await asyncio.to_thread(
            manager.update_web_source_schedule,
            resolved_name,
            source_id,
            auto_sync_enabled=request.auto_sync_enabled,
            sync_interval_hours=request.sync_interval_hours,
        )
        scheduler = get_web_source_sync_scheduler()
        job_key = (get_current_user().id, resolved_name, source_id)
        if request.auto_sync_enabled:
            scheduler.repo.ensure_source(job_key)
        else:
            await scheduler.request_cancel(*job_key)
            scheduler.repo.delete(job_key)
        return WebSourceInfo(**info)


@router.post(
    "/knowledge-bases/{kb_name}/web-source/{source_id}/cancel",
)
async def cancel_web_source_sync(kb_name: str, source_id: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        if not any(item.get("id") == source_id for item in manager.get_web_sources(resolved_name)):
            raise HTTPException(status_code=404, detail=f"Source '{source_id}' not found")
        cancelled = await get_web_source_sync_scheduler().request_cancel(
            get_current_user().id, resolved_name, source_id
        )
        if not cancelled:
            raise HTTPException(status_code=409, detail="Synchronization job cannot be cancelled")
        return {"message": "Cancellation requested", "source_id": source_id}


@router.post(
    "/knowledge-bases/{kb_name}/web-source/{source_id}/retry",
)
async def retry_web_source_sync(kb_name: str, source_id: str):
    with _knowledge_source_errors(kb_name):
        manager, resolved_name, _ = _writable_kb(kb_name)
        source = next(
            (
                item
                for item in manager.get_web_sources(resolved_name)
                if item.get("id") == source_id
            ),
            None,
        )
        if source is None:
            raise HTTPException(status_code=404, detail=f"Source '{source_id}' not found")
        if not source.get("enabled", True) or not source.get("auto_sync_enabled", True):
            raise HTTPException(
                status_code=409,
                detail="Enable the source and automatic synchronization before retrying",
            )
        retried = await get_web_source_sync_scheduler().retry(
            get_current_user().id, resolved_name, source_id
        )
        if not retried:
            raise HTTPException(status_code=404, detail="Synchronization job not found")
        return {"message": "Retry scheduled", "source_id": source_id}


@router.post("/knowledge-bases/{kb_name}/sync-web", response_model=SourceSyncResponse)
async def sync_web_sources(kb_name: str, background_tasks: BackgroundTasks):
    """Queue enabled web sources. Follow task_id via progress or the task stream."""
    return await _queue_source_sync(kb_name, "web", background_tasks)

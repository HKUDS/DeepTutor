"""Import a data-migration export ZIP into a new workspace of the importing account.

Stage 1 imports SQLite conversations with their attachments, generated outputs
and presented files. Every other store in the bundle is reported as not
imported. The upload is validated into a private, expiring preview first; the
confirmed import builds the workspace beside the managed root, publishes it
with one rename and only then registers it. An ``import`` journal lets
recovery remove exactly that new workspace and nothing else.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from typing import Any, BinaryIO
from urllib.parse import unquote
import uuid
import zipfile

from packaging.version import InvalidVersion, Version

from deeptutor.__version__ import __version__
from deeptutor.core.identities import LOCAL_ADMIN_ID
from deeptutor.services.file_io import atomic_write_json, atomic_write_text, read_text
from deeptutor.services.path_service import PathService, get_path_service
from deeptutor.services.request_access import get_current_user_or_none
from deeptutor.services.workspace.activity import data_activity
from deeptutor.services.workspace.context import WorkspacePathService, WorkspaceScope
from deeptutor.services.workspace.data_migration import (
    _backend,
    _feature_path,
    _files,
    _journal_root,
    _journal_rows,
    _rebind_feature_urls,
    assert_no_pending_recovery,
    store_schema_version,
)
from deeptutor.services.workspace.migration_bundle import (
    MAX_UPLOAD_BYTES,
    Bundle,
    BundleError,
    assert_free_space,
    check_central_directory,
    read_manifest,
    safe_members,
    verify_and_extract,
)
from deeptutor.services.workspace.models import WorkspaceError
from deeptutor.services.workspace.references import rebind_local_urls
from deeptutor.utils.secret_files import ensure_private_directory

PREVIEW_TTL = timedelta(hours=1)
# Stores stage 1 restores; everything else in a bundle is listed as not imported.
IMPORTED_STORES = ("sessions", "attachments", "outputs", "presentations", "chat")
_FILE_STORES = ("attachments", "outputs", "chat")
_CHAT_DATABASE = "sessions/chat_history.db"
_PRESENTATION = re.compile(r"presentations/ws_[0-9a-f]{32}/(items|blobs)/[^/]+")
_ID = re.compile(r"[0-9a-f]{32}")
_WORKSPACE_ID = re.compile(r"ws_[0-9a-f]{32}")
_MARKER = "import-operation"
_KB_KEYS = {"knowledge_bases", "knowledgeBases", "kb_name", "kbName", "kb_names", "kbNames"}
_HISTORY_KEYS = {"history_references", "historyReferences", "parent_session_id"}
_WORKSPACE_KEYS = {"workspace_id", "workspaceId", "data_workspace_id", "dataWorkspaceId"}
_ATTACHMENT_URL = re.compile(
    r"/files/attachments/([^/?#\s\"'<>\\)\]]+)/([^/?#\s\"'<>\\)\]]+)/([^?#\s\"'<>\\)\]]+)"
)
_ITEM_PATH = re.compile(r"/files/workspace-items/ws_[0-9a-f]{32}/")
_FINAL_TURN_STATUSES = ("completed", "failed", "cancelled")
_REQUIRED_COLUMNS = {
    "sessions": {"id", "title", "preferences_json"},
    "messages": {"id", "session_id", "role", "content"},
    "turns": {"id", "session_id", "status"},
    "turn_events": {"turn_id", "seq"},
}
_IMPORTED = "SELECT id FROM temp.imported_sessions"
# Session-owned rows only: detached notebook rows left by export pruning stay out.
_COPIED_TABLES = (
    ("sessions", "1"),
    ("messages", f"session_id IN ({_IMPORTED})"),
    ("turns", f"session_id IN ({_IMPORTED})"),
    (
        "turn_events",
        f"turn_id IN (SELECT id FROM archive.turns WHERE session_id IN ({_IMPORTED}))",
    ),
    (
        "notebook_categories",
        "id IN (SELECT category_id FROM archive.notebook_entry_categories WHERE entry_id IN "
        f"(SELECT id FROM archive.notebook_entries WHERE session_id IN ({_IMPORTED})))",
    ),
    ("notebook_entries", f"session_id IN ({_IMPORTED})"),
    (
        "notebook_entry_categories",
        f"entry_id IN (SELECT id FROM archive.notebook_entries WHERE session_id IN ({_IMPORTED}))",
    ),
    ("assessment_attempts", f"session_id IN ({_IMPORTED})"),
    # The application's capture trigger already seeded review state for the
    # copied mistakes; the archive's own state replaces it.
    (
        "practice_review_state",
        f"entry_id IN (SELECT id FROM archive.notebook_entries WHERE session_id IN ({_IMPORTED}))",
    ),
    (
        "practice_review_events",
        f"entry_id IN (SELECT id FROM archive.notebook_entries WHERE session_id IN ({_IMPORTED}))",
    ),
)

_BLOCKERS = {
    "pocketbase_bundle": "This ZIP was exported from a PocketBase conversation store. "
    "Importing PocketBase data is not supported yet.",
    "pocketbase_destination": "This server stores conversations in PocketBase. "
    "Importing into PocketBase is not supported yet.",
    "knowledge_base": "These conversations use a knowledge base. "
    "Importing knowledge bases is not supported yet.",
    "active_turn": "These conversations have an answer that never finished.",
    "missing_attachment": "Attachments of these conversations are missing from the ZIP.",
    "empty": "This ZIP contains nothing that can be imported yet.",
}


_WARNINGS = {
    "unknown_version": "This ZIP comes from an older DeepTutor that did not record its version; "
    "its contents were checked directly.",
    "unknown_presentation": "Some presented files use an unknown layout and were skipped.",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _owner() -> str:
    user = get_current_user_or_none()
    return user.id if user is not None else LOCAL_ADMIN_ID


def _account_paths() -> PathService:
    """Account-level paths, even while a workspace is active."""
    paths = get_path_service()
    return paths.account if isinstance(paths, WorkspacePathService) else paths


def _imports_dir() -> Path:
    return _account_paths().get_runtime_state_dir() / "data-imports"


def _imports_root() -> Path:
    root = _imports_dir()
    ensure_private_directory(root)
    return root


def _blocker(code: str, message: str | None = None, titles: Iterable[str] = ()) -> dict:
    return {
        "code": code,
        "message": message or _BLOCKERS[code],
        "conversations": sorted(set(titles)),
    }


def _warning(code: str) -> dict:
    return {"code": code, "message": _WARNINGS[code]}


def _json(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in {"{", "["}:
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _mentions_knowledge(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _KB_KEYS and item:
                return True
            if key in {"kind", "type"} and item == "knowledge_base":
                return True
            if _mentions_knowledge(item):
                return True
        return False
    if isinstance(value, list):
        return any(_mentions_knowledge(item) for item in value)
    return isinstance(value, str) and "/api/knowledge-bases/" in value


def _history(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _HISTORY_KEYS:
                refs = item if isinstance(item, list) else [item]
                found.update(ref for ref in refs if isinstance(ref, str) and ref)
            else:
                found |= _history(item)
    elif isinstance(value, list):
        for item in value:
            found |= _history(item)
    return found


def _readonly(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    conn.execute("PRAGMA trusted_schema = OFF")
    return conn


def _is_database(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(16) == b"SQLite format 3\x00"


def _damaged(path: Path, root: Path) -> BundleError:
    return BundleError(f"A database in the ZIP is damaged: {path.relative_to(root).as_posix()}.")


@contextmanager
def _archive_database(path: Path, root: Path) -> Iterator[sqlite3.Connection]:
    """Open an extracted database read-only; any SQLite failure means it is damaged."""
    try:
        with closing(_readonly(path)) as conn:
            yield conn
    except sqlite3.Error as exc:
        raise _damaged(path, root) from exc


def _columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    exists = conn.execute(
        f"SELECT 1 FROM {schema}.sqlite_master WHERE type = 'table' AND name = ?",  # nosec B608 - fixed schema name
        (table,),
    ).fetchone()
    if not exists:
        return []
    return [row[1] for row in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]


def _extract(path: str) -> bool:
    store = path.split("/", 1)[0]
    if store == "sessions":
        return path == _CHAT_DATABASE
    if store == "presentations":
        return bool(_PRESENTATION.fullmatch(path))
    return store in _FILE_STORES and "/" in path


def _inspect(archive: zipfile.ZipFile, destination: Path) -> dict:
    members = safe_members(archive)
    bundle = read_manifest(archive, members)
    stores = {path.split("/", 1)[0] for path in bundle.files if "/" in path} | set(bundle.stores)
    report: dict[str, Any] = {
        "manifest_version": bundle.version,
        "app_version": bundle.app_version,
        "session_backend": bundle.session_backend,
        "conversation_count": 0,
        "message_count": 0,
        "attachment_count": 0,
        "file_count": 0,
        "bytes": 0,
        "not_imported": sorted(stores - set(IMPORTED_STORES)),
        "blockers": [],
        "warnings": [],
    }
    blockers = report["blockers"]
    if bundle.pocketbase:
        blockers.append(_blocker("pocketbase_bundle"))
    if _backend() == "pocketbase":
        blockers.append(_blocker("pocketbase_destination"))
    if bundle.app_version is None:
        report["warnings"].append(_warning("unknown_version"))
    else:
        try:
            newer = Version(bundle.app_version) > Version(__version__)
        except InvalidVersion as exc:
            raise BundleError("The export manifest has an invalid app version.") from exc
        if newer:
            blockers.append(
                _blocker(
                    "newer_app",
                    f"This ZIP was made by DeepTutor {bundle.app_version}, which is newer than "
                    f"this server ({__version__}). Update DeepTutor before importing it.",
                )
            )
    for store, schema in sorted(bundle.stores.items()):
        if schema > store_schema_version(store):
            blockers.append(_newer_schema(store, schema))
    if blockers:
        return report
    if any(
        path.startswith("presentations/") and not _PRESENTATION.fullmatch(path)
        for path in bundle.files
    ):
        report["warnings"].append(_warning("unknown_presentation"))
    report["bytes"] = verify_and_extract(archive, members, bundle, destination, extract=_extract)
    _analyse(bundle, destination, report)
    database = destination / _CHAT_DATABASE
    if not report["blockers"] and database.exists():
        # Copy once now, so rows the application schema rejects surface here
        # rather than when the import is confirmed.
        scratch = destination.parent / "check"
        assert_free_space(destination.parent, database.stat().st_size)
        try:
            _copy_sessions(database, scratch / "chat_history.db", f"ws_{'0' * 32}")
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    return report


def _newer_schema(store: str, schema: int) -> dict:
    blocker = _blocker(
        "newer_schema",
        f"The {store} data in this ZIP uses a newer format (version {schema}) than this "
        f"server supports (version {store_schema_version(store)}). Update DeepTutor first.",
    )
    return {**blocker, "store": store}


def _analyse(bundle: Bundle, root: Path, report: dict) -> None:
    for path in _files(root):
        if _is_database(path):
            with _archive_database(path, root) as conn:
                if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise _damaged(path, root)
    report["attachment_count"] = sum(1 for _ in _files(root / "attachments"))
    report["file_count"] = sum(
        1 for path in bundle.files if _extract(path) and path != _CHAT_DATABASE
    )
    database = root / _CHAT_DATABASE
    if not database.exists():
        if not report["file_count"]:
            report["blockers"].append(_blocker("empty"))
        return
    if not _is_database(database):
        raise _damaged(database, root)
    from deeptutor.services.session.sqlite_store import SCHEMA_VERSION
    from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore

    attachments = LocalDiskAttachmentStore(root / "attachments")
    with _archive_database(database, root) as conn:
        schema = conn.execute("PRAGMA user_version").fetchone()[0]
        if schema > SCHEMA_VERSION:
            report["blockers"].append(_newer_schema("sessions", schema))
            return
        columns = {table: set(_columns(conn, "main", table)) for table in _REQUIRED_COLUMNS}
        if any(not required <= columns[table] for table, required in _REQUIRED_COLUMNS.items()):
            raise BundleError("The conversation database in the ZIP has an unexpected layout.")
        titles: dict[str, str] = {}
        knowledge: set[str] = set()
        history: dict[str, set[str]] = {}
        missing: set[str] = set()

        def inspect(session_id: str, values: Iterable[Any]) -> None:
            for value in values:
                if not isinstance(value, str):
                    continue
                parsed = _json(value)
                if _mentions_knowledge(parsed):
                    knowledge.add(session_id)
                history.setdefault(session_id, set()).update(_history(parsed))
                for match in _ATTACHMENT_URL.finditer(value):
                    sid, aid, name = (unquote(part) for part in match.groups())
                    if (
                        attachments.resolve_path(session_id=sid, attachment_id=aid, filename=name)
                        is None
                    ):
                        missing.add(session_id)

        for session_id, title, preferences in conn.execute(
            "SELECT id, title, preferences_json FROM sessions"
        ):
            titles[session_id] = title or session_id
            inspect(session_id, [preferences])
        message_columns = [
            name
            for name in ("content", "attachments_json", "metadata_json", "events_json")
            if name in columns["messages"]
        ]
        for row in conn.execute(
            f"SELECT session_id, {', '.join(message_columns)} FROM messages"  # nosec B608 - fixed column names
        ):
            if row[0] in titles:  # Messages of a missing conversation are not copied.
                report["message_count"] += 1
            inspect(row[0], row[1:])
        event_columns = [
            f"e.{name}" for name in ("content", "metadata_json") if name in columns["turn_events"]
        ]
        if event_columns:
            for row in conn.execute(
                f"SELECT t.session_id, {', '.join(event_columns)} FROM turn_events e "  # nosec B608 - fixed column names
                "JOIN turns t ON t.id = e.turn_id"
            ):
                inspect(row[0], row[1:])
        active = {
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT session_id FROM turns WHERE status NOT IN (?, ?, ?)",
                _FINAL_TURN_STATUSES,
            )
        }
    # A conversation continuing another one depends on that one's sources.
    changed = True
    while changed:
        changed = False
        for session_id, refs in history.items():
            if session_id not in knowledge and refs & knowledge:
                knowledge.add(session_id)
                changed = True
    report["conversation_count"] = len(titles)
    for code, sessions in (
        ("knowledge_base", knowledge),
        ("active_turn", active),
        ("missing_attachment", missing),
    ):
        if sessions & titles.keys():
            report["blockers"].append(
                _blocker(code, titles=(titles[sid] for sid in sessions if sid in titles))
            )
    if not titles and not report["file_count"]:
        report["blockers"].append(_blocker("empty"))


def _public(record: dict) -> dict:
    return {"preview_id": record["id"], "expires_at": record["expires_at"], **record["report"]}


def _expired(record: dict) -> bool:
    try:
        return datetime.fromisoformat(record["expires_at"]) <= _now()
    except (KeyError, TypeError, ValueError):
        return True


def _prune(root: Path, *, keep: str = "", superseded: bool = False) -> None:
    """Delete expired previews and, when ``superseded``, every other unpacked one.

    Callers hold a data lease, so no import is building from a deleted preview.
    """
    cutoff = (_now() - PREVIEW_TTL).timestamp()
    for entry in root.iterdir():
        if entry.name == keep or not _ID.fullmatch(entry.name) or entry.is_symlink():
            continue
        try:
            record = json.loads(read_text(entry / "preview.json"))
        except (OSError, ValueError):
            # A preview still being validated has no record yet.
            stale = entry.stat().st_mtime < cutoff
        else:
            # A confirmed preview keeps only its small result until it expires.
            stale = (
                not isinstance(record, dict)
                or _expired(record)
                or (superseded and not record.get("result"))
            )
        if stale:
            shutil.rmtree(entry, ignore_errors=True)


def sweep_expired_previews() -> None:
    """Startup housekeeping: delete the current account's expired previews."""
    root = _imports_dir()
    if not root.is_dir():
        return
    try:
        with data_activity(exclusive=True):
            _prune(root)
    except (WorkspaceError, OSError):
        pass  # Busy or unreadable: the account's next preview prunes them.


def _supersede_previews(keep: str = "") -> None:
    # Never prune while an import holds the exclusive lease: it may be
    # building from one of these previews.
    try:
        with data_activity():
            _prune(_imports_root(), keep=keep, superseded=True)
    except WorkspaceError:
        pass


def preview_import(upload: BinaryIO) -> dict:
    """Validate an uploaded ZIP into a private preview that expires after an hour.

    A new preview replaces the account's earlier unconfirmed ones, so at most
    one unpacked bundle per account waits for confirmation.
    """
    upload.seek(0, os.SEEK_END)
    size = upload.tell()
    if size > MAX_UPLOAD_BYTES:
        raise BundleError("The ZIP is larger than 1 GiB.")
    check_central_directory(upload, size)
    _supersede_previews()
    upload.seek(0)
    preview_id = uuid.uuid4().hex
    root = _imports_root() / preview_id
    root.mkdir()
    try:
        try:
            archive = zipfile.ZipFile(upload)
        except (zipfile.BadZipFile, OSError, ValueError) as exc:
            raise BundleError("This file is not a readable ZIP archive.") from exc
        with archive:
            report = _inspect(archive, root / "bundle")
        if report["blockers"]:
            shutil.rmtree(root / "bundle", ignore_errors=True)
        created = _now()
        record = {
            "id": preview_id,
            "owner": _owner(),
            "created_at": created.isoformat(),
            "expires_at": (created + PREVIEW_TTL).isoformat(),
            "report": report,
        }
        atomic_write_json(root / "preview.json", record)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    # Another upload may have finished meanwhile; the newest preview wins.
    _supersede_previews(keep=preview_id)
    return _public(record)


def _load_preview(preview_id: str) -> tuple[Path, dict]:
    root = _imports_root() / preview_id
    missing = WorkspaceError("Import preview not found. Upload the ZIP again.")
    if not _ID.fullmatch(preview_id) or not (root / "preview.json").is_file():
        raise missing
    try:
        record = json.loads(read_text(root / "preview.json"))
    except (OSError, ValueError) as exc:
        raise missing from exc
    if not isinstance(record, dict) or record.get("owner") != _owner():
        raise missing
    if _expired(record):
        shutil.rmtree(root, ignore_errors=True)
        raise WorkspaceError("This import preview expired. Upload the ZIP again.")
    return root, record


def _tree_size(root: Path) -> int:
    return sum(path.stat().st_size for path in _files(root))


def _rewrite_text(text: str, workspace_id: str) -> str:
    # Presented files move under the new workspace's own presentation root.
    text = _ITEM_PATH.sub(f"/files/workspace-items/{workspace_id}/", text)
    return rebind_local_urls(text, workspace_id)


def _rebind_ids(value: Any, workspace_id: str) -> Any:
    if isinstance(value, dict):
        return {
            key: workspace_id
            if key in _WORKSPACE_KEYS and isinstance(item, str)
            else _rebind_ids(item, workspace_id)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_rebind_ids(item, workspace_id) for item in value]
    return value


def _rebind_value(table: str, column: str, value: Any, workspace_id: str) -> Any:
    if not isinstance(value, str):
        return value
    if column in {"preferences_json", "metadata_json"}:
        parsed = _json(value)
        if isinstance(parsed, (dict, list)):
            parsed = _rebind_ids(parsed, workspace_id)
            if table == "sessions" and isinstance(parsed, dict):
                parsed["workspace_id"] = workspace_id
            value = json.dumps(parsed, ensure_ascii=False)
    if "/files/" in value or "/api/" in value:
        value = _rewrite_text(value, workspace_id)
    return value


def _copy_rows(source: Path, destination: Path, workspace_id: str) -> int:
    """Copy rows into a database built from the application's own schema.

    The archive database itself is never installed, so archive-supplied
    triggers, views and extra tables cannot come along. IDs, branches and
    event order are kept.
    """
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    SQLiteSessionStore(destination)
    with closing(sqlite3.connect(destination.resolve().as_uri(), uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema = OFF")
        conn.execute(
            "ATTACH DATABASE ? AS archive", (f"{source.resolve().as_uri()}?mode=ro&immutable=1",)
        )
        conn.execute("BEGIN IMMEDIATE")
        for table, _ in _COPIED_TABLES:
            if (
                "id" in _columns(conn, "archive", table)
                and conn.execute(
                    f'SELECT 1 FROM archive."{table}" WHERE id IS NULL LIMIT 1'  # nosec B608 - fixed table names
                ).fetchone()
            ):
                raise BundleError("The conversation database in the ZIP has rows without an ID.")
        conn.execute("CREATE TEMP TABLE imported_sessions AS SELECT id FROM archive.sessions")
        for table, where in _COPIED_TABLES:
            available = _columns(conn, "main", table)
            columns = [name for name in _columns(conn, "archive", table) if name in available]
            if not columns:
                continue
            names = ", ".join(f'"{name}"' for name in columns)
            insert = (
                f"INSERT {'OR REPLACE ' if table == 'practice_review_state' else ''}"
                f'INTO main."{table}" ({names}) VALUES ({", ".join("?" for _ in columns)})'
            )
            cursor = conn.execute(f'SELECT {names} FROM archive."{table}" WHERE {where}')  # nosec B608 - fixed tables, archive columns intersected with the application schema
            while rows := cursor.fetchmany(500):
                conn.executemany(
                    insert,  # nosec B608 - fixed tables, quoted application columns
                    [
                        tuple(
                            _rebind_value(table, name, value, workspace_id)
                            for name, value in zip(columns, row, strict=True)
                        )
                        for row in rows
                    ],
                )
        expected = conn.execute("SELECT count(*) FROM archive.sessions").fetchone()[0]
        copied = conn.execute("SELECT count(*) FROM main.sessions").fetchone()[0]
        if copied != expected or conn.execute("PRAGMA main.foreign_key_check").fetchone():
            raise WorkspaceError("The imported conversations could not be verified.")
        conn.commit()
        conn.execute("DETACH DATABASE archive")
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise WorkspaceError("The imported conversations could not be verified.")
    return copied


def _copy_sessions(source: Path, destination: Path, workspace_id: str) -> int:
    try:
        return _copy_rows(source, destination, workspace_id)
    except sqlite3.Error as exc:
        raise BundleError(
            f"The conversation database in the ZIP is inconsistent and cannot be imported ({exc})."
        ) from exc


def _copy_file(source: Path, target: Path) -> None:
    if target.exists():
        if _digest(target) != _digest(source):
            raise WorkspaceError(f"The ZIP contains conflicting copies of {target.name}.")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build(bundle: Path, stage: Path, workspace_id: str, operation_id: str) -> None:
    stage.mkdir()
    marker = stage / ".deeptutor" / _MARKER
    marker.parent.mkdir()
    marker.write_text(operation_id, encoding="utf-8")
    account = _account_paths()
    paths = WorkspacePathService(
        account, WorkspaceScope(workspace_id, account.workspace_root, stage)
    )
    if (bundle / _CHAT_DATABASE).exists():
        _copy_sessions(bundle / _CHAT_DATABASE, paths.get_chat_history_db(), workspace_id)
    for store in _FILE_STORES:
        source = bundle / store
        if not source.is_dir():
            continue
        target = _feature_path(paths, store)
        for path in _files(source):
            _copy_file(path, target / path.relative_to(source))
        if store == "attachments":
            continue  # Uploads are user content and stay byte-identical.
        for path in _files(target):
            if path.suffix in {".json", ".md", ".html"}:
                try:
                    original = path.read_text(encoding="utf-8")
                except UnicodeError:
                    continue
                updated = _ITEM_PATH.sub(f"/files/workspace-items/{workspace_id}/", original)
                if updated != original:
                    atomic_write_text(path, updated)
        _rebind_feature_urls(target, workspace_id)
    source = bundle / "presentations"
    target = _feature_path(paths, "presentations") / workspace_id
    for path in _files(source):
        kind = path.parent.name
        destination = target / kind / path.name
        if kind == "blobs":
            _copy_file(path, destination)
            continue
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise WorkspaceError("A presented file in the ZIP is unreadable.") from exc
        if not isinstance(item, dict):
            raise WorkspaceError("A presented file in the ZIP is unreadable.")
        item.update(
            workspace_id=workspace_id,
            data_workspace_id=workspace_id,
            url=_rewrite_text(str(item.get("url") or ""), workspace_id),
        )
        content = json.dumps(item, ensure_ascii=False)
        if destination.exists() and destination.read_text(encoding="utf-8") != content:
            raise WorkspaceError(f"The ZIP contains conflicting copies of {path.name}.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")


def validate_import_journal(row: dict) -> None:
    """Recovery may delete the paths a journal names, so pin them to their shape."""
    if row.get("status") not in {
        "preparing",
        "recovery_required",
        "failed",
        "completed",
        "recovered",
    }:
        raise ValueError("journal status is missing or invalid")
    plan = row.get("plan")
    if not isinstance(plan, dict):
        raise ValueError("journal recovery plan is missing or invalid")
    workspace_id, root, stage = plan.get("workspace_id"), plan.get("root"), plan.get("stage")
    if (
        not isinstance(workspace_id, str)
        or not _WORKSPACE_ID.fullmatch(workspace_id)
        or not isinstance(root, str)
        or not isinstance(stage, str)
        or Path(root).name != workspace_id
        or Path(stage).name != f".import-{row['id']}"
        or Path(root).parent != Path(stage).parent
    ):
        raise ValueError("journal recovery plan is missing or invalid")


def recover_import(result: dict) -> None:
    """Remove the new workspace of an unfinished import; touch nothing else."""
    from deeptutor.services.workspace import get_content_workspace_service

    plan = result["plan"]
    service = get_content_workspace_service()
    root, stage = Path(plan["root"]), Path(plan["stage"])
    managed = service._managed_root().resolve()
    if root.parent.resolve() != managed:
        raise WorkspaceError("Recovery paths do not match this workspace. No files were removed.")
    marker = root / ".deeptutor" / _MARKER
    if root.exists() and (
        root.is_symlink()
        or not marker.is_file()
        or marker.read_text(encoding="utf-8").strip() != result["id"]
    ):
        raise WorkspaceError(
            "The workspace folder was not created by this import. No files were removed."
        )
    service.remove_imported_registration(plan["workspace_id"], root)
    # The stage name embeds this operation's id, so nothing else can own it.
    for path in (stage, root):
        if path.is_symlink():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)


def _finished_import(preview_id: str) -> dict | None:
    """The result of a completed import whose preview record missed it in a crash."""
    for _path, row in _journal_rows():
        if not isinstance(row, dict):
            continue
        plan = row.get("plan")
        if (
            row.get("kind") == "import"
            and row.get("status") == "completed"
            and isinstance(plan, dict)
            and plan.get("preview_id") == preview_id
            and isinstance(row.get("result"), dict)
        ):
            return row["result"]
    return None


def import_bundle(preview_id: str, workspace_name: str) -> dict:
    """Create a new workspace from a validated preview. Repeating returns the same result."""
    from deeptutor.services.workspace import get_content_workspace_service

    name = workspace_name.strip()
    if not name or len(name) > 100:
        raise WorkspaceError("A workspace name must contain 1 to 100 characters.")
    with data_activity(exclusive=True):
        root, record = _load_preview(preview_id)
        _prune(_imports_root(), keep=preview_id)
        if record.get("result"):
            return record["result"]
        finished = _finished_import(preview_id)
        if finished is not None:
            record["result"] = finished
            atomic_write_json(root / "preview.json", record)
            shutil.rmtree(root / "bundle", ignore_errors=True)
            return finished
        report = record["report"]
        if report["blockers"]:
            raise WorkspaceError(
                "This ZIP cannot be imported: "
                + " ".join(blocker["message"] for blocker in report["blockers"])
            )
        if _backend() == "pocketbase":
            raise WorkspaceError(_BLOCKERS["pocketbase_destination"])
        assert_no_pending_recovery(reject_unreadable=True)
        service = get_content_workspace_service()
        service.assert_available()
        managed = service._managed_root()
        ensure_private_directory(managed)
        bundle = root / "bundle"
        assert_free_space(managed, _tree_size(bundle))
        operation_id = uuid.uuid4().hex
        workspace_id = f"ws_{uuid.uuid4().hex}"
        final = managed / workspace_id
        stage = managed / f".import-{operation_id}"
        journal = _journal_root() / operation_id / "operation.json"
        journal.parent.mkdir()
        result: dict[str, Any] = {
            "id": operation_id,
            "kind": "import",
            "status": "preparing",
            "created_at": _now().isoformat(),
            "plan": {
                "workspace_id": workspace_id,
                "workspace_name": name,
                "root": str(final),
                "stage": str(stage),
                "preview_id": preview_id,
            },
        }
        atomic_write_json(journal, result)
        try:
            _build(bundle, stage, workspace_id, operation_id)
            if final.exists():
                raise WorkspaceError("The new workspace folder already exists.")
            os.rename(stage, final)
            service.register_imported_workspace(workspace_id, final, name)
        except Exception as exc:
            try:
                recover_import(result)
            except Exception as cleanup:
                result.update(status="recovery_required", error=f"{exc}; recovery: {cleanup}")
                atomic_write_json(journal, result)
                raise WorkspaceError(
                    "Import interrupted; use Recover to remove the partial workspace."
                ) from exc
            result.update(status="failed", error=str(exc))
            atomic_write_json(journal, result)
            raise
        summary = {
            "operation_id": operation_id,
            "workspace_id": workspace_id,
            "workspace_name": name,
            "conversation_count": report["conversation_count"],
            "attachment_count": report["attachment_count"],
            "file_count": report["file_count"],
        }
        result.update(status="completed", result=summary)
        atomic_write_json(journal, result)
        (final / ".deeptutor" / _MARKER).unlink(missing_ok=True)
        record["result"] = summary
        atomic_write_json(root / "preview.json", record)
        shutil.rmtree(bundle, ignore_errors=True)
        return summary

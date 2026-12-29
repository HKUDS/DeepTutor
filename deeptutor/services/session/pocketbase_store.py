"""
PocketBase-backed session store.

Implements SessionStoreProtocol using PocketBase collections for all durable
storage.  The key performance design:

- Most methods make direct PocketBase HTTP calls. These are called at most a
  handful of times per turn (create, get, update status, add message) and the
  ~5–10 ms overhead is acceptable.

- Turn events are flushed before a terminal status is committed.  This makes
  the PocketBase and SQLite backends share one durability contract: DONE never
  races a detached upload task and shutdown cannot silently lose trace rows.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime
from functools import wraps
import json
import logging
import math
import re
import threading
import time
from typing import Any, Sequence
import uuid

from deeptutor.core.turn_status import (
    ACTIVE_TURN_STATUSES,
    ALL_TURN_STATUSES,
    TERMINAL_TURN_STATUSES,
)
from deeptutor.services.session.protocol import ActiveTurnConflict
from deeptutor.services.workspace.context import current_workspace_id

from .ask_user_trace import filter_ask_user_events
from .event_preview import MAX_TRACE_PREVIEW_EVENTS, compact_trace_preview
from .pocketbase_ownership_runtime import (
    PROTECTED_TURN_FIELD,
    PocketBaseOwnershipError,
    current_turn_writer,
    ensure_ready,
    ownership_enabled,
    ownership_write,
)
from .provider_response_state import redact_private_message_metadata
from .recovery_events import worker_loss_events
from .scope import StoreScope
from .search import bounded_search_excerpt, normalize_search_query
from .workspace_preferences import upgrade_workspace_preferences

logger = logging.getLogger(__name__)

_VALID_ID = re.compile(r"^[a-zA-Z0-9_-]+$")
# The deployed PocketBase messages collection has no parent column. Keep the
# link inside its JSON metadata until the collection schema can be upgraded.
_PARENT_MESSAGE_METADATA_KEY = "_parent_message_id"
_SUMMARY_CURSOR_PREFERENCE_KEY = "_summary_message_id"
# Legacy and concurrent writes can share both timestamps. Use the record id
# only as a deterministic final tie-breaker for forward and reverse reads.
_MESSAGE_ORDER = "msg_created_at,created,id"
_LATEST_MESSAGE_ORDER = "-msg_created_at,-created,-id"


class _Omitted:
    """Distinguish an omitted parent on legacy writes from an explicit root."""


_PARENT_OMITTED = _Omitted()


def _restore_legacy_links(rows: list[dict[str, Any]]) -> None:
    """Give only the old, unlinked prefix a linear lineage in memory.

    The first recorded parent, including an explicit null root, ends the
    legacy prefix. History and source selection must walk the same links.
    """
    previous = None
    for row in rows:
        if "parent_message_id" in row:
            break
        if previous is not None:
            row["parent_message_id"] = previous
        previous = row.get("id")


def _captured_store_context(method):
    """Provider-created stores cannot be redirected by a later ambient scope."""

    @wraps(method)
    async def call(self, *args, **kwargs):
        if self.store_scope is None:
            return await method(self, *args, **kwargs)
        from deeptutor.multi_user.context import get_current_user
        from deeptutor.services.workspace.context import workspace_context

        if get_current_user().id != self.store_scope.owner_id:
            raise ValueError("Session store belongs to another account.")
        with workspace_context(self._workspace_scope):
            return await method(self, *args, **kwargs)

    return call


def _validate_id(value: str, name: str = "id") -> str:
    if not _VALID_ID.match(value):
        raise ValueError(f"Invalid {name}: {value!r}")
    return value


def _json_loads(value: Any, default: Any) -> Any:
    if not value:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def _pb():
    """Return the shared PocketBase client."""
    from deeptutor.services.pocketbase_client import get_pb_client

    return get_pb_client()


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        return default


def _current_user_id() -> str:
    """Id of the request-scoped current user, used to isolate session rows.

    PocketBase is a single shared server queried by one process-wide
    admin-authenticated client, so it has no filesystem-level isolation. Every
    session row is therefore scoped by ``user_id`` (the SQLite backend isolates
    via a per-user database file instead — see ``get_sqlite_session_store``).
    This reads the same ``_current_user`` ContextVar that the SQLite path
    service resolves against, so the two backends share one source of truth and
    are equally reliable across HTTP, WebSocket, and turn-runtime threads. Falls
    back to the local-admin id in single-user / no-auth mode.

    The id is validated (it always matches ``_VALID_ID`` for real users — a
    PocketBase record id, a ``u_<hex>`` id, or ``local-admin``) so it is safe to
    interpolate into a PocketBase filter string.
    """
    from deeptutor.multi_user.context import get_current_user

    return _validate_id(get_current_user().id, "user_id")


def _find_session_record(
    pb: Any, session_id: str, user_id: str, *, recycled: bool | None = None
) -> Any | None:
    """Return the ``sessions`` record for *session_id* owned by *user_id*.

    Scoping every session lookup by ``user_id`` is the single point that keeps
    one user from reading or mutating another's sessions on the shared
    PocketBase backend. Returns ``None`` when no such row exists for this user.

    ``recycled`` narrows the match by ``deleted_at`` — ``False`` requires an
    active session, ``True`` requires one already in the recycle bin, and
    ``None`` (the default) ignores the recycle-bin state entirely, preserving
    lookup behaviour for callers that predate it. One column carries this:
    a row is in the bin exactly when ``deleted_at`` is set.
    """
    records = pb.collection("sessions").get_full_list(
        query_params={
            "filter": _workspace_filter(f'session_id="{session_id}" && user_id="{user_id}"')
        }
    )
    if not records:
        return None
    record = records[0]
    if not _in_workspace(record):
        return None
    if recycled is not None and bool(_to_float(getattr(record, "deleted_at", None))) != recycled:
        return None
    return record


def _has_resource_ownership(record: Any) -> bool:
    """Recognize any nonempty marker, including an unsupported version."""
    return bool(getattr(record, "resource_ownership_version", 0))


def _reject_protected_session(record: Any) -> None:
    if _has_resource_ownership(record):
        raise PocketBaseOwnershipError("operation_not_supported")


def _owned_write(action: str, payload: dict[str, Any], **context: Any) -> Any:
    return ownership_write(
        _pb(),
        action,
        user_id=_current_user_id(),
        workspace_id=current_workspace_id(),
        payload=payload,
        **context,
    )


def _workspace_filter(expression: str) -> str:
    workspace_id = current_workspace_id()
    field = "preferences_json.workspace_id"
    partition = (
        f"{field}={json.dumps(workspace_id)}" if workspace_id else f'({field}=null || {field}="")'
    )
    return f"({expression}) && {partition}"


def _in_workspace(record) -> bool:
    prefs = _json_loads(getattr(record, "preferences_json", None), {})
    return str(prefs.get("workspace_id") or "") == current_workspace_id()


class PocketBaseSessionStore:
    """PocketBase-backed implementation of SessionStoreProtocol."""

    resource_history_coverage = "verified_only"

    def ensure_resource_ownership_ready(self) -> None:
        ensure_ready(_pb())

    @_captured_store_context
    async def resource_candidates(self, session_id: str | None = None) -> list[dict[str, Any]]:
        from .pocketbase_resource_candidates import read_resource_candidates

        def _read():
            self.ensure_resource_ownership_ready()
            return read_resource_candidates(
                _pb(),
                user_id=_current_user_id(),
                workspace_id=current_workspace_id(),
                session_id=session_id,
            )

        return await asyncio.to_thread(_read)

    def __init__(self) -> None:
        self._closed = False
        self.store_scope: StoreScope | None = None
        # Preference writes are read-merge-write over one JSON field. PB has no
        # compare-and-set, so serialize them inside this process (per
        # user+session). The lock is a threading lock held inside the worker
        # thread: unlike asyncio.Lock it also serializes two event loops that
        # share this store, which is how concurrent backfill/turn/detach used
        # to lose one another's JSON document. Multi-instance deployments
        # still need a single writer for the legacy backfill.
        self._prefs_locks: dict[tuple[str, str], threading.Lock] = {}
        self._prefs_locks_guard = threading.Lock()
        from deeptutor.services.workspace.context import get_workspace_scope

        self._workspace_scope = get_workspace_scope()

    def _prefs_lock(self, session_id: str, uid: str) -> threading.Lock:
        key = (uid, session_id)
        with self._prefs_locks_guard:
            lock = self._prefs_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._prefs_locks[key] = lock
        return lock

    @_captured_store_context
    async def close(self) -> None:
        """Prevent lifecycle owners from retaining an already-closed store."""
        self._closed = True

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------

    @_captured_store_context
    async def migrate_workspace_preferences(self) -> int:
        """Persist canonical workspace metadata for the current PocketBase user.

        The explicit logical timestamps keep this metadata-only migration from
        changing conversation order even though PocketBase updates its own
        system ``updated`` field whenever a record is written.
        """

        uid = _current_user_id()

        def _migrate() -> int:
            collection = _pb().collection("sessions")
            records = collection.get_full_list(query_params={"filter": f'user_id="{uid}"'})
            records.sort(
                key=lambda record: (
                    _to_float(getattr(record, "session_updated_at", None))
                    or _to_float(getattr(record, "updated", None))
                )
            )
            migrated = 0
            for record in records:
                current = _json_loads(getattr(record, "preferences_json", None), {})
                upgraded = upgrade_workspace_preferences(current)
                created_at = (
                    _to_float(getattr(record, "session_created_at", None))
                    or _to_float(getattr(record, "created", None))
                    or time.time()
                )
                updated_at = (
                    _to_float(getattr(record, "session_updated_at", None))
                    or _to_float(getattr(record, "updated", None))
                    or created_at
                )
                payload: dict[str, Any] = {}
                if _to_float(getattr(record, "deleted_at", None)):
                    upgraded = {**upgraded, "archived": True}
                    payload["deleted_at"] = None
                    payload["preferences_json"] = upgraded
                if upgraded != current:
                    payload["preferences_json"] = upgraded
                    migrated += 1
                if not _to_float(getattr(record, "session_created_at", None)):
                    payload["session_created_at"] = created_at
                if not _to_float(getattr(record, "session_updated_at", None)):
                    payload["session_updated_at"] = updated_at
                if payload:
                    collection.update(record.id, payload)
            return migrated

        return await asyncio.to_thread(_migrate)

    @_captured_store_context
    async def create_session(
        self,
        title: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        resolved_id = session_id or f"unified_{int(now * 1000)}_{uuid.uuid4().hex[:8]}"
        resolved_title = (title or "New conversation").strip() or "New conversation"
        owner_id = _current_user_id()

        if ownership_enabled():
            from types import SimpleNamespace

            trusted = await asyncio.to_thread(
                _owned_write,
                "create_session",
                {"title": resolved_title[:100], "now": now},
                session_id=_validate_id(resolved_id, "session_id"),
            )
            return self._session_record_to_dict(SimpleNamespace(**trusted), resolved_id, None, now)

        def _create():
            return (
                _pb()
                .collection("sessions")
                .create(
                    {
                        "session_id": resolved_id,
                        "user_id": owner_id,
                        "title": resolved_title[:100],
                        "compressed_summary": "",
                        "summary_up_to_msg_id": 0,
                        "preferences_json": {"workspace_id": current_workspace_id()},
                        "capability": "",
                        "status": "idle",
                        "session_created_at": now,
                        "session_updated_at": now,
                    }
                )
            )

        record = await asyncio.to_thread(_create)
        return self._session_record_to_dict(record, resolved_id, resolved_title, now)

    @_captured_store_context
    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()

        def _get():
            try:
                return _find_session_record(_pb(), sid, uid, recycled=False)
            except Exception:
                return None

        record = await asyncio.to_thread(_get)
        if record is None:
            return None
        return self._session_record_to_dict(record)

    @_captured_store_context
    async def ensure_session(
        self,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        if session_id:
            session = await self.get_session(session_id)
            if session is not None:
                return session
        return await self.create_session()

    def _session_record_to_dict(
        self,
        record: Any,
        session_id: str | None = None,
        title: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        sid = session_id or getattr(record, "session_id", getattr(record, "id", ""))
        t = title or getattr(record, "title", "New conversation") or "New conversation"
        created = (
            _to_float(getattr(record, "session_created_at", None))
            or _to_float(getattr(record, "created", None))
            or now
            or time.time()
        )
        updated = (
            _to_float(getattr(record, "session_updated_at", None))
            or _to_float(getattr(record, "updated", None))
            or now
            or time.time()
        )
        preferences_raw = getattr(record, "preferences_json", None)
        preferences = _json_loads(preferences_raw, {})
        preferences = dict(preferences) if isinstance(preferences, dict) else {}
        summary_cursor = preferences.pop(_SUMMARY_CURSOR_PREFERENCE_KEY, None)
        deleted_at_raw = getattr(record, "deleted_at", None)
        return {
            "id": sid,
            "session_id": sid,
            "title": t,
            "created_at": created,
            "updated_at": updated,
            "compressed_summary": getattr(record, "compressed_summary", "") or "",
            "summary_up_to_msg_id": summary_cursor
            or int(getattr(record, "summary_up_to_msg_id", 0) or 0),
            # PocketBase has no local schema-upgrade hook. Normalize at the
            # repository boundary so old remote rows immediately satisfy the
            # same API contract; their next preference write persists it.
            "preferences": upgrade_workspace_preferences(preferences),
            "capability": getattr(record, "capability", "") or "",
            "status": getattr(record, "status", "idle") or "idle",
            "active_turn_id": "",
            "is_deleted": bool(_to_float(getattr(record, "deleted_at", None))),
            "deleted_at": _to_float(deleted_at_raw) if deleted_at_raw not in (None, "") else None,
        }

    @_captured_store_context
    async def update_session_title(self, session_id: str, title: str) -> bool:
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()

        def _update():
            record = _find_session_record(_pb(), sid, uid)
            if record is None:
                return False
            _pb().collection("sessions").update(
                record.id,
                {
                    "title": (title.strip() or "New conversation")[:100],
                    "session_updated_at": time.time(),
                },
            )
            return True

        try:
            return await asyncio.to_thread(_update)
        except Exception as exc:
            logger.warning(f"update_session_title failed: {exc}")
            return False

    @_captured_store_context
    async def import_legacy_session(
        self,
        session_id: str,
        title: str,
        created_at: float,
        updated_at: float,
        preferences: dict[str, Any],
        messages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Atomically-as-possible import one v1 chat into PocketBase.

        PocketBase has no cross-collection transaction in the Python client,
        so a failed import explicitly removes every row it created before the
        error is re-raised. Existing sessions are never updated.
        """

        sid = _validate_id(session_id, "session_id")
        owner_id = _current_user_id()

        def _import() -> dict[str, Any]:
            if _find_session_record(_pb(), sid, owner_id) is not None:
                return {"session_id": sid, "imported": False, "message_count": 0}
            session_record = None
            created_message_ids: list[str] = []
            try:
                session_record = (
                    _pb()
                    .collection("sessions")
                    .create(
                        {
                            "session_id": sid,
                            "user_id": owner_id,
                            "title": (title or "New conversation")[:100],
                            "compressed_summary": "",
                            "summary_up_to_msg_id": 0,
                            "preferences_json": {
                                **(preferences or {}),
                                "workspace_id": current_workspace_id(),
                            },
                            "capability": "chat",
                            "status": "idle",
                            "session_created_at": float(created_at),
                            "session_updated_at": float(updated_at),
                        }
                    )
                )
                for message in messages:
                    record = (
                        _pb()
                        .collection("messages")
                        .create(
                            {
                                "session_id": sid,
                                "role": str(message.get("role") or "user"),
                                "content": str(message.get("content") or ""),
                                "capability": "chat",
                                "events_json": [],
                                "attachments_json": [],
                                "metadata_json": message.get("metadata") or {},
                                "msg_created_at": float(message.get("created_at") or created_at),
                            }
                        )
                    )
                    created_message_ids.append(str(record.id))
            except Exception:
                for message_id in reversed(created_message_ids):
                    with contextlib.suppress(Exception):
                        _pb().collection("messages").delete(message_id)
                if session_record is not None:
                    with contextlib.suppress(Exception):
                        _pb().collection("sessions").delete(str(session_record.id))
                raise
            return {
                "session_id": sid,
                "imported": True,
                "message_count": len(created_message_ids),
            }

        return await asyncio.to_thread(_import)

    def _purge_session_children_sync(self, pb: Any, sid: str) -> None:
        """Delete a session's messages, turns and turn events.

        Turn events do not always carry ``session_id`` (older writers only
        stamped ``turn_id``), so deleting by session alone leaves orphan rows.
        Resolve the session's turn ids and purge those streams as well.
        """
        turns = pb.collection("turns").get_full_list(query_params={"filter": f'session_id="{sid}"'})
        turn_ids = [
            str(getattr(record, "turn_id", getattr(record, "id", "")) or "") for record in turns
        ]
        events = pb.collection("turn_events")
        for event in events.get_full_list(query_params={"filter": f'session_id="{sid}"'}):
            events.delete(str(getattr(event, "id", "")))
        for turn_id in turn_ids:
            if not turn_id:
                continue
            for event in events.get_full_list(
                query_params={"filter": f'turn_id="{_validate_id(turn_id, "turn_id")}"'}
            ):
                events.delete(str(getattr(event, "id", "")))
        for turn in turns:
            pb.collection("turns").delete(str(getattr(turn, "id", "")))
        messages = pb.collection("messages")
        for message in messages.get_full_list(query_params={"filter": f'session_id="{sid}"'}):
            messages.delete(str(getattr(message, "id", "")))

    @_captured_store_context
    async def ensure_turn_coordination(self, session_id: str | None, coordinator: Any) -> None:
        """Protected cancellations need the memory coordinator's recoverable event tail."""
        from deeptutor.core.coordination import RecoverableMemoryCoordinator

        if isinstance(coordinator, RecoverableMemoryCoordinator) and await coordinator.health():
            return
        if not session_id:
            protected = ownership_enabled()
        else:
            record = await asyncio.to_thread(
                _find_session_record,
                _pb(),
                _validate_id(session_id, "session_id"),
                _current_user_id(),
                recycled=False,
            )
            protected = _has_resource_ownership(record)
        if protected:
            raise PocketBaseOwnershipError("memory_coordinator_required")

    @_captured_store_context
    async def reject_protected_replacement(self, session_id: str) -> None:
        sid = _validate_id(session_id, "session_id")
        record = await asyncio.to_thread(_find_session_record, _pb(), sid, _current_user_id())
        _reject_protected_session(record)

    @_captured_store_context
    async def can_delete_session(self, session_id: str) -> bool:
        """Preflight before the API cancels any live turns in a deletion cascade."""
        try:
            sid = _validate_id(session_id, "session_id")
            record = await asyncio.to_thread(_find_session_record, _pb(), sid, _current_user_id())
            if record is None:
                return False
            _reject_protected_session(record)
            return True
        except Exception as exc:
            logger.warning("Session deletion preflight refused (%s)", type(exc).__name__)
            return False

    @_captured_store_context
    async def delete_session(self, session_id: str, *, raise_on_error: bool = False) -> bool:
        """Permanently remove a conversation and its stored messages."""
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()

        def _do():
            record = _find_session_record(_pb(), sid, uid)
            if record is None:
                return False
            _reject_protected_session(record)
            self._purge_session_children_sync(_pb(), sid)
            _pb().collection("sessions").delete(record.id)
            return True

        try:
            return await asyncio.to_thread(_do)
        except Exception as exc:
            if raise_on_error:
                raise
            logger.warning(f"delete_session failed: {exc}")
            return False

    @_captured_store_context
    async def soft_delete_session(self, session_id: str) -> bool:
        """Move a session to the recycle bin (soft delete)."""
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()

        def _do():
            record = _find_session_record(_pb(), sid, uid, recycled=False)
            if record is None:
                return False
            _reject_protected_session(record)
            _pb().collection("sessions").update(record.id, {"deleted_at": time.time()})
            return True

        try:
            return await asyncio.to_thread(_do)
        except Exception as exc:
            logger.warning(f"soft_delete_session failed: {exc}")
            return False

    @_captured_store_context
    async def restore_session(self, session_id: str) -> bool:
        """Restore a soft-deleted session from the recycle bin."""
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()

        def _do():
            record = _find_session_record(_pb(), sid, uid, recycled=True)
            if record is None:
                return False
            _reject_protected_session(record)
            _pb().collection("sessions").update(record.id, {"deleted_at": None})
            return True

        try:
            return await asyncio.to_thread(_do)
        except Exception as exc:
            logger.warning(f"restore_session failed: {exc}")
            return False

    @_captured_store_context
    async def hard_delete_session(self, session_id: str) -> bool:
        """Permanently delete a session from the recycle bin.

        Requires a prior soft-delete (defence-in-depth), matching the SQLite
        backend's guard against accidentally skipping the recycle bin.
        """
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()

        def _do():
            record = _find_session_record(_pb(), sid, uid, recycled=True)
            if record is None:
                return False
            # PocketBase has no cascading relations: purge the session-owned
            # rows before the session itself, matching delete_session().
            _reject_protected_session(record)
            self._purge_session_children_sync(_pb(), sid)
            _pb().collection("sessions").delete(record.id)
            return True

        try:
            return await asyncio.to_thread(_do)
        except Exception as exc:
            logger.warning(f"hard_delete_session failed: {exc}")
            return False

    @_captured_store_context
    async def list_deleted_sessions(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        """List soft-deleted sessions ordered by deletion time.

        PocketBase filter strings can't be trusted across server versions for
        boolean comparisons, so the soft-delete filter and the ``deleted_at``
        ordering are both applied client-side after fetching the user's rows.
        """
        uid = _current_user_id()

        def _do():
            records = (
                _pb()
                .collection("sessions")
                .get_full_list(query_params={"filter": _workspace_filter(f'user_id="{uid}"')})
            )
            deleted = [
                r for r in records if _in_workspace(r) and _to_float(getattr(r, "deleted_at", None))
            ]
            deleted.sort(key=lambda r: _to_float(getattr(r, "deleted_at", None)), reverse=True)
            page = deleted[offset : offset + limit]
            return [self._session_record_to_dict(r) for r in page]

        try:
            return await asyncio.to_thread(_do)
        except Exception as exc:
            logger.warning(f"list_deleted_sessions failed: {exc}")
            return []

    @_captured_store_context
    async def list_sessions(
        self,
        limit: int = 50,
        offset: int = 0,
        *,
        workspace_id: str | None = None,
    ) -> list[dict[str, Any]]:
        limit = max(1, int(limit))
        offset = max(0, int(offset))
        page = (offset // limit) + 1
        skip = offset % limit
        uid = _current_user_id()

        def _list():
            query_params: dict[str, Any] = {
                "sort": "-session_updated_at,session_id",
                "filter": _workspace_filter(f'user_id="{uid}" && deleted_at = null'),
            }
            if workspace_id is not None:
                field = "preferences_json.workspace_id"
                scope = (
                    f"{field}={json.dumps(workspace_id)}"
                    if workspace_id
                    else f'({field}=null || {field}="")'
                )
                query_params["filter"] += (
                    f" && {scope}"
                    " && (preferences_json.archived=null || preferences_json.archived=false)"
                    ' && (preferences_json.parent_session_id=null || preferences_json.parent_session_id="")'
                )
            collection = _pb().collection("sessions")
            result = collection.get_list(page, limit, query_params=query_params)
            records = list(result.items)
            if skip and len(records) == limit:
                records.extend(
                    collection.get_list(page + 1, limit, query_params=query_params).items
                )
            return records[skip : skip + limit]

        try:
            result = await asyncio.to_thread(_list)
            # Reading conversations are listed like any other: the sidebar
            # groups them under their collection and a click returns to the
            # reader. See the note on ``_WHERE_NATIVE`` in the SQLite store.
            #
            # The filter above excludes soft-deleted rows on real PocketBase
            # servers; this is a defensive re-check for servers/mocks where
            # boolean filter comparisons behave unexpectedly.
            return [
                self._session_record_to_dict(r)
                for r in result
                if not _to_float(getattr(r, "deleted_at", None)) and _in_workspace(r)
            ]
        except Exception as exc:
            logger.warning(f"list_sessions failed: {exc}")
            return []

    @_captured_store_context
    async def search_sessions(
        self,
        query: str,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Search the current user's native sessions without loading transcripts."""
        normalized = normalize_search_query(query)
        if not normalized:
            return {"sessions": [], "total": 0}
        uid = _current_user_id()
        bounded_limit = max(1, min(int(limit), 100))
        bounded_offset = max(0, int(offset))

        def _search() -> dict[str, Any]:
            pb = _pb()
            records = pb.collection("sessions").get_full_list(
                query_params={
                    "filter": _workspace_filter(f"user_id={json.dumps(uid)} && deleted_at = null")
                }
            )
            records = [
                record
                for record in records
                if _in_workspace(record)
                and not _to_float(getattr(record, "deleted_at", None))
                and not str(getattr(record, "session_id", "") or "").startswith("imported_")
            ]
            records.sort(
                key=lambda record: (
                    -(
                        _to_float(getattr(record, "session_updated_at", None))
                        or _to_float(getattr(record, "updated", None))
                    ),
                    str(getattr(record, "session_id", "")),
                ),
            )

            matched: list[tuple[Any, Any | None]] = []
            query_literal = json.dumps(normalized, ensure_ascii=False)
            for record in records:
                sid = _validate_id(str(getattr(record, "session_id", "")), "session_id")
                message_page = pb.collection("messages").get_list(
                    1,
                    1,
                    query_params={
                        "filter": (
                            f"session_id={json.dumps(sid)} && "
                            '(role="user" || role="assistant") && '
                            f"content~{query_literal}"
                        ),
                        "sort": _LATEST_MESSAGE_ORDER,
                    },
                )
                matching_messages = self._page_items(message_page)
                title = str(getattr(record, "title", "") or "")
                if normalized.casefold() in title.casefold() or matching_messages:
                    matched.append((record, matching_messages[0] if matching_messages else None))

            page = matched[bounded_offset : bounded_offset + bounded_limit]
            sessions: list[dict[str, Any]] = []
            for record, match in page:
                session = self._session_record_to_dict(record)
                sid = session["session_id"]
                summary_page = pb.collection("messages").get_list(
                    1,
                    1,
                    query_params={
                        "filter": f'session_id={json.dumps(sid)} && role!="system"',
                        "sort": _LATEST_MESSAGE_ORDER,
                    },
                )
                summary_items = self._page_items(summary_page)
                session["message_count"] = self._page_total(summary_page)
                session["last_message"] = str(
                    getattr(summary_items[0], "content", "") if summary_items else ""
                )
                session["match_message_id"] = getattr(match, "id", None)
                session["match_role"] = getattr(match, "role", None)
                session["match_created_at"] = (
                    _to_float(getattr(match, "msg_created_at", None)) if match is not None else None
                )
                match_content = (
                    str(getattr(match, "content", "") or "")
                    if match is not None
                    else session["title"]
                )
                session["match_excerpt"] = bounded_search_excerpt(match_content, normalized)
                sessions.append(session)
            return {"sessions": sessions, "total": len(matched)}

        try:
            return await asyncio.to_thread(_search)
        except Exception as exc:
            logger.warning(f"search_sessions failed: {exc}")
            return {"sessions": [], "total": 0}

    @_captured_store_context
    async def get_session_summaries(
        self,
        session_ids: list[str],
    ) -> list[dict[str, Any]]:
        """Return bounded metadata without loading complete chat transcripts."""

        async def summarize(session_id: str) -> dict[str, Any] | None:
            session = await self.get_session(session_id)
            if session is None:
                return None
            message_summary, active_turn = await asyncio.gather(
                self._get_message_summary(session_id),
                self.get_active_turn(session_id),
            )
            session.update(message_summary)
            if active_turn is not None:
                session["status"] = active_turn.get("status") or "running"
                session["active_turn_id"] = active_turn.get("id") or ""
            return session

        summaries = await asyncio.gather(
            *(summarize(session_id) for session_id in dict.fromkeys(session_ids))
        )
        return [summary for summary in summaries if summary is not None]

    @_captured_store_context
    async def _get_message_summary(self, session_id: str) -> dict[str, Any]:
        """Fetch one preview row plus PocketBase's aggregate count."""

        sid = _validate_id(session_id, "session_id")

        def _get() -> dict[str, Any]:
            result = (
                _pb()
                .collection("messages")
                .get_list(
                    1,
                    1,
                    query_params={
                        "filter": f'session_id="{sid}" && role!="system"',
                        "sort": _LATEST_MESSAGE_ORDER,
                    },
                )
            )
            total = getattr(result, "total_items", getattr(result, "totalItems", None))
            items = list(getattr(result, "items", ()) or ())
            preview = self._message_record_to_dict(items[0]) if items else None
            return {
                "message_count": max(0, int(total if total is not None else len(items))),
                "last_message": str((preview or {}).get("content") or ""),
            }

        try:
            return await asyncio.to_thread(_get)
        except Exception as exc:
            logger.warning(f"get message summary failed: {exc}")
            return {"message_count": 0, "last_message": ""}

    @_captured_store_context
    async def update_summary(
        self,
        session_id: str,
        summary: str,
        up_to_msg_id: int | str,
        *,
        expected: dict[str, Any] | None = None,
    ) -> bool:
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()

        def _update():
            # Re-read and write under the same preference lock used by drafts
            # and branch selection; otherwise a concurrent preference update
            # is silently overwritten by our stale snapshot.
            with self._prefs_lock(sid, uid):
                record = _find_session_record(_pb(), sid, uid, recycled=False)
                if record is None:
                    return False
                if expected is not None:
                    current = self._session_record_to_dict(record)
                    if any(
                        current[k] != expected.get(k)
                        for k in ("updated_at", "compressed_summary", "summary_up_to_msg_id")
                    ):
                        return False
                preferences = _json_loads(getattr(record, "preferences_json", None), {})
                preferences = dict(preferences) if isinstance(preferences, dict) else {}
                # The existing server field is numeric. Keep native record IDs
                # in its JSON preferences field, hidden at the repository boundary.
                if isinstance(up_to_msg_id, str):
                    preferences[_SUMMARY_CURSOR_PREFERENCE_KEY] = up_to_msg_id
                else:
                    preferences.pop(_SUMMARY_CURSOR_PREFERENCE_KEY, None)
                _pb().collection("sessions").update(
                    record.id,
                    {
                        "compressed_summary": summary,
                        "summary_up_to_msg_id": 0
                        if isinstance(up_to_msg_id, str)
                        else max(0, up_to_msg_id),
                        "preferences_json": preferences,
                    },
                )
                return True

        try:
            return await asyncio.to_thread(_update)
        except Exception as exc:
            logger.warning(f"update_summary failed: {exc}")
            return False

    @_captured_store_context
    async def update_session_preferences(
        self, session_id: str, preferences: dict[str, Any], *, touch: bool = True
    ) -> bool:
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()
        lock = self._prefs_lock(sid, uid)

        def _write() -> bool:
            # The lock spans the read and the write, and lives in this worker
            # thread, so it serializes callers from different event loops too.
            with lock:
                return self._merge_session_preferences_sync(sid, preferences, uid=uid, touch=touch)

        try:
            return await asyncio.to_thread(_write)
        except Exception as exc:
            logger.warning(f"update_session_preferences failed: {exc}")
            return False

    def _merge_session_preferences_sync(
        self,
        sid: str,
        preferences: dict[str, Any],
        *,
        uid: str,
        touch: bool,
        unset: Sequence[str] = (),
    ) -> bool:
        record = _find_session_record(_pb(), sid, uid, recycled=False)
        if record is None:
            return False
        current = _json_loads(getattr(record, "preferences_json", None), {})
        if not isinstance(current, dict):
            current = {}
        if any(current.get(key) for key in unset):
            return False
        merged = upgrade_workspace_preferences({**current, **(preferences or {})})
        if _SUMMARY_CURSOR_PREFERENCE_KEY in current:
            merged[_SUMMARY_CURSOR_PREFERENCE_KEY] = current[_SUMMARY_CURSOR_PREFERENCE_KEY]
        _pb().collection("sessions").update(
            record.id,
            {"preferences_json": merged, "session_updated_at": time.time()}
            if touch
            else {"preferences_json": merged},
        )
        return True

    @_captured_store_context
    async def update_session_preferences_if_unset(
        self,
        session_id: str,
        preferences: dict[str, Any],
        *,
        unset: Sequence[str],
        touch: bool = True,
    ) -> bool:
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()
        lock = self._prefs_lock(sid, uid)

        def _write() -> bool:
            with lock:
                return self._merge_session_preferences_sync(
                    sid, preferences, uid=uid, touch=touch, unset=unset
                )

        try:
            return await asyncio.to_thread(_write)
        except Exception as exc:
            logger.warning(f"update_session_preferences_if_unset failed: {exc}")
            return False

    @_captured_store_context
    async def get_session_with_messages(self, session_id: str) -> dict[str, Any] | None:
        session = await self.get_session(session_id)
        if session is None:
            return None
        session["messages"] = await self.get_messages(session_id)
        redact_private_message_metadata(session["messages"])
        session["active_turns"] = await self.list_active_turns(session_id)
        return session

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    # Messages/turns/turn_events are keyed by ``session_id`` and are reached
    # from the API only through a session lookup that is already user-scoped
    # (``get_session_with_messages`` returns ``None`` for another user's
    # session before any message is fetched, and ``create_turn`` rejects a
    # session the caller doesn't own). Internal callers always operate on the
    # current user's own session, so these rows don't carry a separate
    # ``user_id`` filter — the session boundary above is the access gate.

    @_captured_store_context
    async def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        capability: str = "",
        events: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
        parent_message_id: int | str | None | _Omitted = _PARENT_OMITTED,
        replace_assistant_message_id: int | str | None = None,
    ) -> int | str:
        sid = _validate_id(session_id, "session_id")
        stored_metadata = dict(metadata or {})
        if parent_message_id is not _PARENT_OMITTED:
            stored_metadata[_PARENT_MESSAGE_METADATA_KEY] = (
                str(parent_message_id) if parent_message_id is not None else None
            )

        def _add():
            session_record = _find_session_record(_pb(), sid, _current_user_id())
            if session_record is None:
                raise ValueError("Session not found in this workspace")
            # Keep sequential writes ordered even when both clocks have coarse
            # resolution. PocketBase record ids are random, not chronological.
            last_update = _to_float(getattr(session_record, "session_updated_at", None))
            now = max(time.time(), math.nextafter(last_update, math.inf))
            payload = {
                "session_id": sid,
                "role": role,
                "content": content or "",
                "capability": capability or "",
                "events_json": events or [],
                "attachments_json": attachments or [],
                "metadata_json": stored_metadata,
                "msg_created_at": now,
            }
            if _has_resource_ownership(session_record):
                writer = current_turn_writer()
                if writer is None or replace_assistant_message_id is not None:
                    raise PocketBaseOwnershipError("message_write_unavailable")
                tid, owner, fence = writer
                return _owned_write(
                    "add_message",
                    payload,
                    session_id=sid,
                    turn_id=tid,
                    owner_id=owner,
                    fencing_token=fence,
                )
            messages = _pb().collection("messages")
            if replace_assistant_message_id is None:
                record = messages.create(payload)
            else:
                mid = _validate_id(str(replace_assistant_message_id), "message_id")
                previous = messages.get_one(mid)
                if (
                    role != "assistant"
                    or previous.role != "assistant"
                    or previous.session_id != sid
                ):
                    raise ValueError("Previous assistant message no longer exists")
                # A single record update keeps retries idempotent and thread anchors stable.
                record = messages.update(mid, payload)
            _pb().collection("sessions").update(session_record.id, {"session_updated_at": now})
            # Title generation is owned by the turn runtime (LLM-driven
            # after the first user+assistant pair). Until that runs the
            # session keeps the ``New conversation`` sentinel.
            return record

        try:
            record = await asyncio.to_thread(_add)
            # Return the real PocketBase record id — the same id
            # ``get_messages`` serves — so callers (e.g. the DONE-event
            # reconcile metadata) hand the frontend ids that match what a
            # later session fetch would return.
            return record if isinstance(record, str) else str(getattr(record, "id", "") or "")
        except PocketBaseOwnershipError:
            raise
        except Exception as exc:
            logger.warning(f"add_message failed: {exc}")
            return 0

    def _detach_message_threads_sync(
        self, session_id: str, message_ids: str | Sequence[str], uid: str
    ) -> list[str]:
        from .thread_attribution import BACKFILL_ATTEMPTED_KEY, TUTOR_SOURCE_KEY

        ids = (
            {str(message_ids)}
            if isinstance(message_ids, str)
            else {str(message_id) for message_id in message_ids}
        )
        if not ids:
            return []
        detached: list[str] = []
        sessions = _pb().collection("sessions")
        rows = sessions.get_full_list(
            query_params={"filter": _workspace_filter(f'user_id="{uid}"')}
        )
        for row in rows:
            sid = str(getattr(row, "session_id", ""))
            if not sid or sid == session_id:
                continue
            with self._prefs_lock(sid, uid):
                # Re-read under the same lock used by preference writes; a
                # thread moved while the list was loading must keep its anchor.
                # Recycled threads can be restored later and need the same
                # detach as active threads when their source is removed.
                current = _find_session_record(_pb(), sid, uid)
                if current is None:
                    continue
                prefs = _json_loads(getattr(current, "preferences_json", None), {})
                if not isinstance(prefs, dict):
                    continue
                if prefs.get("parent_session_id") != session_id:
                    continue
                if str(prefs.get(TUTOR_SOURCE_KEY) or "") not in ids:
                    continue
                sessions.update(
                    current.id,
                    {
                        "preferences_json": {
                            **prefs,
                            TUTOR_SOURCE_KEY: "",
                            BACKFILL_ATTEMPTED_KEY: True,
                        }
                    },
                )
                detached.append(sid)
        return detached

    @_captured_store_context
    async def delete_message(self, message_id: int | str) -> bool:
        def _delete():
            row = _pb().collection("messages").get_one(_validate_id(str(message_id)))
            session = _find_session_record(_pb(), str(row.session_id), _current_user_id())
            if session is None:
                return False
            _reject_protected_session(session)
            # Detach before deletion: failed preference writes must not leave
            # a deleted message as the only way to reach its tutor threads.
            self._detach_message_threads_sync(
                str(row.session_id), str(message_id), _current_user_id()
            )
            _pb().collection("messages").delete(str(message_id))
            return True

        try:
            return await asyncio.to_thread(_delete)
        except Exception as exc:
            logger.warning(f"delete_message failed: {exc}")
            return False

    @staticmethod
    def _message_parent_id(record: Any) -> str | None:
        metadata = _json_loads(getattr(record, "metadata_json", None), {})
        if not isinstance(metadata, dict):
            return None
        value = metadata.get(_PARENT_MESSAGE_METADATA_KEY)
        text = str(value).strip() if value not in (None, "") else ""
        return text or None

    @staticmethod
    def _message_sort_key(record: Any) -> tuple[float, str, str]:
        return (
            _to_float(getattr(record, "msg_created_at", None)),
            str(getattr(record, "created", "") or ""),
            str(getattr(record, "id", "") or ""),
        )

    def _session_message_records(self, pb: Any, sid: str) -> list[Any]:
        rows = pb.collection("messages").get_full_list(
            query_params={"filter": f'session_id="{sid}"'}
        )
        return sorted(rows, key=self._message_sort_key)

    @_captured_store_context
    async def delete_turn_by_message(
        self, session_id: str, message_id: int | str
    ) -> dict[str, Any]:
        """Delete a turn, mirroring SQLite's parent-pointer splice.

        Leave the requested message until last so a partial write can be
        retried. Never infer ownership from timestamps: an earlier turn may
        be the only one left after a previous attempt removed the real one.
        """
        uid = _current_user_id()
        missing = {
            "deleted": False,
            "attachment_ids": [],
            "turn_id": None,
            "was_active": False,
        }
        if not _VALID_ID.fullmatch(session_id) or not _VALID_ID.fullmatch(str(message_id)):
            return missing
        sid, target_id = session_id, str(message_id)

        def _delete() -> dict[str, Any]:
            pb = _pb()
            session = _find_session_record(pb, sid, uid, recycled=False)
            if session is None:
                return missing
            _reject_protected_session(session)
            messages = self._session_message_records(pb, sid)
            by_id = {str(row.id): row for row in messages}
            target = by_id.get(target_id)
            if target is None:
                return missing
            role = str(getattr(target, "role", "") or "")
            parent_ids = {row_id: self._message_parent_id(row) for row_id, row in by_id.items()}

            paired = None
            if role == "user":
                paired = next(
                    (
                        row
                        for row in messages
                        if str(getattr(row, "role", "")) == "assistant"
                        and parent_ids[str(getattr(row, "id", ""))] == target_id
                    ),
                    None,
                )
            elif role == "assistant":
                parent_id = parent_ids.get(target_id)
                candidate = by_id.get(parent_id or "")
                if candidate is not None and str(getattr(candidate, "role", "")) == "user":
                    paired = candidate

            user_row = target if role == "user" else paired

            turns = pb.collection("turns").get_full_list(
                query_params={"filter": f'session_id="{sid}"'}
            )
            # The answer link identifies a regenerated turn, even if its
            # siblings share a question stamped with the original turn id.
            answer = target if role == "assistant" else paired
            answer_id = str(answer.id) if answer else ""
            turn = next(
                (
                    row
                    for row in turns
                    if answer_id and getattr(row, "assistant_message_id", None) == answer_id
                ),
                None,
            )
            if turn is None and user_row is not None:
                metadata = _json_loads(getattr(user_row, "metadata_json", None), {})
                stamped = metadata.get("turn_id") if isinstance(metadata, dict) else None
                if stamped:
                    turn = next(
                        (
                            row
                            for row in turns
                            if getattr(row, "turn_id", None) == stamped
                            and not getattr(row, "assistant_message_id", None)
                        ),
                        None,
                    )

            # A legacy question with no ownership metadata can still belong
            # to a live turn. A missing link is never permission to delete it.
            active = next(
                (row for row in turns if getattr(row, "status", "") in ACTIVE_TURN_STATUSES),
                None,
            )
            if active is not None and (turn is None or active is turn):
                return {**missing, "turn_id": active.turn_id, "was_active": True}
            turn_id = _validate_id(str(turn.turn_id), "turn_id") if turn else None

            if role == "assistant" and paired is not None:
                paired_id = str(getattr(paired, "id", ""))
                sibling = next(
                    (
                        row
                        for row in messages
                        if str(getattr(row, "role", "")) == "assistant"
                        and parent_ids[str(getattr(row, "id", ""))] == paired_id
                        and str(getattr(row, "id", "")) != target_id
                    ),
                    None,
                )
                if sibling is not None:
                    paired = None

            attachment_ids: list[str] = []
            for row in (target, paired):
                if row is None:
                    continue
                for attachment in _json_loads(getattr(row, "attachments_json", None), []):
                    if not isinstance(attachment, dict):
                        continue
                    aid = attachment.get("id") or attachment.get("attachment_id")
                    if aid and str(aid) not in attachment_ids:
                        attachment_ids.append(str(aid))

            removed_ids = [target_id]
            if paired is not None:
                paired_id = str(getattr(paired, "id", ""))
                if paired_id and paired_id != target_id:
                    removed_ids.append(paired_id)
            removed_set = set(removed_ids)

            detached = self._detach_message_threads_sync(sid, removed_ids, uid)

            if turn is not None:
                turn_events = pb.collection("turn_events").get_full_list(
                    query_params={"filter": f'turn_id="{turn_id}"'}
                )
                for event in turn_events:
                    pb.collection("turn_events").delete(str(getattr(event, "id", "")))
                pb.collection("turns").delete(str(getattr(turn, "id", "")))

            # Walk the removed edges by identity. An opaque id or equal
            # timestamps cannot tell us whether parent or child came first.
            from .model_history import invalidate_snapshots

            positions = {row_id: index for index, row_id in enumerate(by_id)}
            first_deleted = min(positions[key] for key in removed_set)
            for row_id, row in by_id.items():
                parent_id = parent_ids[row_id]
                if row_id in removed_set:
                    continue
                metadata = _json_loads(getattr(row, "metadata_json", None), {})
                metadata = dict(metadata) if isinstance(metadata, dict) else {}
                changed = positions[row_id] > first_deleted and invalidate_snapshots(metadata)
                if parent_id in removed_set:
                    seen = {row_id}
                    while parent_id in removed_set and parent_id not in seen:
                        seen.add(parent_id)
                        parent_id = parent_ids.get(parent_id)
                    if parent_id and parent_id not in seen:
                        metadata[_PARENT_MESSAGE_METADATA_KEY] = parent_id
                    else:
                        metadata[_PARENT_MESSAGE_METADATA_KEY] = None
                    changed = True
                if changed:
                    pb.collection("messages").update(row_id, {"metadata_json": metadata})

            # Re-read under the preference lock: a concurrent draft/summary
            # write must not be overwritten by our stale session snapshot.
            with self._prefs_lock(sid, uid):
                current = _find_session_record(pb, sid, uid, recycled=False)
                if current is None:
                    return missing
                preferences = _json_loads(getattr(current, "preferences_json", None), {})
                preferences = dict(preferences) if isinstance(preferences, dict) else {}
                cursor = preferences.get(_SUMMARY_CURSOR_PREFERENCE_KEY)
                cursor_text = str(cursor) if cursor not in (None, "") else ""
                cursor_index = positions.get(cursor_text)
                reset_summary = bool(int(getattr(current, "summary_up_to_msg_id", 0) or 0)) or (
                    not cursor_text and bool(getattr(current, "compressed_summary", ""))
                )
                if cursor_text:
                    if cursor_index is None or any(
                        positions.get(removed_id, -1) <= cursor_index for removed_id in removed_ids
                    ):
                        reset_summary = True
                update: dict[str, Any] = {"session_updated_at": time.time()}
                if reset_summary:
                    preferences.pop(_SUMMARY_CURSOR_PREFERENCE_KEY, None)
                    update["preferences_json"] = preferences
                    update["summary_up_to_msg_id"] = 0
                    update["compressed_summary"] = ""
                pb.collection("sessions").update(str(current.id), update)

            for removed_id in reversed(removed_ids):
                pb.collection("messages").delete(removed_id)

            return {
                "deleted": True,
                "attachment_ids": attachment_ids,
                "turn_id": turn_id,
                "was_active": False,
                "deleted_message_ids": removed_ids,
                "detached_thread_ids": detached,
            }

        try:
            return await asyncio.to_thread(_delete)
        except Exception as exc:
            logger.warning(f"delete_turn_by_message failed: {exc}")
            return missing

    @_captured_store_context
    async def get_message_role(self, session_id: str, message_id: int | str) -> str | None:
        sid = _validate_id(session_id, "session_id")
        mid = _validate_id(str(message_id), "message_id")

        def _read() -> str | None:
            try:
                record = _pb().collection("messages").get_one(mid)
            except Exception:
                return None
            if str(getattr(record, "session_id", "")) != sid:
                return None
            if _find_session_record(_pb(), sid, _current_user_id()) is None:
                return None
            role = str(getattr(record, "role", "") or "")
            return role if role in {"user", "assistant"} else None

        try:
            return await asyncio.to_thread(_read)
        except Exception as exc:
            logger.warning(f"get_message_role failed: {exc}")
            return None

    @_captured_store_context
    async def get_last_message(
        self, session_id: str, role: str | None = None
    ) -> dict[str, Any] | None:
        if await self.get_session(session_id) is None:
            return None
        sid = _validate_id(session_id, "session_id")
        filter_str = f'session_id="{sid}"'
        if role:
            filter_str += f' && role="{role}"'

        def _get():
            # get_full_list fetches every page, even with perPage=1.
            page = (
                _pb()
                .collection("messages")
                .get_list(
                    1,
                    1,
                    query_params={
                        "filter": filter_str,
                        "sort": _LATEST_MESSAGE_ORDER,
                    },
                )
            )
            records = self._page_items(page)
            return records[0] if records else None

        try:
            record = await asyncio.to_thread(_get)
            return self._message_record_to_dict(record) if record is not None else None
        except Exception as exc:
            logger.warning(f"get_last_message failed: {exc}")
            return None

    @staticmethod
    def _event_record_to_payload(row: Any, session_id: str, turn_id: str) -> dict[str, Any]:
        return {
            "type": getattr(row, "type", ""),
            "source": getattr(row, "source", "") or "",
            "stage": getattr(row, "stage", "") or "",
            "content": getattr(row, "content", "") or "",
            "metadata": _json_loads(getattr(row, "metadata_json", None), {}),
            "session_id": session_id,
            "turn_id": turn_id,
            "seq": int(getattr(row, "seq", 0) or 0),
            "timestamp": _to_float(getattr(row, "event_timestamp", None)),
        }

    @staticmethod
    def _page_items(page: Any) -> list[Any]:
        return list(getattr(page, "items", ()) or ())

    @staticmethod
    def _page_total(page: Any) -> int:
        value = getattr(page, "total_items", getattr(page, "totalItems", None))
        return max(
            0, int(value if value is not None else len(PocketBaseSessionStore._page_items(page)))
        )

    def _trace_preview(
        self, pb: Any, *, session_id: str, turn_id: str
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        turn_id = _validate_id(turn_id, "turn_id")
        page = pb.collection("turn_events").get_list(
            1,
            MAX_TRACE_PREVIEW_EVENTS,
            query_params={"filter": f'turn_id="{turn_id}"', "sort": "-seq"},
        )
        rows = list(reversed(self._page_items(page)))
        events = [self._event_record_to_payload(row, session_id, turn_id) for row in rows]
        preview, omitted = compact_trace_preview(events)
        total = self._page_total(page)
        last_seq = int(getattr(rows[-1], "seq", 0) or 0) if rows else 0
        # The preview is the *tail* of the stream, so its first row is not
        # where the turn began. One extra single-row read gets the real start,
        # without which a turn that thought for a while and then answered in
        # one burst reports a span of zero. See ``_trace_bounds`` in the
        # SQLite store for the same reasoning.
        started_at = ended_at = None
        if rows:
            ended_at = _to_float(getattr(rows[-1], "event_timestamp", None))
            head = self._page_items(
                pb.collection("turn_events").get_list(
                    1,
                    1,
                    query_params={"filter": f'turn_id="{turn_id}"', "sort": "seq"},
                )
            )
            if head:
                started_at = _to_float(getattr(head[0], "event_timestamp", None))
        bounds = (
            {"started_at": started_at, "ended_at": max(started_at, ended_at or started_at)}
            if started_at is not None and ended_at is not None
            else {}
        )
        return preview, {
            "turn_id": turn_id,
            "total": total,
            "last_seq": last_seq,
            "truncated": omitted or total != len(preview),
            **bounds,
        }

    @_captured_store_context
    async def usage_records(self, start_at: float, end_at: float) -> list[dict[str, Any]]:
        from .usage_statistics import summaries_from_events

        # PB uses an admin client: derive every message/turn scope from owned sessions.
        owner = _current_user_id()

        def read() -> list[dict[str, Any]]:
            pb = _pb()

            def pages(collection: str, query: dict[str, str]):
                page = 1
                while True:
                    response = pb.collection(collection).get_list(page, 200, query_params=query)
                    rows = self._page_items(response)
                    yield from rows
                    if page * 200 >= self._page_total(response) or not rows:
                        break
                    page += 1

            sessions = pb.collection("sessions").get_full_list(
                query_params={
                    "filter": _workspace_filter(f'user_id="{owner}"'),
                    "fields": "session_id,user_id,preferences_json",
                }
            )
            ids = [
                _validate_id(str(row.session_id), "session_id")
                for row in sessions
                if getattr(row, "user_id", None) == owner
                and _in_workspace(row)
                and not str(row.session_id).startswith("imported_")
            ]
            result: list[dict[str, Any]] = []
            for offset in range(0, len(ids), 30):
                owned = ids[offset : offset + 30]
                scope = " || ".join(f'session_id="{sid}"' for sid in owned)
                records: dict[str, dict[str, Any]] = {}
                message_metadata: dict[str, dict[str, Any]] = {}
                for row in pages(
                    "messages",
                    {
                        "filter": f'({scope}) && role="assistant" && msg_created_at >= {float(start_at)} && msg_created_at < {float(end_at)}',
                        "fields": "id,session_id,role,msg_created_at,events_json,metadata_json",
                        "sort": _MESSAGE_ORDER,
                    },
                ):
                    if getattr(row, "session_id", None) not in owned:
                        continue
                    message_metadata[str(row.id)] = _json_loads(
                        getattr(row, "metadata_json", None), {}
                    )
                    records[str(row.id)] = {
                        "session_id": row.session_id,
                        "created_at": _to_float(getattr(row, "msg_created_at", None)),
                        "summaries": summaries_from_events(
                            _json_loads(getattr(row, "events_json", None), []),
                            message_metadata[str(row.id)],
                        ),
                    }
                message_ids = list(records)
                for start in range(0, len(message_ids), 30):
                    message_scope = " || ".join(
                        f'assistant_message_id="{_validate_id(mid, "message_id")}"'
                        for mid in message_ids[start : start + 30]
                    )
                    turns: dict[str, str] = {}
                    for row in pages(
                        "turns",
                        {
                            "filter": f"({scope}) && ({message_scope})",
                            "fields": "turn_id,session_id,assistant_message_id",
                            "sort": "turn_id",
                        },
                    ):
                        mid = str(getattr(row, "assistant_message_id", ""))
                        if (
                            mid in records
                            and getattr(row, "session_id", None) == records[mid]["session_id"]
                        ):
                            turns[_validate_id(str(row.turn_id), "turn_id")] = mid
                            records[mid]["turn_id"] = str(row.turn_id)
                    if not turns:
                        continue
                    turn_scope = " || ".join(f'turn_id="{tid}"' for tid in turns)
                    events: dict[str, list[dict[str, Any]]] = {tid: [] for tid in turns}
                    for row in pages(
                        "turn_events",
                        {
                            "filter": f'({turn_scope}) && (type="result" || type="done" || metadata_json.model != null)',
                            "fields": "turn_id,type,metadata_json,seq",
                            "sort": "turn_id,seq",
                        },
                    ):
                        tid = getattr(row, "turn_id", None)
                        if tid in events:
                            events[tid].append(
                                {
                                    "type": getattr(row, "type", ""),
                                    "metadata": _json_loads(
                                        getattr(row, "metadata_json", None), {}
                                    ),
                                }
                            )
                    for tid, values in events.items():
                        canonical = summaries_from_events(values, message_metadata[turns[tid]])
                        if canonical:
                            records[turns[tid]]["summaries"] = canonical
                result.extend(records.values())
            return result

        return await asyncio.to_thread(read)

    @_captured_store_context
    async def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        if await self.get_session(session_id) is None:
            return []
        sid = _validate_id(session_id, "session_id")

        def _get() -> list[dict[str, Any]]:
            pb = _pb()
            records = pb.collection("messages").get_full_list(
                query_params={
                    "filter": f'session_id="{sid}"',
                    "sort": _MESSAGE_ORDER,
                }
            )
            turns = pb.collection("turns").get_full_list(
                query_params={"filter": f'session_id="{sid}"'}
            )
            turns_by_message = {
                str(getattr(turn, "assistant_message_id", "") or ""): turn
                for turn in turns
                if getattr(turn, "assistant_message_id", None)
            }
            result: list[dict[str, Any]] = []
            for record in records:
                message = self._message_record_to_dict(record)
                turn = turns_by_message.get(str(record.id))
                if record.role == "assistant" and turn is not None:
                    turn_id = str(getattr(turn, "turn_id", turn.id) or "")
                    message["events"], message["trace"] = self._trace_preview(
                        pb, session_id=sid, turn_id=turn_id
                    )
                elif record.role == "assistant":
                    legacy_events = message["events"]
                    message["events"], omitted = compact_trace_preview(legacy_events)
                    message["trace"] = {
                        "turn_id": None,
                        "total": len(legacy_events),
                        "last_seq": 0,
                        "truncated": omitted,
                    }
                result.append(message)
            return result

        try:
            return await asyncio.to_thread(_get)
        except Exception as exc:
            logger.warning(f"get_messages failed: {exc}")
            return []

    @_captured_store_context
    async def get_messages_for_sources(self, session_id: str) -> list[dict[str, Any]]:
        if await self.get_session(session_id) is None:
            return []
        sid = _validate_id(session_id, "session_id")

        def read() -> list[dict[str, Any]]:
            records = (
                _pb()
                .collection("messages")
                .get_full_list(
                    query_params={
                        "filter": f'session_id="{sid}"',
                        "sort": _MESSAGE_ORDER,
                        "fields": "id,role,metadata_json,attachments_json",
                    }
                )
            )
            rows = []
            for record in records:
                metadata = _json_loads(getattr(record, "metadata_json", None), {})
                if not isinstance(metadata, dict):
                    metadata = {}
                rows.append(
                    {
                        "id": record.id,
                        "role": record.role,
                        "attachments": _json_loads(getattr(record, "attachments_json", None), []),
                        "metadata": {"request_snapshot": metadata.get("request_snapshot")},
                    }
                )
                if _PARENT_MESSAGE_METADATA_KEY in metadata:
                    rows[-1]["parent_message_id"] = metadata[_PARENT_MESSAGE_METADATA_KEY]
            _restore_legacy_links(rows)
            return rows

        try:
            return await asyncio.to_thread(read)
        except Exception as exc:
            logger.warning("get_messages_for_sources failed: %s", exc)
            return []

    @_captured_store_context
    async def get_messages_for_context(
        self, session_id: str, leaf_message_id: int | str | None = None
    ) -> list[dict[str, Any]]:
        messages = await self.get_messages(session_id)
        if leaf_message_id is not None:
            _restore_legacy_links(messages)
            # Follow only this session's ancestors, stopping at broken links or cycles.
            remaining = {str(row["id"]): row for row in messages}
            chain = []
            current = remaining.pop(str(leaf_message_id), None)
            while current is not None:
                chain.append(current)
                parent = current.get("parent_message_id")
                current = remaining.pop(str(parent), None) if parent is not None else None
            messages = chain[::-1]
        return [
            {
                "id": m["id"],
                "role": m["role"],
                "content": m["content"] or "",
                "events": filter_ask_user_events(m.get("events")),
                "metadata": m.get("metadata") or {},
            }
            for m in messages
            if m["role"] in ("user", "assistant", "system")
        ]

    def _message_record_to_dict(self, record: Any) -> dict[str, Any]:
        raw_metadata = _json_loads(getattr(record, "metadata_json", None), {})
        metadata = dict(raw_metadata) if isinstance(raw_metadata, dict) else {}
        parent_message_id = metadata.pop(_PARENT_MESSAGE_METADATA_KEY, _PARENT_OMITTED)
        message = {
            "id": getattr(record, "id", ""),
            "session_id": getattr(record, "session_id", ""),
            "role": getattr(record, "role", ""),
            "content": getattr(record, "content", "") or "",
            "capability": getattr(record, "capability", "") or "",
            "events": _json_loads(getattr(record, "events_json", None), []),
            "attachments": _json_loads(getattr(record, "attachments_json", None), []),
            "metadata": metadata,
            "created_at": _to_float(getattr(record, "msg_created_at", None)),
        }
        if parent_message_id is not _PARENT_OMITTED:
            message["parent_message_id"] = parent_message_id
        return message

    # ------------------------------------------------------------------
    # Turns
    # ------------------------------------------------------------------

    @_captured_store_context
    async def begin_turn(
        self,
        session_id: str,
        capability: str = "",
        *,
        turn_id: str | None = None,
        owner_id: str = "",
        fencing_token: int = 0,
    ) -> dict[str, Any]:
        sid = _validate_id(session_id, "session_id")
        uid = _current_user_id()
        now = time.time()
        resolved_turn_id = _validate_id(
            turn_id or f"turn_{int(now * 1000)}_{uuid.uuid4().hex[:10]}", "turn_id"
        )

        def _create():
            # Guard: ensure the session exists AND belongs to the current user.
            session = _find_session_record(_pb(), sid, uid)
            if session is None:
                raise ValueError(f"Session not found: {sid}")
            if _has_resource_ownership(session):
                try:
                    created_at = _owned_write(
                        "begin_turn",
                        {"now": now, "capability": capability or ""},
                        session_id=sid,
                        turn_id=resolved_turn_id,
                        owner_id=owner_id or "",
                        fencing_token=max(0, int(fencing_token)),
                    )
                    if type(created_at) not in (int, float):
                        raise PocketBaseOwnershipError("unsupported_protocol")
                    return created_at
                except PocketBaseOwnershipError as exc:
                    if exc.code == "active_turn":
                        raise ActiveTurnConflict(
                            "Session already has an active turn", turn_id=exc.turn_id
                        ) from exc
                    raise
            # Guard: no duplicate active turns
            session_turns = (
                _pb()
                .collection("turns")
                .get_full_list(query_params={"filter": f'session_id="{sid}"'})
            )
            active = [
                record
                for record in session_turns
                if getattr(record, "status", "") in ACTIVE_TURN_STATUSES
            ]
            if active:
                raise ActiveTurnConflict(
                    f"Session already has an active turn: {active[0].turn_id}",
                    turn_id=str(active[0].turn_id),
                )
            return (
                _pb()
                .collection("turns")
                .create(
                    {
                        "turn_id": resolved_turn_id,
                        "session_id": sid,
                        "capability": capability or "",
                        "status": "running",
                        "error": "",
                        "turn_created_at": now,
                        "turn_updated_at": now,
                        "finished_at": None,
                        "owner_id": owner_id or "",
                        "fencing_token": max(0, int(fencing_token)),
                        "state_version": 1,
                        "failure_code": "",
                        "retryable": False,
                        "assistant_message_id": None,
                    }
                )
            )

        try:
            persisted = await asyncio.to_thread(_create)
            if isinstance(persisted, (int, float)):
                now = persisted
        except (ActiveTurnConflict, PocketBaseOwnershipError):
            raise
        except Exception as exc:
            # A turn_id collision or an unrelated validation error must not
            # masquerade as contention for the one-active-session index.
            message = str(exc).lower()
            if (
                "idx_turns_one_active_session" in message
                or "unique constraint failed: turns.session_id" in message
            ):
                raise ActiveTurnConflict(f"Session already has an active turn: {sid}") from exc
            # PocketBase may return only a generic validation error. Confirm
            # the concurrent owner instead of relying on the error wording.
            active = None
            with contextlib.suppress(Exception):
                active = await self.get_active_turn(sid)
            if active and active["turn_id"] != resolved_turn_id:
                conflicting_turn_id = active["turn_id"]
                raise ActiveTurnConflict(
                    f"Session already has an active turn: {conflicting_turn_id}",
                    turn_id=conflicting_turn_id,
                ) from exc
            raise
        return {
            **({PROTECTED_TURN_FIELD: True} if type(persisted) in (int, float) else {}),
            "id": resolved_turn_id,
            "turn_id": resolved_turn_id,
            "session_id": sid,
            "capability": capability or "",
            "status": "running",
            "error": "",
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
            "last_seq": 0,
            "owner_id": owner_id or "",
            "fencing_token": max(0, int(fencing_token)),
            "state_version": 1,
            "failure_code": "",
            "retryable": False,
            "assistant_message_id": None,
        }

    @_captured_store_context
    async def create_turn(self, session_id: str, capability: str = "") -> dict[str, Any]:
        return await self.begin_turn(session_id, capability)

    @_captured_store_context
    async def get_turn(self, turn_id: str) -> dict[str, Any] | None:
        tid = _validate_id(turn_id, "turn_id")

        def _get():
            records = (
                _pb().collection("turns").get_full_list(query_params={"filter": f'turn_id="{tid}"'})
            )
            return records[0] if records else None

        record = await asyncio.to_thread(_get)
        if record and await self.get_session(str(getattr(record, "session_id", ""))) is None:
            return None
        return self._turn_record_to_dict(record) if record else None

    @_captured_store_context
    async def get_active_turn(self, session_id: str) -> dict[str, Any] | None:
        if await self.get_session(session_id) is None:
            return None
        sid = _validate_id(session_id, "session_id")

        def _get():
            records = (
                _pb()
                .collection("turns")
                .get_full_list(
                    query_params={"filter": f'session_id="{sid}"', "sort": "-turn_updated_at"}
                )
            )
            active = [
                record
                for record in records
                if getattr(record, "status", "") in ACTIVE_TURN_STATUSES
            ]
            active.sort(key=lambda record: getattr(record, "turn_updated_at", 0), reverse=True)
            return active[0] if active else None

        record = await asyncio.to_thread(_get)
        return self._turn_record_to_dict(record) if record else None

    @_captured_store_context
    async def list_active_turns(self, session_id: str) -> list[dict[str, Any]]:
        if await self.get_session(session_id) is None:
            return []
        sid = _validate_id(session_id, "session_id")

        def _list():
            records = (
                _pb()
                .collection("turns")
                .get_full_list(
                    query_params={"filter": f'session_id="{sid}"', "sort": "-turn_updated_at"}
                )
            )
            active = [
                record
                for record in records
                if getattr(record, "status", "") in ACTIVE_TURN_STATUSES
            ]
            active.sort(key=lambda record: getattr(record, "turn_updated_at", 0), reverse=True)
            return active

        try:
            records = await asyncio.to_thread(_list)
            return [self._turn_record_to_dict(r) for r in records]
        except Exception:
            return []

    @_captured_store_context
    async def list_orphaned_failed_turns(self, session_id: str) -> list[dict[str, Any]]:
        if await self.get_session(session_id) is None:
            return []
        sid = _validate_id(session_id, "session_id")

        def _list():
            return (
                _pb()
                .collection("turns")
                .get_full_list(
                    query_params={
                        "filter": f'session_id="{sid}" && status="failed"',
                        "sort": "turn_created_at",
                    }
                )
            )

        try:
            records = await asyncio.to_thread(_list)
        except Exception:
            logger.exception("Could not list orphaned failed turns for session %s", sid)
            return []
        return [
            self._turn_record_to_dict(record)
            for record in records
            if not getattr(record, "assistant_message_id", None)
        ]

    @_captured_store_context
    async def list_nonterminal_turns(self) -> list[dict[str, Any]]:
        def _list():
            records = (
                _pb().collection("turns").get_full_list(query_params={"sort": "turn_updated_at"})
            )
            return [
                record
                for record in records
                if getattr(record, "status", "") in ACTIVE_TURN_STATUSES
            ]

        records = await asyncio.to_thread(_list)
        result = []
        for record in records:
            if await self.get_session(str(getattr(record, "session_id", ""))) is not None:
                result.append(self._turn_record_to_dict(record))
        return result

    @_captured_store_context
    async def transition_turn(
        self,
        turn_id: str,
        status: str,
        *,
        expected_status: str | None = None,
        fencing_token: int | None = None,
        error: str = "",
        failure_code: str = "",
        retryable: bool = False,
    ) -> bool:
        if status not in ALL_TURN_STATUSES:
            raise ValueError(f"Unsupported turn status: {status}")
        tid = _validate_id(turn_id, "turn_id")
        now = time.time()
        finished_at = now if status in TERMINAL_TURN_STATUSES else None

        def _lookup():
            return (
                _pb().collection("turns").get_full_list(query_params={"filter": f'turn_id="{tid}"'})
            )

        records = await asyncio.to_thread(_lookup)
        if not records:
            return False
        record = records[0]
        protected = bool(getattr(record, "session_ref", ""))
        if not protected and await self.get_session(str(getattr(record, "session_id", ""))) is None:
            return False

        def _update():
            # Protected writes check visibility and generation in the same transaction.
            if protected:
                writer = current_turn_writer()
                context = {"owner_id": writer[1]} if writer is not None and writer[0] == tid else {}
                fence = (
                    fencing_token if fencing_token is not None else (writer[2] if context else 0)
                )
                return _owned_write(
                    "transition_turn",
                    {
                        "now": now,
                        "status": status,
                        "expected_status": expected_status,
                        "error": error,
                        "failure_code": failure_code,
                        "retryable": retryable,
                    },
                    turn_id=tid,
                    fencing_token=fence,
                    **context,
                )
            current_status = getattr(record, "status", "running")
            current_token = int(getattr(record, "fencing_token", 0) or 0)
            if expected_status is not None and current_status != expected_status:
                return False
            if fencing_token is not None and current_token != int(fencing_token):
                return False
            if current_status in TERMINAL_TURN_STATUSES and current_status != status:
                return False
            _pb().collection("turns").update(
                record.id,
                {
                    "status": status,
                    "error": error or "",
                    "failure_code": failure_code or "",
                    "turn_updated_at": now,
                    "finished_at": finished_at,
                    "state_version": int(getattr(record, "state_version", 1) or 1) + 1,
                    "retryable": bool(retryable),
                },
            )
            return True

        try:
            updated = await asyncio.to_thread(_update)
        except PocketBaseOwnershipError as exc:
            if exc.code in {"stale_generation", "session_unavailable", "turn_unavailable"}:
                return False
            raise
        except Exception as exc:
            if protected or (status == "failed" and failure_code == "worker_lost"):
                raise
            logger.warning(f"update_turn_status failed: {exc}")
            return False

        return updated

    @_captured_store_context
    async def cancel_protected_turn(
        self,
        turn_id: str,
        *,
        status: str,
        error: str,
        failure_code: str,
        retryable: bool,
        done: dict[str, Any],
    ) -> dict[str, Any]:
        writer = current_turn_writer()
        if writer is None or writer[0] != turn_id:
            raise PocketBaseOwnershipError("stale_generation")
        tid, owner, fence = writer
        result = await asyncio.to_thread(
            _owned_write,
            "cancel_turn",
            {
                "status": status,
                "error": error,
                "failure_code": failure_code,
                "retryable": retryable,
                "now": time.time(),
                "done": done,
            },
            turn_id=tid,
            owner_id=owner,
            fencing_token=fence,
        )
        if not isinstance(result, dict) or result != done:
            raise PocketBaseOwnershipError("invalid_terminal_receipt")
        return result

    @_captured_store_context
    async def update_turn_status(self, turn_id: str, status: str, error: str = "") -> bool:
        return await self.transition_turn(turn_id, status, error=error)

    def _turn_record_to_dict(self, record: Any) -> dict[str, Any]:
        turn_id = getattr(record, "turn_id", getattr(record, "id", ""))
        return {
            "id": turn_id,
            "turn_id": turn_id,
            "session_id": getattr(record, "session_id", ""),
            "capability": getattr(record, "capability", "") or "",
            "status": getattr(record, "status", "running") or "running",
            "error": getattr(record, "error", "") or "",
            "created_at": _to_float(getattr(record, "turn_created_at", None)),
            "updated_at": _to_float(getattr(record, "turn_updated_at", None)),
            "finished_at": _to_float(getattr(record, "finished_at", None)) or None,
            "last_seq": 0,
            "owner_id": getattr(record, "owner_id", "") or "",
            "fencing_token": int(getattr(record, "fencing_token", 0) or 0),
            "state_version": int(getattr(record, "state_version", 1) or 1),
            "failure_code": getattr(record, "failure_code", "") or "",
            "retryable": bool(getattr(record, "retryable", False)),
            "assistant_message_id": getattr(record, "assistant_message_id", None),
        }

    @_captured_store_context
    async def link_turn_message(self, turn_id: str, assistant_message_id: int | str) -> bool:
        if await self.get_turn(turn_id) is None:
            return False
        tid = _validate_id(turn_id, "turn_id")
        message_id = _validate_id(str(assistant_message_id), "assistant_message_id")

        def _link() -> bool:
            page = (
                _pb()
                .collection("turns")
                .get_list(1, 1, query_params={"filter": f'turn_id="{tid}"'})
            )
            turns = self._page_items(page)
            if not turns:
                return False
            record = turns[0]
            if getattr(record, "session_ref", ""):
                writer = current_turn_writer()
                if writer is None or writer[0] != tid:
                    raise PocketBaseOwnershipError("stale_generation")
                _, owner, fence = writer
                return _owned_write(
                    "link_turn_message",
                    {"message_id": message_id, "now": time.time()},
                    turn_id=tid,
                    owner_id=owner,
                    fencing_token=fence,
                )
            if getattr(record, "assistant_message_id", None):
                return False
            _pb().collection("turns").update(
                record.id,
                {
                    "assistant_message_id": message_id,
                    "turn_updated_at": time.time(),
                },
            )
            return True

        return await asyncio.to_thread(_link)

    @_captured_store_context
    async def get_message_trace(
        self,
        session_id: str,
        message_id: int | str,
        after_seq: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any] | None:
        try:
            sid = _validate_id(session_id, "session_id")
            mid = _validate_id(str(message_id), "message_id")
        except ValueError:
            return None
        row_limit = 500 if limit is None else min(1000, max(1, int(limit)))
        uid = _current_user_id()

        def _get():
            pb = _pb()
            if _find_session_record(pb, sid, uid) is None:
                return None
            message_page = pb.collection("messages").get_list(
                1,
                1,
                query_params={"filter": f'id="{mid}" && session_id="{sid}"'},
            )
            messages = self._page_items(message_page)
            if not messages:
                return None
            turn_page = pb.collection("turns").get_list(
                1,
                1,
                query_params={"filter": f'assistant_message_id="{mid}"'},
            )
            turns = self._page_items(turn_page)
            if not turns:
                return None
            turn = turns[0]
            turn_id = str(getattr(turn, "turn_id", getattr(turn, "id", "")) or "")
            stats_page = pb.collection("turn_events").get_list(
                1,
                1,
                query_params={"filter": f'turn_id="{turn_id}"', "sort": "-seq"},
            )
            last_rows = self._page_items(stats_page)
            last_seq = int(getattr(last_rows[0], "seq", 0) or 0) if last_rows else 0
            event_page = pb.collection("turn_events").get_list(
                1,
                row_limit,
                query_params={
                    "filter": f'turn_id="{turn_id}" && seq>{max(0, int(after_seq))}',
                    "sort": "seq",
                },
            )
            events = [
                self._event_record_to_payload(row, sid, turn_id)
                for row in self._page_items(event_page)
            ]
            loaded_seq = int(events[-1]["seq"]) if events else max(0, int(after_seq))
            complete = loaded_seq >= last_seq
            return {
                "session_id": sid,
                "message_id": message_id,
                "turn_id": turn_id,
                "events": events,
                "total": self._page_total(stats_page),
                "last_seq": last_seq,
                "next_seq": None if complete else loaded_seq,
                "complete": complete,
            }

        return await asyncio.to_thread(_get)

    # ------------------------------------------------------------------
    # Turn events — synchronously durable before terminal transition
    # ------------------------------------------------------------------

    @_captured_store_context
    async def append_turn_event(self, turn_id: str, event: dict[str, Any]) -> dict[str, Any]:
        """Single-event convenience wrapper over ``append_turn_events``."""
        persisted = await self.append_turn_events(turn_id, [event])
        return persisted[0]

    @_captured_store_context
    async def append_turn_events(
        self, turn_id: str, events: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        return await self.append_events(turn_id, events)

    @_captured_store_context
    async def append_events(
        self,
        turn_id: str,
        events: list[dict[str, Any]],
        *,
        fencing_token: int | None = None,
    ) -> list[dict[str, Any]]:
        """Idempotently persist a batch before the caller can publish DONE."""
        if await self.get_turn(turn_id) is None:
            raise ValueError("Turn not found in this workspace")
        tid = _validate_id(turn_id, "turn_id")

        def _persist() -> list[dict[str, Any]]:
            pb = _pb()
            turns = pb.collection("turns").get_full_list(
                query_params={"filter": f'turn_id="{tid}"'}
            )
            if turns and getattr(turns[0], "session_ref", ""):
                now = time.time()
                batch = [
                    {
                        **event,
                        "seq": int(event.get("seq") or 0),
                        "timestamp": float(event.get("timestamp") or now),
                        "type": str(event.get("type") or ""),
                        "source": str(event.get("source") or ""),
                        "stage": str(event.get("stage") or ""),
                        "content": str(event.get("content") or "")[:10000],
                        "metadata": event.get("metadata") or {},
                    }
                    for event in events
                ]
                writer = current_turn_writer()
                context = {"owner_id": writer[1]} if writer is not None and writer[0] == tid else {}
                fence = (
                    fencing_token if fencing_token is not None else (writer[2] if context else 0)
                )
                return _owned_write(
                    "append_events",
                    {"events": batch},
                    turn_id=tid,
                    fencing_token=fence,
                    **context,
                )
            if fencing_token is not None and (
                not turns or int(getattr(turns[0], "fencing_token", 0) or 0) != int(fencing_token)
            ):
                raise RuntimeError(f"Turn lease lost: {tid}")

            existing_rows = pb.collection("turn_events").get_full_list(
                query_params={"filter": f'turn_id="{tid}"', "sort": "seq"}
            )
            existing_by_seq = {
                int(getattr(record, "seq", 0) or 0): record for record in existing_rows
            }
            next_seq = max(existing_by_seq, default=0) + 1
            payloads: list[dict[str, Any]] = []
            now = time.time()
            for event in events:
                payload = dict(event)
                seq = int(payload.get("seq") or 0)
                if seq <= 0:
                    seq = next_seq
                    next_seq += 1
                else:
                    next_seq = max(next_seq, seq + 1)
                payload["turn_id"] = payload.get("turn_id") or tid
                payload["seq"] = seq
                payload["timestamp"] = float(payload.get("timestamp") or now)

                existing = existing_by_seq.get(seq)
                if existing is not None:
                    same = (
                        (getattr(existing, "type", "") or "") == str(payload.get("type", ""))
                        and (getattr(existing, "source", "") or "")
                        == str(payload.get("source", ""))
                        and (getattr(existing, "stage", "") or "") == str(payload.get("stage", ""))
                        and (getattr(existing, "content", "") or "")
                        == str(payload.get("content", "") or "")[:10000]
                        and _json_loads(getattr(existing, "metadata_json", None), {})
                        == (payload.get("metadata") or {})
                    )
                    if not same:
                        raise ValueError(f"Turn event conflict: {tid} seq={seq}")
                    payload["timestamp"] = _to_float(
                        getattr(existing, "event_timestamp", None), payload["timestamp"]
                    )
                    payloads.append(payload)
                    continue

                record = pb.collection("turn_events").create(
                    {
                        "turn_id": tid,
                        "session_id": payload.get("session_id", ""),
                        "seq": seq,
                        "type": payload.get("type", ""),
                        "source": payload.get("source", ""),
                        "stage": payload.get("stage", ""),
                        "content": str(payload.get("content", ""))[:10000],
                        "metadata_json": payload.get("metadata", {}),
                        "event_timestamp": payload["timestamp"],
                    }
                )
                existing_by_seq[seq] = record
                payloads.append(payload)
            return payloads

        return await asyncio.to_thread(_persist)

    @_captured_store_context
    async def get_turn_events(self, turn_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        """Retrieve persisted turn events from PocketBase (post-turn replay)."""
        turn = await self.get_turn(turn_id)
        if turn is None:
            return []
        worker_lost = turn["status"] == "failed" and turn["failure_code"] == "worker_lost"
        tid = _validate_id(turn_id, "turn_id")

        def _get():
            filter_str = f'turn_id="{tid}"'
            if after_seq > 0 and not worker_lost:
                filter_str += f" && seq > {after_seq}"
            return (
                _pb()
                .collection("turn_events")
                .get_full_list(query_params={"filter": filter_str, "sort": "seq"})
            )

        try:
            records = await asyncio.to_thread(_get)
            events = [
                {
                    "type": getattr(r, "type", ""),
                    "source": getattr(r, "source", ""),
                    "stage": getattr(r, "stage", ""),
                    "content": getattr(r, "content", "") or "",
                    "metadata": _json_loads(getattr(r, "metadata_json", None), {}),
                    "session_id": getattr(r, "session_id", ""),
                    "turn_id": tid,
                    "seq": int(getattr(r, "seq", 0)),
                    "timestamp": _to_float(getattr(r, "event_timestamp", None)),
                }
                for r in records
            ]
        except Exception as exc:
            if worker_lost:
                raise
            logger.warning(f"get_turn_events failed: {exc}")
            return []
        if worker_lost and not any(
            event["type"] == "done" and event["metadata"].get("error_code") == "worker_lost"
            for event in events
        ):
            terminal = worker_loss_events(turn["session_id"], turn["error"], turn["retryable"])
            if events and events[-1]["type"] == "error" and events[-1]["source"] == "turn_recovery":
                terminal = terminal[1:]
            last_seq = max((event["seq"] for event in events), default=0)
            for seq, event in enumerate(terminal, start=last_seq + 1):
                event.update(seq=seq, timestamp=turn["finished_at"])
            try:
                persisted = await self.append_events(
                    turn_id, terminal, fencing_token=turn["fencing_token"]
                )
            except Exception as exc:
                if getattr(exc, "status", None) != 400:
                    raise
                persisted = await self.append_events(
                    turn_id, terminal, fencing_token=turn["fencing_token"]
                )
            events.extend(persisted)
        return [event for event in events if event["seq"] > after_seq]

    @_captured_store_context
    async def get_events(self, turn_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        return await self.get_turn_events(turn_id, after_seq)

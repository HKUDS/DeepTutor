"""Lightweight JSONL conversation store for partner sessions.

One JSONL file per session key (``telegram:12345``, ``web:<session_id>``,
``partner:<id>`` …) under ``data/partners/<id>/sessions/``. This is the
partner-side replacement for the deleted engine's SessionManager: it only
has to hand the chat agent loop an OpenAI-format ``conversation_history``
and back the history API, so a flat append-only file per session is enough.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, tzinfo
import json
import logging
from pathlib import Path
import threading
from typing import Any

from deeptutor.partners.helpers import safe_filename
from deeptutor.services.partners.turn_failure import present_saved_failure, saved_failure

logger = logging.getLogger(__name__)

_HISTORY_MAX_MESSAGES = 40
_HISTORY_MAX_CHARS = 24_000
_ARCHIVE_PREFIX = "_archived_"


# Each chat platform names its own conversation kinds, and the channels
# already carry that word inbound: Feishu sends ``chat_type`` ("group" /
# "p2p"), Slack and Mattermost send ``channel_type`` ("im"; "D" / "O" / "P" /
# "G"). This is the one place those vocabularies become the two words a
# reader of the conversation list cares about. A value not listed here — a
# channel that says nothing, or says something new — yields "", and the list
# stays silent rather than guessing.
_CONVERSATION_SCOPES: dict[str, dict[str, str]] = {
    "feishu": {"group": "group", "p2p": "direct"},
    "slack": {"im": "direct", "channel": "group", "group": "group", "mpim": "group"},
    "mattermost": {"d": "direct", "o": "group", "p": "group", "g": "group"},
}


def conversation_scope(channel: str, chat_type: str) -> str:
    """Whether a conversation is a ``group`` chat, a ``direct`` one, or unknown."""
    return _CONVERSATION_SCOPES.get(channel.strip().lower(), {}).get(
        str(chat_type or "").strip().lower(), ""
    )


def _is_message_record(record: Any) -> bool:
    if not isinstance(record, dict) or not record.get("role"):
        return False
    if record.get("content"):
        return True
    attachments = record.get("attachments")
    return (
        isinstance(record.get("content"), str)
        and isinstance(attachments, list)
        and any(
            isinstance(item, dict)
            and item.get("type") == "image"
            and isinstance(item.get("filename"), str)
            and bool(item["filename"])
            for item in attachments
        )
    )


def message_time(record: dict[str, Any], tz: tzinfo | None) -> datetime | None:
    """按首次发布时间还原消息。补写历史文件的时间可能晚于用户看到消息的时间。"""
    published = (record.get("metadata") or {}).get("web_at_ms")
    try:
        if published is not None:
            return datetime.fromtimestamp(published / 1000, tz)
        return datetime.fromisoformat(record["timestamp"]).astimezone(tz)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


class PartnerSessionStore:
    """Append-only JSONL persistence for one partner's conversations."""

    def __init__(self, sessions_dir: Path) -> None:
        self._dir = sessions_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()

    def _path(self, session_key: str) -> Path:
        return self._dir / f"{self._stem(session_key)}.jsonl"

    @staticmethod
    def is_archived_key(session_key: str) -> bool:
        return safe_filename(session_key).startswith(_ARCHIVE_PREFIX)

    # ── session metadata (archived flag) ──────────────────────────
    #
    # The web app drives session lifecycle by key (resume / delete / branch),
    # so a web session is archived with a soft flag in this sidecar rather than
    # renamed — the file keeps its key and stays resumable. IM still uses the
    # rename-based ``archive()`` to free a chat's fixed key for a fresh start.

    @property
    def _index_path(self) -> Path:
        return self._dir / "_index.json"

    def _load_index(self) -> dict[str, Any]:
        path = self._index_path
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_index(self, index: dict[str, Any]) -> None:
        with self._write_lock:
            self._index_path.write_text(
                json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
            )

    def _stem(self, session_key: str) -> str:
        # Single source of truth for key → on-disk stem. ``safe_filename``
        # neutralizes path separators (so a key can't escape the sessions dir);
        # we additionally strip leading/trailing dots and fall back to
        # ``default`` so a degenerate key (empty, ``.`` / ``..``) can't produce a
        # hidden or dots-only file. NOTE: safe_filename is intentionally lossy —
        # ``:`` and ``/`` both fold to ``_`` — so keys differing only in unsafe
        # characters share a file. Callers build keys from safe components (uuid
        # hex, slugged ascii ids), so that collision is unreachable in practice;
        # making the mapping injective would rename every existing session file
        # (``web:<id>`` → ``web_<id>.jsonl``) and orphan history, so it is left
        # as-is deliberately.
        return safe_filename(session_key).strip(".") or "default"

    def is_archived(self, session_key: str) -> bool:
        """Archived = soft flag in the index OR a legacy ``_archived_`` file."""
        stem = self._stem(session_key)
        if bool(self._load_index().get(stem, {}).get("archived")):
            return True
        return self.is_archived_key(session_key)

    def set_archived(self, session_key: str, archived: bool) -> bool:
        if not self._path(session_key).exists():
            return False
        stem = self._stem(session_key)
        index = self._load_index()
        entry = index.get(stem, {})
        if archived:
            entry["archived"] = True
        else:
            entry.pop("archived", None)
        if entry:
            index[stem] = entry
        else:
            index.pop(stem, None)
        self._save_index(index)
        return True

    def delete_session(self, session_key: str) -> bool:
        """Remove a session's file and its index entry. Returns whether it existed."""
        path = self._path(session_key)
        existed = path.exists()
        with self._write_lock:
            path.unlink(missing_ok=True)
        index = self._load_index()
        if index.pop(self._stem(session_key), None) is not None:
            self._save_index(index)
        return existed

    def branch(self, source_key: str, new_key: str) -> dict[str, Any] | None:
        """Copy *source_key*'s full history into *new_key* and archive the source.

        Returns the new session's summary, or ``None`` if the source is empty.
        Raises ``FileExistsError`` if the destination already exists.
        The new key keeps the conversation going with the same context while the
        original is preserved (archived) and still resumable.
        """
        records = self._read_records(source_key)
        if not records:
            return None
        dest = self._path(new_key)
        with self._write_lock:
            with open(dest, "x", encoding="utf-8") as f:
                for record in records:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.set_archived(source_key, True)
        return self._session_summary(dest)

    # ── write ─────────────────────────────────────────────────────

    def append(
        self,
        session_key: str,
        role: str,
        content: str,
        *,
        channel: str = "",
        sender_id: str = "",
        chat_id: str = "",
        scope: str = "",
        metadata: dict[str, Any] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        record: dict[str, Any] = {
            "role": role,
            "content": content,
            "timestamp": datetime.now().isoformat(),
        }
        if channel:
            record["channel"] = channel
        if sender_id:
            record["sender_id"] = sender_id
        # Which conversation on the platform this turn came from. Written here
        # because the channel knows it authoritatively at delivery time and
        # nothing downstream can recover it: the conversation list showed every
        # Feishu group exactly like a DM (#1229).
        if chat_id:
            record["chat_id"] = chat_id
        if scope:
            record["scope"] = scope
        if metadata:
            record["metadata"] = metadata
        if attachments:
            record["attachments"] = attachments
        # The turn's trace (thinking / tool calls / narration) so the web chat
        # can rehydrate the collapsible "Done" activity after a refresh — the
        # IM channels never read it back, but it costs only storage there.
        if events:
            record["events"] = events
        line = json.dumps(record, ensure_ascii=False)
        with self._write_lock:
            with open(self._path(session_key), "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def project_turn(self, session_key: str, event_id: str, records: list[dict[str, Any]]) -> None:
        """按收件标识补写可见历史。执行者退出后，接手者只补缺失的记录。"""
        from deeptutor.services.partners.manager import (
            _acquire_web_turn_lock,
            _release_web_turn_lock,
        )

        path = self._path(session_key)
        lock = _acquire_web_turn_lock(path.with_suffix(".projection.lock"))
        try:
            # 进程退出时文件末尾可能只写了半行。先隔开残行，保留此前
            # 的完整记录，也让最后一行只缺换行符时仍可去重。
            with self._write_lock, path.open("a+b") as stream:
                if stream.tell():
                    stream.seek(-1, 2)
                    if stream.read(1) != b"\n":
                        stream.write(b"\n")
            present = {
                (record.get("metadata") or {}).get("inbox_message_id")
                for record in self._read_records(session_key, strict_io=True)
            }
            for index, record in enumerate(records):
                key = f"{event_id}:{index}"
                if key not in present:
                    attrs = dict(record)
                    attrs["metadata"] = {**(attrs.get("metadata") or {}), "inbox_message_id": key}
                    self.append(session_key, **attrs)
        finally:
            _release_web_turn_lock(lock)

    def clear(self, session_key: str) -> bool:
        path = self._path(session_key)
        if not path.exists():
            return False
        path.unlink()
        return True

    def archive(self, session_key: str) -> dict[str, Any] | None:
        """Move the current session file aside and return its archive summary.

        The active key remains reusable: after archiving ``telegram:42``, new
        messages write to ``telegram_42.jsonl`` while the old file is kept as a
        separate archived session that can still be inspected through the
        history API by using the returned ``session_key``.
        """
        path = self._path(session_key)
        if not path.exists():
            return None
        records = self._read_records(session_key)
        if not records:
            return None

        safe_key = self._stem(session_key)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        archive_key = f"{_ARCHIVE_PREFIX}{stamp}_{safe_key}"
        archive_path = self._path(archive_key)
        suffix = 1
        while archive_path.exists():
            archive_key = f"{_ARCHIVE_PREFIX}{stamp}_{suffix}_{safe_key}"
            archive_path = self._path(archive_key)
            suffix += 1

        with self._write_lock:
            if not path.exists():
                return None
            path.replace(archive_path)

        return self._session_summary(archive_path)

    # ── read ──────────────────────────────────────────────────────

    def _read_records(self, session_key: str, *, strict_io: bool = False) -> list[dict[str, Any]]:
        path = self._path(session_key)
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        try:
            with path.open("rb") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if _is_message_record(data):
                        present_saved_failure(data)
                        records.append(data)
        except OSError:
            if strict_io:
                raise
            logger.exception("Failed to read partner session %s", session_key)
        return records

    def message_by_id(self, session_key: str, message_id: str) -> dict[str, Any] | None:
        """对账时区分读取失败和记录确实不存在。"""
        return next(
            (
                record
                for record in self._read_records(session_key, strict_io=True)
                if (record.get("metadata") or {}).get("message_id") == message_id
            ),
            None,
        )

    def has_message_id(self, session_key: str, message_id: str) -> bool:
        """Whether a record tagged with ``metadata.message_id`` is already saved."""
        return any(
            (record.get("metadata") or {}).get("message_id") == message_id
            for record in self._read_records(session_key)
        )

    def conversation_history(
        self,
        session_key: str,
        *,
        max_messages: int = _HISTORY_MAX_MESSAGES,
        max_chars: int = _HISTORY_MAX_CHARS,
        from_message_id: str | None = None,
        on_day: datetime | None = None,
    ) -> list[dict[str, str]]:
        """Return trailing history in OpenAI message format, budget-capped."""
        if max_messages <= 0 or (from_message_id and self.is_archived(session_key)):
            return []

        records = [record for record in self._read_records(session_key) if record.get("content")]
        first = []
        if from_message_id:
            for index, record in enumerate(records):
                meta = record.get("metadata") or {}
                if (
                    record["role"] == "assistant"
                    and meta.get("inbox_message_id") == f"{from_message_id}:0"
                ):
                    first = [{"role": "assistant", "content": str(record["content"])}]
                    records = records[index + 1 :]
                    max_chars -= len(first[0]["content"])
                    max_messages -= 1
                    if max_messages == 0:
                        return first
                    break
            else:
                return []
        window = []
        for record in records[-max_messages:]:
            if record["role"] not in {"user", "assistant"}:
                continue
            content = str(record["content"])
            if on_day is not None:
                stamp = message_time(record, on_day.tzinfo)
                if stamp is None or stamp.date() != on_day.date():
                    continue
                content = f"[{stamp.isoformat(timespec='seconds')}] {content}"
            window.append({"role": str(record["role"]), "content": content})
        total = 0
        kept: list[dict[str, str]] = []
        for message in reversed(window):
            total += len(message["content"])
            if kept and total > max_chars:
                break
            kept.append(message)
        kept.reverse()
        return first + kept

    def messages(self, session_key: str, *, limit: int = 100) -> list[dict[str, Any]]:
        """Raw records (role/content/timestamp/...) for the history API."""
        from deeptutor.services.session.provider_response_state import (
            redact_private_message_metadata,
        )

        records = self._read_records(session_key)[-limit:]
        redact_private_message_metadata(records)
        return records

    def messages_page(
        self, session_key: str, *, before: int | None = None, limit: int = 60
    ) -> dict[str, Any]:
        """One bounded history page, oldest first, with a stable older cursor.

        ``before`` is an exclusive record index. Appending new turns therefore
        cannot shift the cursor while a browser is reading earlier pages.
        """
        from deeptutor.services.session.provider_response_state import (
            redact_private_message_metadata,
        )

        capped_limit = max(1, min(limit, 200))
        cursor = None if before is None else max(before, 0)
        window: deque[dict[str, Any]] = deque(maxlen=capped_limit)
        total = 0
        path = self._path(session_key)
        if path.exists():
            try:
                with path.open(encoding="utf-8") as handle:
                    for line in handle:
                        try:
                            record = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not _is_message_record(record):
                            continue
                        if cursor is None or total < cursor:
                            window.append(record)
                        total += 1
            except OSError:
                logger.exception("Failed to read partner session %s", session_key)
        end = total if cursor is None else min(cursor, total)
        start = max(0, end - capped_limit)
        page = list(window)
        for record in page:
            present_saved_failure(record)
        redact_private_message_metadata(page)
        return {
            "messages": page,
            "next_before": start if start > 0 else None,
            "start": start,
            "total": total,
        }

    def previous_model_turn(self, session_key: str) -> dict[str, Any] | None:
        """Last private request header, used for tool order and cache diagnostics."""
        from deeptutor.services.session.model_history import model_turn

        return next(
            (
                record
                for row in reversed(self._read_records(session_key))
                if (record := model_turn(row)) is not None
            ),
            None,
        )

    def model_history(
        self, session_key: str, route: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """Retain complete model turns within the Partner's existing budget."""
        from deeptutor.services.session.model_history import history_groups, replay_group

        kept: list[list[dict[str, Any]]] = []
        chars = 0
        count = 0
        # 一次模型交换可能包含用户的问题和多条补充。把同一事件的可见
        # 记录一起交给 replay_group，模型原文就只回放一次。
        groups: list[list[dict[str, Any]]] = []
        previous = ""
        for group in history_groups(self._read_records(session_key)):
            metadata = group[0].get("metadata") or {}
            event_id = str(metadata.get("inbox_message_id") or "").rpartition(":")[0]
            if event_id and event_id == previous:
                groups[-1].extend(group)
            else:
                groups.append(group)
            previous = event_id
        for group in reversed(groups):
            messages = replay_group(group, route)
            size = len(json.dumps(messages, ensure_ascii=False))
            if kept and (
                chars + size > _HISTORY_MAX_CHARS or count + len(group) > _HISTORY_MAX_MESSAGES
            ):
                break
            kept.insert(0, messages)
            chars += size
            count += len(group)
        return [message for group in kept for message in group]

    def merged_messages(
        self, *, limit: int = 100, include_archived: bool = False
    ) -> list[dict[str, Any]]:
        """All sessions' records merged chronologically (recent-activity view)."""
        merged: list[tuple[str, int, dict[str, Any]]] = []
        sequence = 0
        for path in sorted(self._dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime):
            if not include_archived and self.is_archived(path.stem):
                continue
            key = path.stem
            for record in self._read_records(key):
                merged.append((str(record.get("timestamp", "")), sequence, record))
                sequence += 1
        merged.sort(key=lambda item: (item[0], item[1]))
        from deeptutor.services.session.provider_response_state import (
            redact_private_message_metadata,
        )

        records = [item[2] for item in merged[-limit:]]
        redact_private_message_metadata(records)
        return records

    def _session_summary(self, path: Path) -> dict[str, Any]:
        records = self._read_records(path.stem)
        last = records[-1] if records else {}
        archived = self.is_archived(path.stem)
        return {
            "session_key": path.stem,
            "title": self._derive_title(records),
            "message_count": len(records),
            "updated_at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(),
            "last_message": str(last.get("content", ""))[:200],
            **({"last_failure": failure} if (failure := saved_failure(last)) else {}),
            "archived": archived,
            **self._origin(records),
        }

    @staticmethod
    def _origin(records: list[dict[str, Any]]) -> dict[str, str]:
        """Where this conversation happens, from the first turn that recorded it.

        Sessions that predate the origin being written carry none, so the keys
        are omitted rather than emitted empty — the list then renders exactly
        as it did before instead of labelling everything "unknown".
        """
        for record in records:
            chat_id = str(record.get("chat_id") or "")
            if not chat_id:
                continue
            scope = str(record.get("scope") or "")
            return {"chat_id": chat_id, **({"scope": scope} if scope else {})}
        return {}

    @staticmethod
    def _derive_title(records: list[dict[str, Any]]) -> str:
        """A short, human label for a session — its opening user message.

        The first user turn is what a conversation is "about"; fall back to the
        first record of any role. First line only, trimmed to a chip-sized
        length. Empty for an empty session (the UI shows a generic label).
        """
        opener = next(
            (r for r in records if r.get("role") == "user"),
            records[0] if records else None,
        )
        if not opener:
            return ""
        text = str(opener.get("content", "")).strip()
        first_line = text.splitlines()[0] if text else ""
        return first_line[:60].strip()

    def list_sessions(self) -> list[dict[str, Any]]:
        return [
            self._session_summary(path)
            for path in sorted(
                self._dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True
            )
        ]


__all__ = ["PartnerSessionStore"]

"""A learner's chat conversations, read for 聊天整理成练习.

Read-only over her ``chat_history.db``: which conversations she had on a
day, and one conversation in full (her messages, the tutor's replies and
the photos she sent), so the parent can turn the questions she asked into
practice questions.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

from deeptutor.coco.progress import _has_tables, _open_readonly

ATTACHMENT_PREFIX = "/files/attachments/"
# One path segment: no separators, not "." / "..".
SAFE_PART = re.compile(r"^(?!\.{1,2}$)[^/\\\x00]+$")
QUESTION_PREVIEW = 80


@dataclass(frozen=True)
class Photo:
    session_id: str
    attachment_id: str
    filename: str


@dataclass(frozen=True)
class Turn:
    role: str  # "user" | "assistant"
    text: str
    at: float
    photos: tuple[Photo, ...] = ()


@dataclass(frozen=True)
class Conversation:
    session_id: str
    title: str
    first_at: float  # her first message that day
    last_at: float  # her last message that day
    asked: int  # her messages that day
    photos: int  # photos she sent that day
    first_question: str


def _photos(attachments_json: str | None) -> tuple[Photo, ...]:
    try:
        items = json.loads(attachments_json or "[]")
    except ValueError:
        return ()
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("type") != "image":
            continue
        path = urlparse(str(item.get("url") or "")).path
        if not path.startswith(ATTACHMENT_PREFIX):
            continue
        parts = [unquote(p) for p in path[len(ATTACHMENT_PREFIX) :].split("/")]
        if len(parts) == 3:
            found.append(Photo(*parts))
    return tuple(found)


def _user_rows(chat_db: Path) -> list[dict]:
    conn = _open_readonly(chat_db)
    if conn is None:
        return []
    with closing(conn):
        if not _has_tables(conn, "messages", "sessions"):
            return []
        rows = conn.execute(
            "SELECT m.session_id, s.title, m.content, m.attachments_json, m.created_at "
            "FROM messages m JOIN sessions s ON s.id = m.session_id "
            "WHERE m.role = 'user' AND s.deleted_at IS NULL ORDER BY m.created_at"
        )
        return [dict(row) for row in rows if str(row["content"] or "").strip()]


def _local_day(at: float, zone: ZoneInfo) -> date:
    return datetime.fromtimestamp(at, zone).date()


def list_conversations(chat_db: Path, day: date, zone: ZoneInfo) -> list[Conversation]:
    """Conversations she wrote in on ``day``, the most recent first."""
    by_session: dict[str, list[dict]] = defaultdict(list)
    for row in _user_rows(chat_db):
        if _local_day(row["created_at"], zone) == day:
            by_session[row["session_id"]].append(row)
    found = [
        Conversation(
            session_id=session_id,
            title=str(rows[0]["title"] or "").strip() or "（没有标题）",
            first_at=rows[0]["created_at"],
            last_at=rows[-1]["created_at"],
            asked=len(rows),
            photos=sum(len(_photos(r["attachments_json"])) for r in rows),
            first_question=str(rows[0]["content"]).strip()[:QUESTION_PREVIEW],
        )
        for session_id, rows in by_session.items()
    ]
    return sorted(found, key=lambda c: c.last_at, reverse=True)


def day_counts(chat_db: Path, zone: ZoneInfo, *, today: date, days: int = 7) -> dict[date, int]:
    """How many conversations she wrote in on each of the last ``days`` days."""
    sessions: dict[date, set[str]] = defaultdict(set)
    for row in _user_rows(chat_db):
        sessions[_local_day(row["created_at"], zone)].add(row["session_id"])
    span = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
    return {day: len(sessions.get(day, ())) for day in span}


def read_conversation(chat_db: Path, session_id: str) -> tuple[Turn, ...]:
    """Her messages and the tutor's replies, in order; () if gone or deleted."""
    conn = _open_readonly(chat_db)
    if conn is None:
        return ()
    with closing(conn):
        if not _has_tables(conn, "messages", "sessions"):
            return ()
        rows = conn.execute(
            "SELECT m.role, m.content, m.attachments_json, m.created_at "
            "FROM messages m JOIN sessions s ON s.id = m.session_id "
            "WHERE m.session_id = ? AND s.deleted_at IS NULL "
            "AND m.role IN ('user', 'assistant') ORDER BY m.created_at, m.id",
            (session_id,),
        )
        return tuple(
            Turn(
                role=row["role"],
                text=str(row["content"] or "").strip(),
                at=float(row["created_at"]),
                photos=_photos(row["attachments_json"]) if row["role"] == "user" else (),
            )
            for row in rows
            if str(row["content"] or "").strip()
        )


def photo_path(user_dir: Path, photo: Photo) -> Path | None:
    """Where a photo she sent is stored under her account, or None.

    Uploads live in ``workspaces/<ws>/chat/attachments/<conversation>/<id>_<name>``;
    any segment that could leave that folder is refused.
    """
    parts = (photo.session_id, photo.attachment_id, photo.filename)
    if not all(SAFE_PART.match(part) for part in parts):
        return None
    root = user_dir.resolve()
    stored = f"{photo.attachment_id}_{photo.filename}"
    for folder in sorted(user_dir.glob("workspaces/*/chat/attachments")):
        candidate = folder / photo.session_id / stored
        if candidate.is_file() and not candidate.is_symlink():
            if candidate.resolve().is_relative_to(root):
                return candidate
    return None

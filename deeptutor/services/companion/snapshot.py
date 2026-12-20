"""``get_learning_snapshot`` — module B's read-only learning view for A (决议 D6).

B stores no learning data. Each call reads, under the user's own scope:

* the learning journal (mission, last session, recent records);
* long-term memory (when the memory module is enabled);
* the practice notebook: recent mistakes and the number of due reviews.

Every source is optional and best-effort. A missing module, file or user
yields an empty section and a debug log line — never an exception, so a turn
is never blocked by its context.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
from datetime import datetime, timezone
import logging
import sqlite3
import time
from typing import Any

from deeptutor.services.companion.contracts import LearningSnapshot

logger = logging.getLogger(__name__)

_MAX_MEMORY_CHARS = 2000
_MAX_JOURNAL_CHARS = 2000
_MAX_MISTAKES = 5
_MAX_ACTIVITY = 5


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _user_for(user_id: str):
    from deeptutor.multi_user.models import LOCAL_ADMIN_ID
    from deeptutor.multi_user.paths import local_admin_user

    if not user_id or user_id == LOCAL_ADMIN_ID:
        return local_admin_user()
    from deeptutor.services.partners.interaction import actor_for_account

    return actor_for_account(user_id)


@contextlib.contextmanager
def _as_user(user_id: str) -> Iterator[bool]:
    try:
        from deeptutor.multi_user.paths import user_context

        user = _user_for(user_id)
    except Exception:  # noqa: BLE001
        logger.debug("companion snapshot: cannot resolve user %s", user_id, exc_info=True)
        user = None
    if user is None:
        yield False
        return
    with user_context(user):
        yield True


def _memory_summary() -> str:
    from deeptutor.modules.catalog import module_enabled

    if not module_enabled("memory"):
        return ""
    from deeptutor.services.memory import get_memory_store
    from deeptutor.services.memory.store import _NO_MEMORY

    text = get_memory_store().read_l3_concat()
    return "" if text.strip() == _NO_MEMORY.strip() else _clip(text, _MAX_MEMORY_CHARS)


def _journal() -> tuple[str, list[dict[str, Any]]]:
    from deeptutor.services.learning_journal import get_learning_journal_store

    store = get_learning_journal_store()
    journal = store.load()
    activity = [
        {"at": record.created_at, "kind": "record", "summary": f"{record.title}: {record.insight}"}
        for record in reversed(journal.records[-_MAX_ACTIVITY:])
    ]
    if not journal.last_session.is_empty():
        activity.insert(
            0,
            {
                "at": journal.last_session.updated_at,
                "kind": "session",
                "summary": journal.last_session.summary,
            },
        )
    return _clip(store.injection_markdown(journal=journal), _MAX_JOURNAL_CHARS), activity[
        :_MAX_ACTIVITY
    ]


def _practice() -> tuple[list[dict[str, Any]], int]:
    from deeptutor.services.session import get_sqlite_session_store

    db_path = get_sqlite_session_store().db_path
    now = time.time()
    with contextlib.closing(sqlite3.connect(db_path, timeout=5)) as conn:
        conn.row_factory = sqlite3.Row
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "notebook_entries" not in tables:
            return [], 0
        mistakes = [
            {
                "topic": row["section_title"] or row["material_title"] or "",
                "question": _clip(row["question"], 160),
                "wrong_at": row["updated_at"],
            }
            for row in conn.execute(
                "SELECT question, section_title, material_title, updated_at FROM notebook_entries"
                " WHERE is_correct = 0 AND COALESCE(result, '') != 'ungraded'"
                " AND COALESCE(resolved, 0) = 0 ORDER BY updated_at DESC LIMIT ?",
                (_MAX_MISTAKES,),
            )
        ]
        due = 0
        if "practice_review_state" in tables:
            due = int(
                conn.execute(
                    "SELECT COUNT(*) FROM practice_review_state WHERE is_mistake = 1"
                    " AND due_at <= ?",
                    (now,),
                ).fetchone()[0]
            )
    return mistakes, due


def _safe(
    reader: Callable[[], Any], default: Any, name: str, user_id: str, unavailable: list[str]
) -> Any:
    try:
        return reader()
    except Exception:  # noqa: BLE001
        logger.debug("companion snapshot: %s unavailable for %s", name, user_id, exc_info=True)
        unavailable.append(name)
        return default


def get_learning_snapshot(user_id: str) -> LearningSnapshot:
    """Read-only. Never raises; an empty snapshot means "nothing known yet"."""
    generated_at = datetime.now(timezone.utc)
    with _as_user(user_id) as resolved:
        if not resolved:
            return LearningSnapshot(user_id=user_id, generated_at=generated_at)
        unavailable: list[str] = []
        memory = _safe(_memory_summary, "", "memory", user_id, unavailable)
        journal_markdown, activity = _safe(_journal, ("", []), "journal", user_id, unavailable)
        mistakes, due = _safe(_practice, ([], 0), "practice", user_id, unavailable)
    return LearningSnapshot(
        user_id=user_id,
        generated_at=generated_at,
        unavailable=tuple(unavailable),
        memory_summary=memory,
        mistakes=mistakes,
        recent_activity=activity,
        due_reviews=due,
        journal_markdown=journal_markdown,
    )


__all__ = ["get_learning_snapshot"]

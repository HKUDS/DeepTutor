from __future__ import annotations

from contextlib import closing
import sqlite3

import pytest

from deeptutor.services.session import get_sqlite_session_store
from deeptutor.services.session.protocol import (
    HIDDEN_SUBMISSION_PREFIX,
    ResearchAttempt,
    ResearchOutlineRejected,
    SubmissionNotFound,
)
from deeptutor.services.workspace.context import workspace_context
from deeptutor.services.workspace.data_migration import migrate_data
from deeptutor.services.workspace.session_transfer import _conflicts
from tests.services.workspace.test_data_scope import account as account


@pytest.mark.asyncio
async def test_move_renumbers_turn_events_instead_of_colliding(account):
    """``turn_events.id`` is a surrogate; unrelated destination ids must not block."""
    target = account.create_workspace("Destination")["workspace_id"]
    with workspace_context():
        store = get_sqlite_session_store()
        session = await store.create_session("With events")
        turn = await store.create_turn(session["id"])
        await store.update_turn_status(turn["id"], "completed")
        await store.append_turn_events(
            turn["id"],
            [
                {"type": "content", "content": "first"},
                {"type": "content", "content": "second"},
            ],
        )
    with workspace_context(target):
        target_store = get_sqlite_session_store()
        other = await target_store.create_session("Existing")
        other_turn = await target_store.create_turn(other["id"])
        await target_store.update_turn_status(other_turn["id"], "completed")
        await target_store.append_turn_events(
            other_turn["id"], [{"type": "content", "content": "existing"}]
        )

    migrate_data("", target, ["chat"])

    with workspace_context(target):
        events = await get_sqlite_session_store().get_turn_events(turn["id"])
        assert [event["content"] for event in events] == ["first", "second"]


def test_conflict_check_quotes_legacy_unique_column_names():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("ATTACH DATABASE ':memory:' AS target")
        conn.execute('CREATE TABLE main.sessions (id TEXT PRIMARY KEY, "legacy""key" TEXT)')
        conn.execute(
            'CREATE TABLE target.sessions (id TEXT PRIMARY KEY, "legacy""key" TEXT UNIQUE)'
        )
        conn.execute("INSERT INTO main.sessions VALUES (?, ?)", ("moving", "shared"))
        conn.execute("INSERT INTO target.sessions VALUES (?, ?)", ("existing", "shared"))
        conn.execute("CREATE TEMP TABLE selected_sessions (id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO selected_sessions VALUES (?)", ("moving",))

        assert _conflicts(conn, "SELECT id FROM selected_sessions") == [
            "Destination conflict in sessions: legacy\"key='shared'."
        ]


@pytest.mark.asyncio
async def test_move_keeps_admitted_and_fenced_submissions(account):
    """A moved conversation still knows which requests ran and which may not."""
    target = account.create_workspace("Destination")["workspace_id"]
    digest = f"{HIDDEN_SUBMISSION_PREFIX}digest"
    with workspace_context():
        store = get_sqlite_session_store()
        session = await store.create_session("Research")
        await store.reserve_submission("ran", digest, session["id"])
        outline = await store.add_message(session["id"], "assistant", "Outline")
        turn = await store.begin_turn(
            session["id"], submission_id="ran", research_attempt=ResearchAttempt(outline)
        )
        await store.update_turn_status(turn["id"], "completed")
        await store.reserve_submission("waiting", digest, session["id"])
        await store.retire_submission(session["id"], "withdrawn")

    migrate_data("", target, ["chat"])

    with workspace_context(target):
        moved = get_sqlite_session_store()
        bound = await moved.submission_status(session["id"], "ran")
        assert (bound["state"], bound["turn"]["id"]) == ("bound", turn["id"])
        assert (await moved.submission_status(session["id"], "waiting"))["state"] == "reserved"
        assert (await moved.submission_status(session["id"], "withdrawn"))["state"] == "retired"
        with pytest.raises(RuntimeError, match="withdrawn"):
            await moved.reserve_submission("withdrawn", digest, session["id"])
        assert await moved.reserve_submission("ran", digest, session["id"]) == session["id"]
        attempts = await moved.outline_attempts(session["id"], outline)
        assert [row["submission_id"] for row in attempts] == ["ran"]
        with pytest.raises(ResearchOutlineRejected):
            await moved.begin_turn(
                session["id"], submission_id="waiting", research_attempt=ResearchAttempt(outline)
            )
    with workspace_context():
        with pytest.raises(SubmissionNotFound):
            await get_sqlite_session_store().submission_status(session["id"], "ran")

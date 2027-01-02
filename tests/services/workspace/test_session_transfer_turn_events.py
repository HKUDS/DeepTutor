from __future__ import annotations

from contextlib import closing
import sqlite3

import pytest

from deeptutor.services.path_service import get_path_service
from deeptutor.services.practice.storage import PracticeStore
from deeptutor.services.session import get_sqlite_session_store
from deeptutor.services.session.protocol import (
    HIDDEN_SUBMISSION_PREFIX,
    ResearchAttempt,
    ResearchOutlineRejected,
    SubmissionNotFound,
)
from deeptutor.services.workspace import WorkspaceError
from deeptutor.services.workspace.context import workspace_context
from deeptutor.services.workspace.data_migration import migrate_data
from deeptutor.services.workspace.session_move import move_chat
from deeptutor.services.workspace.session_transfer import (
    _conflicts,
    session_conflicts,
    transfer_sessions,
)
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


def _question(question_id, *, is_correct=False):
    return {
        "question_id": question_id,
        "question": f"What is 2+2? ({question_id})",
        "question_type": "short_answer",
        "correct_answer": "4",
        "user_answer": "4" if is_correct else "5",
        "is_correct": is_correct,
    }


async def _quiz(*questions):
    store = get_sqlite_session_store()
    session = await store.create_session("Quiz")
    await store.upsert_notebook_entries(session["id"], list(questions))
    practice = PracticeStore(store.db_path)
    with practice.connect() as conn:
        ids = {
            row["question_id"]: row["id"]
            for row in conn.execute("SELECT id, question_id FROM notebook_entries")
        }
    return session["id"], practice, ids


def _review(practice, entry_id, times):
    for number in range(times):
        version = practice.state(entry_id).get("version", 0)
        practice.review(entry_id, f"request-{entry_id}-{number}", version, "good", "4")


def _review_rows(path):
    with PracticeStore(path).connect() as conn:
        return {
            table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1")]
            for table in ("practice_review_state", "practice_review_events")
        }


@pytest.mark.asyncio
async def test_move_chat_keeps_the_review_schedule_and_history(account):
    target = account.create_workspace("Destination")["workspace_id"]
    with workspace_context():
        session_id, practice, ids = await _quiz(_question("q1"))
        _review(practice, ids["q1"], 3)
        before = _review_rows(practice.db_path)

        move_chat(session_id, target)

        left = _review_rows(practice.db_path)
    with workspace_context(target):
        after = _review_rows(get_path_service().get_chat_history_db())

    assert before["practice_review_state"][0]["review_count"] == 3
    assert after == before
    assert left == {"practice_review_state": [], "practice_review_events": []}


@pytest.mark.asyncio
async def test_move_keeps_the_state_of_cards_never_reviewed(account):
    target = account.create_workspace("Destination")["workspace_id"]
    with workspace_context():
        _, practice, ids = await _quiz(
            _question("missed"), _question("edited"), _question("right", is_correct=True)
        )
        with practice.connect() as conn:
            conn.execute(
                "UPDATE notebook_entries SET question='Reworded' WHERE id=?", (ids["edited"],)
            )
        before = _review_rows(practice.db_path)

    migrate_data("", target, ["chat"])

    with workspace_context(target):
        after = _review_rows(get_path_service().get_chat_history_db())
    assert [row["entry_id"] for row in before["practice_review_state"]] == sorted(
        [ids["missed"], ids["edited"]]
    )
    assert after == before


@pytest.mark.asyncio
async def test_interrupted_move_can_be_retried_without_doubling_reviews(account):
    target = account.create_workspace("Destination")["workspace_id"]
    with workspace_context(target):
        blocked = PracticeStore(get_sqlite_session_store().db_path)
    with blocked.connect() as conn:
        conn.execute(
            "CREATE TRIGGER interrupt BEFORE INSERT ON practice_review_events "
            "BEGIN SELECT RAISE(ABORT, 'interrupted'); END"
        )
    with workspace_context():
        session_id, practice, ids = await _quiz(_question("q1"))
        _review(practice, ids["q1"], 3)
        before = _review_rows(practice.db_path)

    with pytest.raises(WorkspaceError):
        migrate_data("", target, ["chat"])
    assert _review_rows(practice.db_path) == before

    with blocked.connect() as conn:
        conn.execute("DROP TRIGGER interrupt")
    migrate_data("", target, ["chat"])
    transfer_sessions(practice.db_path, blocked.db_path, [session_id], target)

    assert _review_rows(blocked.db_path) == before


@pytest.mark.asyncio
async def test_preview_reads_a_database_from_before_review_tables(account):
    target = account.create_workspace("Destination")["workspace_id"]
    with workspace_context(target):
        destination = get_sqlite_session_store().db_path
    with workspace_context():
        session_id, practice, _ = await _quiz(_question("q1"))
    with closing(sqlite3.connect(practice.db_path)) as conn, conn:
        triggers = conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
        for (name,) in triggers:
            conn.execute(f'DROP TRIGGER "{name}"')
        conn.execute("DROP TABLE practice_review_state")
        conn.execute("DROP TABLE practice_review_events")

    assert session_conflicts(practice.db_path, destination, [session_id]) == []

"""One saved outline runs one research at a time, whichever device asks.

The rule lives in the transaction that admits a turn, so these tests use
separate stores (separate connections) rather than any shared in-process lock.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from threading import Barrier
from types import SimpleNamespace

from pydantic import ValidationError
import pytest

from deeptutor.core.turn_request import TurnRequest
from deeptutor.services.session.protocol import (
    HIDDEN_SUBMISSION_PREFIX,
    ActiveTurnConflict,
    ResearchAttempt,
    ResearchOutlineActive,
    ResearchOutlineRejected,
    SubmissionNotFound,
)
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from tests.app.test_turn_application_service import _service
from tests.app.test_turn_application_service import submission_service as submission_service

DIGEST = f"{HIDDEN_SUBMISSION_PREFIX}digest"


@pytest.fixture
def store(tmp_path):
    return SQLiteSessionStore(tmp_path / "chat.db")


async def _outline(store, session_id: str | None = None) -> tuple[str, int]:
    session_id = session_id or (await store.create_session())["id"]
    return session_id, await store.add_message(session_id, "assistant", "Outline")


async def _begin(store, session_id, outline, submission_id, restart_of="") -> dict:
    await store.reserve_submission(submission_id, DIGEST, session_id)
    return await store.begin_turn(
        session_id,
        "deep_research",
        submission_id=submission_id,
        research_attempt=ResearchAttempt(outline, restart_of),
    )


async def _end(store, turn_id: str, status: str = "completed", failure_code: str = "") -> None:
    assert await store.transition_turn(turn_id, status, failure_code=failure_code)


def _payload(session_id: str, outline: int, submission_id: str, **fields) -> dict:
    return {
        "session_id": session_id,
        "content": "Confirmed outline",
        "capability": "deep_research",
        "config": {
            "mode": "report",
            "depth": "quick",
            "confirmed_outline": [{"title": "Topic"}],
        },
        "client_submission_id": submission_id,
        "persist_user_message": False,
        "research_outline_message_id": outline,
        **fields,
    }


@pytest.mark.asyncio
async def test_second_attempt_is_told_which_run_is_active(store):
    session_id, outline = await _outline(store)
    turn = await _begin(store, session_id, outline, "run-1")
    other_device = SQLiteSessionStore(store.db_path)

    with pytest.raises(ResearchOutlineActive) as refused:
        await _begin(other_device, session_id, outline, "run-2", restart_of="run-1")

    assert refused.value.blocking_submission_id == "run-1"
    assert refused.value.turn_id == turn["id"]
    assert (await store.get_turn(turn["id"]))["status"] == "running"
    # The refused ID never became an attempt and can still be withdrawn.
    assert [row["submission_id"] for row in await store.outline_attempts(session_id, outline)] == [
        "run-1"
    ]
    assert (await store.retire_submission(session_id, "run-2"))["state"] == "retired"


def test_devices_racing_to_start_or_restart_admit_exactly_one(tmp_path):
    path = tmp_path / "chat.db"
    stores = [SQLiteSessionStore(path) for _ in range(3)]
    session_id = stores[0]._create_session_sync()["id"]
    outline = asyncio.run(stores[0].add_message(session_id, "assistant", "Outline"))
    latest = ""
    with ThreadPoolExecutor(max_workers=3) as pool:
        for attempt in range(10):
            barrier = Barrier(3, timeout=10)

            def start(index, restart_of=latest, attempt=attempt, barrier=barrier):
                submission_id = f"run-{attempt}-{index}"
                stores[index]._reserve_submission_sync(submission_id, DIGEST, session_id)
                barrier.wait()
                try:
                    turn = stores[index]._begin_turn_sync(
                        session_id,
                        submission_id=submission_id,
                        research_attempt=ResearchAttempt(outline, restart_of),
                    )
                except ResearchOutlineActive as refused:
                    return None, refused.blocking_submission_id
                return submission_id, turn["id"]

            results = [future.result(30) for future in [pool.submit(start, i) for i in range(3)]]
            winners = [row for row in results if row[0] is not None]
            assert len(winners) == 1
            latest, turn_id = winners[0]
            assert {row[1] for row in results if row[0] is None} == {latest}
            stores[0]._transition_turn_sync(turn_id, "completed")
    assert len(stores[1]._outline_attempts_sync(session_id, outline)) == 10


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
async def test_restart_must_name_the_latest_finished_attempt(store, status):
    session_id, outline = await _outline(store)
    first = await _begin(store, session_id, outline, "run-1")
    await _end(store, first["id"], status)

    # A late first request, or a tab that does not know about run-1.
    with pytest.raises(ResearchOutlineRejected) as refused:
        await _begin(store, session_id, outline, "late")
    assert refused.value.rejection_reason == "research_outline_restart_required"
    assert refused.value.blocking_submission_id == "run-1"

    second = await _begin(store, session_id, outline, "run-2", restart_of="run-1")
    await _end(store, second["id"], status)

    # Two tabs chose to replace run-1. The one that arrives late does not run.
    with pytest.raises(ResearchOutlineRejected) as stale:
        await _begin(store, session_id, outline, "run-3", restart_of="run-1")
    assert stale.value.rejection_reason == "research_outline_restart_required"
    assert stale.value.blocking_submission_id == "run-2"
    assert await store.get_active_turn(session_id) is None


@pytest.mark.asyncio
async def test_restart_of_an_attempt_that_never_ran_is_refused(store):
    session_id, outline = await _outline(store)
    await store.retire_submission(session_id, "run-1")

    with pytest.raises(ResearchOutlineRejected) as refused:
        await _begin(store, session_id, outline, "run-2", restart_of="run-1")

    assert refused.value.blocking_submission_id == ""
    assert await store.outline_attempts(session_id, outline) == []


@pytest.mark.asyncio
async def test_giving_up_frees_an_unadmitted_request_but_not_a_lost_worker(store):
    """The two uncertain cases differ: only one can be settled by the server."""
    session_id, unadmitted = await _outline(store)
    _, lost = await _outline(store, session_id)

    # Reserved, no turn: retiring it is proof that it cannot start.
    await store.reserve_submission("waiting", DIGEST, session_id)
    assert (await store.retire_submission(session_id, "waiting"))["state"] == "retired"
    fresh = await _begin(store, session_id, unadmitted, "fresh")
    with pytest.raises(RuntimeError, match="withdrawn"):
        await _begin(store, session_id, unadmitted, "waiting")
    await _end(store, fresh["id"])

    # Admitted, worker lost: retiring changes nothing, and nothing unlocks it.
    turn = await _begin(store, session_id, lost, "lost-run")
    await _end(store, turn["id"], "failed", "worker_lost")
    result = await store.retire_submission(session_id, "lost-run")
    assert (result["state"], result["execution_ended"]) == ("bound", False)
    for submission_id, restart_of in (("again", ""), ("explicit", "lost-run")):
        with pytest.raises(ResearchOutlineRejected) as refused:
            await _begin(store, session_id, lost, submission_id, restart_of)
        assert refused.value.rejection_reason == "research_outline_unconfirmed"
        assert refused.value.blocking_submission_id == "lost-run"
        assert refused.value.turn_id == turn["id"]
    assert await store.get_active_turn(session_id) is None


def test_there_is_no_request_field_that_overrides_a_lost_worker():
    with pytest.raises(ValidationError):
        TurnRequest.model_validate(
            _payload("session", 1, "run-2", research_abandon_unconfirmed=True)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_code", ["", "worker_lost"])
async def test_deleting_the_turn_keeps_its_place_and_what_is_known_about_its_end(
    store, failure_code
):
    session_id, outline = await _outline(store)
    turn = await _begin(store, session_id, outline, "run-1")
    answer = await store.add_message(session_id, "assistant", "Report")
    await store.link_turn_message(turn["id"], answer)
    await _end(store, turn["id"], "failed", failure_code)
    assert (await store.delete_turn_by_message(session_id, answer))["deleted"]
    assert await store.get_turn(turn["id"]) is None

    reopened = SQLiteSessionStore(store.db_path)
    ended = failure_code != "worker_lost"
    assert await reopened.outline_attempts(session_id, outline) == [
        {
            "submission_id": "run-1",
            "state": "turn_deleted",
            "turn": None,
            "execution_ended": ended,
        }
    ]
    with pytest.raises(RuntimeError, match="already ran"):
        await _begin(reopened, session_id, outline, "run-1")
    with pytest.raises(ResearchOutlineRejected) as late:
        await _begin(reopened, session_id, outline, "late")
    assert late.value.blocking_submission_id == "run-1"
    if ended:
        await _begin(reopened, session_id, outline, "run-2", restart_of="run-1")
        attempts = await reopened.outline_attempts(session_id, outline)
        assert [row["submission_id"] for row in attempts] == ["run-2", "run-1"]
    else:
        with pytest.raises(ResearchOutlineRejected) as locked:
            await _begin(reopened, session_id, outline, "run-2", restart_of="run-1")
        assert locked.value.rejection_reason == "research_outline_unconfirmed"


@pytest.mark.asyncio
async def test_ordinary_turn_is_never_reported_as_research(store):
    session_id, outline = await _outline(store)
    chat = await store.begin_turn(session_id, "chat")
    # Another research request is only reserved. It is not running either.
    await store.reserve_submission("reserved", DIGEST, session_id)

    with pytest.raises(ActiveTurnConflict) as refused:
        await _begin(store, session_id, outline, "run-1")

    assert not isinstance(refused.value, ResearchOutlineActive)
    assert refused.value.rejection_reason == "active_turn_conflict"
    assert (refused.value.turn_id, refused.value.blocking_submission_id) == (chat["id"], "")
    assert await store.outline_attempts(session_id, outline) == []


@pytest.mark.asyncio
async def test_outline_must_be_an_answer_in_this_conversation(store):
    session_id, _ = await _outline(store)
    _, foreign = await _outline(store)
    question = await store.add_message(session_id, "user", "Question")
    for index, outline in enumerate((foreign, question, 999_999)):
        with pytest.raises(RuntimeError, match="outline was not found"):
            await _begin(store, session_id, outline, f"run-{index}")
    assert await store.get_active_turn(session_id) is None


@pytest.mark.asyncio
async def test_outlines_conversations_and_accounts_are_independent(store, tmp_path):
    session_id, first = await _outline(store)
    _, second = await _outline(store, session_id)
    turn = await _begin(store, session_id, first, "run-1")
    await _end(store, turn["id"])
    # Another outline has no history of its own yet.
    await _begin(store, session_id, second, "run-2")

    other_session, _ = await _outline(store)
    assert await store.outline_attempts(other_session, first) == []
    moved, _ = await _outline(store)
    await store.update_session_preferences(moved, {"workspace_id": "ws_other"})
    with pytest.raises(SubmissionNotFound):
        await store.outline_attempts(moved, first)
    account_b = SQLiteSessionStore(tmp_path / "other-account.db")
    with pytest.raises(SubmissionNotFound):
        await account_b.outline_attempts(session_id, first)


@pytest.mark.asyncio
async def test_request_without_an_outline_id_keeps_the_old_behaviour(store):
    """An older client is not guarded, and must not be reported as if it were."""
    session_id, outline = await _outline(store)
    for submission_id in ("old-1", "old-2"):
        await store.reserve_submission(submission_id, DIGEST, session_id)
        turn = await store.begin_turn(session_id, submission_id=submission_id)
        await _end(store, turn["id"])
    assert await store.outline_attempts(session_id, outline) == []


@pytest.mark.asyncio
async def test_database_from_before_the_outline_columns_stays_readable(tmp_path):
    path = tmp_path / "chat.db"
    old = SQLiteSessionStore(path)
    session_id, outline = await _outline(old)
    await old.reserve_submission("before", DIGEST, session_id)
    turn = await old.begin_turn(session_id, submission_id="before")
    await _end(old, turn["id"])
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP INDEX idx_turn_submissions_outline")
        for name in ("outline_message_id", "outline_generation"):
            conn.execute(f"ALTER TABLE turn_submissions DROP COLUMN {name}")

    for _ in range(2):  # The upgrade can run again.
        store = SQLiteSessionStore(path)
        status = await store.submission_status(session_id, "before")
        assert (status["state"], status["turn"]["id"]) == ("bound", turn["id"])
        assert await store.outline_attempts(session_id, outline) == []
    await _begin(store, session_id, outline, "after")


@pytest.mark.asyncio
async def test_service_names_the_running_research_despite_the_execution_lease(
    submission_service, monkeypatch
):
    """The lease refuses the second start before the store sees the outline."""
    service, store, coordinator, registry, calls = submission_service
    session_id, outline = await _outline(store)
    finish = asyncio.Event()

    class ParkedOrchestrator:
        async def handle(self, context):
            calls["count"] += 1
            await finish.wait()
            return
            yield

    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", ParkedOrchestrator)
    other, other_registry = _service(SQLiteSessionStore(store.db_path), coordinator, "worker-b")
    try:
        _, turn = await service.start_turn(_payload(session_id, outline, "run-1"))
        with pytest.raises(ResearchOutlineActive) as refused:
            await other.start_turn(_payload(session_id, outline, "run-2"))
        assert refused.value.blocking_submission_id == "run-1"
        assert refused.value.turn_id == turn["id"]
        assert (await store.get_turn(turn["id"]))["status"] == "running"
        attempts = await other.outline_attempts(session_id, outline)
        assert [row["submission_id"] for row in attempts] == ["run-1"]
    finally:
        finish.set()
        await registry.close(drain_timeout_seconds=3)
        await other_registry.close()


@pytest.mark.asyncio
async def test_recovered_crash_locks_the_outline_instead_of_rerunning_it(submission_service):
    """Existing recovery may mark the row; that is not proof the worker stopped."""
    service, store, _, _, calls = submission_service
    session_id, outline = await _outline(store)
    # No lease and no process identity: recovery treats the owner as lost.
    lost = await _begin(store, session_id, outline, "run-1")

    for submission_id, extra in (("late", {}), ("explicit", {"research_restart_of": "run-1"})):
        with pytest.raises(ResearchOutlineRejected) as refused:
            await service.start_turn(_payload(session_id, outline, submission_id, **extra))
        assert refused.value.rejection_reason == "research_outline_unconfirmed"

    row = await store.get_turn(lost["id"])
    assert (row["status"], row["failure_code"]) == ("failed", "worker_lost")
    assert calls["count"] == 0


@pytest.mark.asyncio
async def test_store_without_the_guard_refuses_rather_than_pretends(
    submission_service, monkeypatch
):
    from deeptutor.api.routers import sessions
    from deeptutor.services.session.pocketbase_store import PocketBaseSessionStore

    service, store, _, _, calls = submission_service
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    assert (await sessions.session_store_capabilities()).research_outline_guard
    assert not hasattr(PocketBaseSessionStore, "outline_attempts")

    unsupported = SimpleNamespace()
    monkeypatch.setattr(sessions, "get_session_store", lambda: unsupported)
    monkeypatch.setattr(service, "_resolve", lambda: (unsupported, None))
    assert not (await sessions.session_store_capabilities()).research_outline_guard
    with pytest.raises(ResearchOutlineRejected) as refused:
        await service.start_turn(_payload("session", 1, "run-1"))
    assert refused.value.rejection_reason == "research_outline_unsupported"
    assert calls["count"] == 0


@pytest.mark.asyncio
async def test_route_lists_attempts_newest_first(submission_service, monkeypatch):
    from deeptutor.api.routers import sessions

    service, store, _, _, _ = submission_service
    monkeypatch.setattr(sessions, "_turn_application_service", lambda: service)
    session_id, outline = await _outline(store)
    first = await _begin(store, session_id, outline, "run-1")
    await _end(store, first["id"], "failed", "provider_error")
    await _begin(store, session_id, outline, "run-2", restart_of="run-1")

    body = await sessions.outline_attempts(session_id, outline)

    assert [(row.submission_id, row.turn.status, row.execution_ended) for row in body.attempts] == [
        ("run-2", "running", False),
        ("run-1", "failed", True),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"persist_user_message": True},
        {"client_submission_id": None},
        {"session_id": None},
        {"regenerate": True},
        {"capability": "chat"},
        {"research_restart_of": "run-1"},
        {"research_outline_message_id": -1},
        {"research_outline_message_id": None, "research_restart_of": "run-0"},
    ],
)
def test_only_a_hidden_research_request_can_claim_an_outline(change):
    assert TurnRequest.model_validate(_payload("session", 1, "run-1"))
    with pytest.raises(ValidationError):
        TurnRequest.model_validate({**_payload("session", 1, "run-1"), **change})

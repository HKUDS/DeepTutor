"""A confirmed research outline starts a turn without writing a user row.

Losing its receipt must never let it run twice, and "not found" must never read
as "never started".
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from threading import Barrier
from types import SimpleNamespace

import pytest

from deeptutor.services.session.protocol import (
    HIDDEN_SUBMISSION_PREFIX,
    ActiveTurnConflict,
    SubmissionNotFound,
)
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from tests.app.test_turn_application_service import _service
from tests.app.test_turn_application_service import submission_service as submission_service

DIGEST = f"{HIDDEN_SUBMISSION_PREFIX}digest"


def _payload(session_id: str, submission_id: str = "outline-1", **fields) -> dict:
    return {
        "session_id": session_id,
        "content": "Confirmed outline",
        "client_submission_id": submission_id,
        "persist_user_message": False,
        **fields,
    }


def _rows(store: SQLiteSessionStore) -> list[str]:
    with closing(sqlite3.connect(store.db_path)) as conn:
        return list(conn.iterdump())


async def _drain(service, turn_id: str) -> None:
    async for _event in service.subscribe_turn(turn_id):
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_same_id_returns_the_original_turn_even_after_a_failure(submission_service, fails):
    service, store, coordinator, _, calls = submission_service
    session = await store.create_session()
    calls["fail"] = fails
    _, turn = await service.start_turn(_payload(session["id"]))
    await _drain(service, turn["id"])
    calls["fail"] = False

    # A refreshed page can reach another worker.
    other, _ = _service(SQLiteSessionStore(store.db_path), coordinator, "worker-b")
    _, replay = await other.start_turn(_payload(session["id"]))

    assert replay["id"] == turn["id"]
    assert calls["count"] == 1
    status = await other.submission_status(session["id"], "outline-1")
    assert status["state"] == "bound"
    assert status["turn"]["id"] == turn["id"]
    assert status["turn"]["status"] == ("failed" if fails else "completed")
    assert not [row for row in await store.get_messages(session["id"]) if row["role"] == "user"]


@pytest.mark.asyncio
async def test_cancelled_run_is_not_started_again_by_the_store(tmp_path):
    store = SQLiteSessionStore(tmp_path / "chat.db")
    session = await store.create_session()
    await store.reserve_submission("outline-1", DIGEST, session["id"])
    turn = await store.begin_turn(session["id"], submission_id="outline-1")
    await store.update_turn_status(turn["id"], "cancelled")

    replay = await store.begin_turn(session["id"], submission_id="outline-1")

    assert replay["id"] == turn["id"]
    assert replay["status"] == "cancelled"


@pytest.mark.asyncio
async def test_concurrent_sends_of_one_id_run_once(submission_service):
    service, store, coordinator, _, calls = submission_service
    session = await store.create_session()
    other, _ = _service(SQLiteSessionStore(store.db_path), coordinator, "worker-b")

    results = await asyncio.wait_for(
        asyncio.gather(
            *(owner.start_turn(_payload(session["id"])) for owner in (service, other, service))
        ),
        10,
    )

    assert len({turn["id"] for _, turn in results}) == 1
    await _drain(service, results[0][1]["id"])
    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_status_query_writes_nothing(submission_service):
    service, store, _, _, calls = submission_service
    session = await store.create_session()
    await store.reserve_submission("reserved", DIGEST, session["id"])
    before = _rows(store)

    unknown = await service.submission_status(session["id"], "never-seen")
    reserved = await service.submission_status(session["id"], "reserved")

    assert unknown == {"state": "unknown", "turn": None, "execution_ended": None}
    assert reserved == {"state": "reserved", "turn": None, "execution_ended": None}
    assert _rows(store) == before
    assert calls["count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("reserved", [False, True])
async def test_retired_id_refuses_its_late_request(submission_service, reserved):
    service, store, _, _, calls = submission_service
    session = await store.create_session()
    payload = _payload(session["id"])
    if reserved:
        await store.reserve_submission(
            "outline-1", service._submission_digest(payload), session["id"]
        )

    first = await service.retire_submission(session["id"], "outline-1")
    again = await service.retire_submission(session["id"], "outline-1")

    assert first == again == {"state": "retired", "turn": None, "execution_ended": None}
    with pytest.raises(RuntimeError, match="withdrawn"):
        await service.start_turn(payload)
    assert calls["count"] == 0
    assert await store.get_active_turn(session["id"]) is None


@pytest.mark.asyncio
async def test_retire_between_reservation_and_admission_wins(submission_service, monkeypatch):
    service, store, coordinator, _, calls = submission_service
    session = await store.create_session()
    begin_turn = store.begin_turn
    leased = []

    async def retired_first(*args, **kwargs):
        leased.append(kwargs["turn_id"])
        await service.retire_submission(session["id"], "outline-1")
        return await begin_turn(*args, **kwargs)

    monkeypatch.setattr(store, "begin_turn", retired_first)
    with pytest.raises(RuntimeError, match="withdrawn"):
        await service.start_turn(_payload(session["id"]))

    assert calls["count"] == 0
    assert await coordinator.get_lease(leased[0]) is None
    assert (await service.submission_status(session["id"], "outline-1"))["state"] == "retired"


@pytest.mark.asyncio
async def test_retire_returns_a_running_turn_without_stopping_it(tmp_path):
    store = SQLiteSessionStore(tmp_path / "chat.db")
    session = await store.create_session()
    await store.reserve_submission("outline-1", DIGEST, session["id"])
    turn = await store.begin_turn(session["id"], submission_id="outline-1")

    result = await store.retire_submission(session["id"], "outline-1")

    assert result["state"] == "bound"
    assert result["turn"]["id"] == turn["id"]
    assert (await store.get_turn(turn["id"]))["status"] == "running"
    # The ID is not fenced either: its transport retry still reconnects.
    assert (await store.begin_turn(session["id"], submission_id="outline-1"))["id"] == turn["id"]


def test_racing_retire_and_admission_agree_on_one_outcome(tmp_path):
    path = tmp_path / "chat.db"
    owner, reader = SQLiteSessionStore(path), SQLiteSessionStore(path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for attempt in range(20):
            session_id = owner._create_session_sync()["id"]
            submission_id = f"outline-{attempt}"
            owner._reserve_submission_sync(submission_id, DIGEST, session_id)
            barrier = Barrier(2, timeout=10)

            def admit():
                barrier.wait()
                try:
                    return owner._begin_turn_sync(session_id, submission_id=submission_id)["id"]
                except RuntimeError:
                    return None

            def retire():
                barrier.wait()
                return reader._retire_submission_sync(session_id, submission_id)

            admitted, retired = pool.submit(admit), pool.submit(retire)
            turn_id, result = admitted.result(30), retired.result(30)

            assert result["state"] == ("retired" if turn_id is None else "bound")
            assert (result["turn"] or {}).get("id") == turn_id
            assert reader._submission_status_sync(session_id, submission_id) == result


@pytest.mark.asyncio
async def test_two_lost_attempts_are_both_fenced_before_a_new_one_runs_once(submission_service):
    service, store, _, _, calls = submission_service
    session = await store.create_session()
    for old in ("outline-1", "outline-2"):
        assert (await service.retire_submission(session["id"], old))["state"] == "retired"

    _, turn = await service.start_turn(_payload(session["id"], "outline-3"))
    await _drain(service, turn["id"])
    for old in ("outline-1", "outline-2"):
        with pytest.raises(RuntimeError, match="withdrawn"):
            await service.start_turn(_payload(session["id"], old))

    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_deleting_the_turn_does_not_make_the_request_look_unstarted(submission_service):
    service, store, _, _, calls = submission_service
    session = await store.create_session()
    _, turn = await service.start_turn(_payload(session["id"]))
    await _drain(service, turn["id"])
    answer = await store.get_last_message(session["id"], role="assistant")
    assert (await store.delete_turn_by_message(session["id"], answer["id"]))["deleted"]
    assert await store.get_turn(turn["id"]) is None

    expected = {"state": "turn_deleted", "turn": None, "execution_ended": True}
    assert await service.submission_status(session["id"], "outline-1") == expected
    assert await service.retire_submission(session["id"], "outline-1") == expected
    with pytest.raises(RuntimeError, match="already ran"):
        await service.start_turn(_payload(session["id"]))
    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_refusal_after_admission_still_finds_the_running_turn(
    submission_service, monkeypatch
):
    service, store, _, _, calls = submission_service
    session = await store.create_session()
    update = store.update_session_preferences

    async def fail_after_admission(session_id, preferences):
        if "workspace_dependencies" in preferences:
            raise RuntimeError("database is busy")
        return await update(session_id, preferences)

    monkeypatch.setattr(store, "update_session_preferences", fail_after_admission)
    with pytest.raises(RuntimeError, match="busy"):
        await service.start_turn(_payload(session["id"]))

    result = await service.retire_submission(session["id"], "outline-1")
    assert result["state"] == "bound"
    await _drain(service, result["turn"]["id"])
    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_busy_conversation_reports_the_other_turn_and_leaves_the_id_retirable(tmp_path):
    store = SQLiteSessionStore(tmp_path / "chat.db")
    session = await store.create_session()
    chat = await store.begin_turn(session["id"])
    await store.reserve_submission("outline-1", DIGEST, session["id"])

    with pytest.raises(ActiveTurnConflict) as conflict:
        await store.begin_turn(session["id"], submission_id="outline-1")

    assert conflict.value.turn_id == chat["id"]
    assert (await store.retire_submission(session["id"], "outline-1"))["state"] == "retired"
    assert (await store.get_turn(chat["id"]))["status"] == "running"


@pytest.mark.asyncio
async def test_other_conversations_workspaces_and_accounts_cannot_see_or_fence_an_id(tmp_path):
    store = SQLiteSessionStore(tmp_path / "chat.db")
    session = await store.create_session()
    other = await store.create_session()
    trashed = await store.create_session()
    await store.reserve_submission("outline-1", DIGEST, session["id"])
    await store.reserve_submission("visible", "plain-digest", session["id"])
    await store.soft_delete_session(trashed["id"])
    before = _rows(store)

    for operation in (store.submission_status, store.retire_submission):
        for session_id, submission_id in (
            (other["id"], "outline-1"),
            (trashed["id"], "outline-1"),
            ("missing", "outline-1"),
            # A visible message has its own recovery and keeps it.
            (session["id"], "visible"),
        ):
            with pytest.raises(SubmissionNotFound):
                await operation(session_id, submission_id)
    # A conversation bound to another workspace is not visible from this one.
    session_row = await store.create_session()
    await store.update_session_preferences(session_row["id"], {"workspace_id": "ws_other"})
    for operation in (store.submission_status, store.retire_submission):
        with pytest.raises(SubmissionNotFound):
            await operation(session_row["id"], "outline-1")
    assert (await store.submission_status(session["id"], "outline-1"))["state"] == "reserved"
    assert [row for row in before if "turn_submissions" in row] == [
        row for row in _rows(store) if "turn_submissions" in row
    ]

    # Each account has its own database, so the same ID stays independent.
    account_b = SQLiteSessionStore(tmp_path / "other-account.db")
    with pytest.raises(SubmissionNotFound):
        await account_b.submission_status(session["id"], "outline-1")


@pytest.mark.asyncio
async def test_a_failed_visible_message_can_still_be_resent(submission_service):
    service, store, _, _, calls = submission_service
    payload = {"content": "Hello", "client_submission_id": "visible"}
    calls["fail"] = True
    session, failed = await service.start_turn(payload)
    await _drain(service, failed["id"])
    calls["fail"] = False

    _, retried = await service.start_turn({**payload, "session_id": session["id"]})
    await _drain(service, retried["id"])

    assert retried["id"] != failed["id"]
    assert calls["count"] == 2


@pytest.mark.asyncio
async def test_routes_report_state_scope_and_unsupported_stores(submission_service, monkeypatch):
    from fastapi import HTTPException

    from deeptutor.api.routers import sessions

    service, store, _, _, calls = submission_service
    session = await store.create_session()
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    monkeypatch.setattr(sessions, "_turn_application_service", lambda: service)
    assert (await sessions.session_store_capabilities()).submission_recovery
    _, turn = await service.start_turn(_payload(session["id"]))
    await _drain(service, turn["id"])

    body = await sessions.submission_status(session["id"], "outline-1")
    assert (body.state, body.turn.id, body.turn.status) == ("bound", turn["id"], "completed")
    assert (await sessions.retire_submission(session["id"], "outline-2")).state == "retired"
    with pytest.raises(HTTPException) as missing:
        await sessions.submission_status("missing", "outline-1")
    assert missing.value.status_code == 404

    # PocketBase has neither operation. The client must keep its marker.
    unsupported = SimpleNamespace()
    monkeypatch.setattr(sessions, "get_session_store", lambda: unsupported)
    monkeypatch.setattr(service, "_resolve", lambda: (unsupported, None))
    assert not (await sessions.session_store_capabilities()).submission_recovery
    for operation in (sessions.submission_status, sessions.retire_submission):
        with pytest.raises(HTTPException) as refused:
            await operation(session["id"], "outline-1")
        assert refused.value.status_code == 501
    assert calls["count"] == 1


def test_pocketbase_does_not_claim_submission_recovery():
    from deeptutor.services.session.pocketbase_store import PocketBaseSessionStore

    assert not hasattr(PocketBaseSessionStore, "submission_status")
    assert not hasattr(PocketBaseSessionStore, "retire_submission")

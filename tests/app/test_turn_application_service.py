from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.app.container import RuntimeRegistry
from deeptutor.app.service import TurnApplicationService
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.runtime.coordination import MemoryCoordinator
from deeptutor.services.session.context_builder import ContextBuilder
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import _TurnExecution


class _FixedStoreProvider:
    def __init__(self, store: SQLiteSessionStore) -> None:
        self.store = store

    def get(self) -> SQLiteSessionStore:
        return self.store


@pytest.mark.asyncio
@pytest.mark.parametrize("after_commit", [False, True])
@pytest.mark.parametrize("cancel_twice", [False, True])
async def test_cancelled_admission_releases_session_for_immediate_resend(
    submission_service, monkeypatch, after_commit, cancel_twice
):
    service, store, coordinator, registry, calls = submission_service
    entered = asyncio.Event()
    release = asyncio.Event()
    begin_turn = store.begin_turn
    owned_turn_ids = []
    session = await store.ensure_session(None)
    payload = {
        "session_id": session["id"],
        "content": "Explain Fourier transforms",
        "client_submission_id": "cancelled-admission",
    }

    async def delayed_begin(*args, **kwargs):
        owned_turn_ids.append(kwargs["turn_id"])
        if after_commit:
            row = await begin_turn(*args, **kwargs)
        entered.set()
        await release.wait()
        return row if after_commit else await begin_turn(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store, "begin_turn", delayed_begin)
        first = asyncio.create_task(service.start_turn(payload))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            first.cancel()
            await asyncio.sleep(0)
            if cancel_twice:
                first.cancel()
                await asyncio.sleep(0)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(first, 3)
        finally:
            release.set()
            await asyncio.gather(first, return_exceptions=True)

    try:
        assert await coordinator.get_lease(owned_turn_ids[0]) is None
        restarted = SQLiteSessionStore(store.db_path)
        assert await restarted.get_active_turn(session["id"]) is None
        cancelled = await restarted.get_turn(owned_turn_ids[0])
        if after_commit:
            assert cancelled["status"] == "cancelled"
        assert calls["count"] == 0

        _, retry = await asyncio.wait_for(service.start_turn(payload), 3)
        events = [event async for event in service.subscribe_turn(retry["id"])]
        assert events[-1]["type"] == "done"
        assert retry["id"] != owned_turn_ids[0]
        assert calls["count"] == 1
        rows = await restarted.get_messages(session["id"])
        assert [row["role"] for row in rows] == ["user", "assistant"]
    finally:
        await registry.get(store).close()


@pytest.mark.asyncio
async def test_history_budget_failure_is_terminal_before_answer_execution(
    submission_service, monkeypatch
):
    from deeptutor.services.session import context_builder
    from deeptutor.services.session.context_builder import HistoryBudgetExceeded

    async def reject_history(self, **kwargs):
        raise HistoryBudgetExceeded(150002, 131072)

    monkeypatch.setattr(context_builder.ContextBuilder, "build", reject_history)
    service, store, _, _, calls = submission_service
    session, turn = await service.start_turn(
        {"content": "Continue", "client_submission_id": "oversized-history"}
    )
    events = [event async for event in service.subscribe_turn(turn["id"])]
    error = next(event for event in events if event["type"] == "error")
    done = next(event for event in events if event["type"] == "done")
    assert error["metadata"]["error_code"] == "history_budget_exceeded"
    assert done["metadata"]["status"] == "failed"
    assert done["metadata"]["retryable"] is False
    assert calls["count"] == 0


@pytest.mark.asyncio
async def test_followup_to_oversized_tool_call_streams_notice_and_finishes(
    submission_service, monkeypatch
):
    from tests.services.session.test_model_history import turn_record

    service, store, _, _, calls = submission_service
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    monkeypatch.setattr("deeptutor.services.session.context_builder.ContextBuilder", ContextBuilder)
    monkeypatch.setattr(
        ContextBuilder, "_summarize", AsyncMock(side_effect=ValueError("unavailable"))
    )
    config = SimpleNamespace(model="gpt-test", binding="openai", context_window=2048)
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: config)
    sid = (await store.create_session())["id"]
    record = turn_record()
    arguments = json.dumps({"query": "lookup material " * 3000})
    record["messages"][1]["tool_calls"][0]["function"]["arguments"] = arguments
    await store.add_message(sid, "user", "Earlier question")
    await store.add_message(sid, "assistant", "Earlier answer", metadata={"model_turn": record})

    _, turn = await service.start_turn({"session_id": sid, "content": "Explain the answer"})
    events = [event async for event in service.subscribe_turn(turn["id"])]

    done = next(event for event in events if event["type"] == "done")
    assert done["metadata"]["status"] == "completed"
    notices = [e for e in events if e["type"] == "progress" and e["source"] == "history_replay"]
    assert len(notices) == 1
    assert notices[0]["content"].strip()
    assert notices[0]["metadata"]["call_id"]
    assert notices[0]["metadata"]["call_state"] == "complete"
    assert "lookup material" not in notices[0]["content"]
    assert calls["count"] == 1


def _service(
    store: SQLiteSessionStore,
    coordinator: MemoryCoordinator,
    worker_id: str,
) -> tuple[TurnApplicationService, RuntimeRegistry]:
    registry = RuntimeRegistry(coordinator, worker_id)
    return (
        TurnApplicationService(_FixedStoreProvider(store), registry, coordinator),
        registry,
    )


@pytest.fixture
def submission_service(monkeypatch, tmp_path):
    from deeptutor.services.path_service import PathService
    from deeptutor.services.session.turns.title_service import SessionTitleService

    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setattr(PathService, "_instance", PathService(workspace_root=tmp_path / "data"))
    calls = {"count": 0, "fail": False}

    class Builder:
        def __init__(self, *args, **kwargs):
            pass

        async def build(self, **kwargs):
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class Orchestrator:
        async def handle(self, context):
            calls["count"] += 1
            calls["context"] = context
            calls["knowledge_bases"] = context.knowledge_bases
            if calls["fail"]:
                from deeptutor.services.llm.exceptions import LLMProviderTransportError

                raise LLMProviderTransportError("controlled upstream failure")
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                content="Recovered answer",
                source="chat",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    async def noop(*args, **kwargs):
        pass

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr("deeptutor.services.session.context_builder.ContextBuilder", Builder)
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", Orchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store", lambda: SimpleNamespace(emit=noop)
    )
    monkeypatch.setattr(SessionTitleService, "_maybe_generate_session_title", noop)
    store = SQLiteSessionStore(tmp_path / "submissions.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, registry = _service(store, coordinator, "worker-a")
    return service, store, coordinator, registry, calls


@pytest.mark.asyncio
async def test_chat_prepares_sources_once_before_writing_each_user_row(
    submission_service, monkeypatch
):
    service, store, _, _, _ = submission_service
    read_sources = store.get_messages_for_sources
    history_sizes = []

    async def observe(session_id):
        rows = await read_sources(session_id)
        history_sizes.append(sum(row["role"] == "user" for row in rows))
        return rows

    ui_read = AsyncMock(wraps=store.get_messages)
    monkeypatch.setattr(store, "get_messages", ui_read)
    monkeypatch.setattr(store, "get_messages_for_sources", observe)
    session, first = await service.start_turn({"content": "First question"})
    first_events = [event async for event in service.subscribe_turn(first["id"])]
    assert any(
        event["type"] == "done" and event["metadata"]["status"] == "completed"
        for event in first_events
    )
    _, second = await service.start_turn(
        {"session_id": session["id"], "content": "Second question"}
    )
    second_events = [event async for event in service.subscribe_turn(second["id"])]
    assert any(
        event["type"] == "done" and event["metadata"]["status"] == "completed"
        for event in second_events
    )
    assert history_sizes == [0, 1]
    ui_read.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("pause_at", ["insert_receipt", "link"])
async def test_stop_during_reply_persistence_keeps_one_linked_reply(
    submission_service, monkeypatch, pause_at
):
    service, store, coordinator, registry, _ = submission_service
    entered = asyncio.Event()
    release = asyncio.Event()
    saved_ids = []
    add_message = store.add_message
    link_turn_message = store.link_turn_message

    async def delayed_add_message(*args, **kwargs):
        message_id = await add_message(*args, **kwargs)
        if kwargs.get("role") == "assistant":
            saved_ids.append(message_id)
            if pause_at == "insert_receipt" and len(saved_ids) == 1:
                entered.set()
                await release.wait()
        return message_id

    async def delayed_link(*args, **kwargs):
        if pause_at == "link" and not entered.is_set():
            entered.set()
            await release.wait()
        return await link_turn_message(*args, **kwargs)

    monkeypatch.setattr(store, "add_message", delayed_add_message)
    monkeypatch.setattr(store, "link_turn_message", delayed_link)
    session, turn = await service.start_turn({"content": "Explain Fourier transforms"})
    turn_id = turn["id"]
    stopping = None
    try:
        await asyncio.wait_for(entered.wait(), 3)
        task = registry.get(store)._executions[turn_id].task
        stopping = asyncio.create_task(service.cancel_turn_and_wait(turn_id, timeout_seconds=3))
        async with asyncio.timeout(3):
            while not task.cancelling() and not task.done():
                await asyncio.sleep(0.01)
        release.set()
        assert await stopping
        restarted = SQLiteSessionStore(store.db_path)
        persisted = await restarted.get_turn(turn_id)
        assert persisted["status"] == "cancelled"
        assert await coordinator.get_lease(turn_id) is None
        assert saved_ids == [persisted["assistant_message_id"]]
        messages = await restarted.get_messages(session["id"])
        assert [message["role"] for message in messages] == ["user", "assistant"]
        assert messages[-1]["content"] == "Recovered answer"
        events = await restarted.get_events(turn_id)
        assert [event["type"] for event in events][-2:] == ["error", "done"]
        assert events[-1]["metadata"]["status"] == "cancelled"
    finally:
        release.set()
        if stopping is not None:
            await asyncio.gather(stopping, return_exceptions=True)
        await registry.get(store).close()


@pytest.mark.asyncio
async def test_subscriber_waits_for_owned_terminal_envelope_and_replays_after_eviction(tmp_path):
    """A slow subscriber must get the real DONE ids even across cleanup (#1971)."""
    store = SQLiteSessionStore(tmp_path / "turns.db")
    coordinator = MemoryCoordinator()
    service, _ = _service(store, coordinator, "worker")
    session = await store.ensure_session(None)
    lease = await coordinator.acquire_turn("owned-terminal", session["id"], "worker")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        turn_id=lease.turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    await store.transition_turn(
        lease.turn_id, "completed", expected_status="running", fencing_token=lease.fencing_token
    )
    subscription = service.subscribe_turn(lease.turn_id)
    waiting = asyncio.create_task(anext(subscription))
    try:
        await asyncio.sleep(0.15)
        assert not waiting.done(), "live owner has not published the real DONE yet"
        done = await coordinator.publish_event(
            lease.turn_id,
            {
                "type": "done",
                "metadata": {"status": "completed", "assistant_message_id": "answer"},
            },
        )
        await store.append_events(lease.turn_id, [done], fencing_token=lease.fencing_token)
        await coordinator.release_turn(lease)
        await coordinator.acknowledge_expired_turn(lease.turn_id)
        received = await asyncio.wait_for(waiting, 2)
        assert received["metadata"]["assistant_message_id"] == "answer"
        assert not received["metadata"].get("synthesized")
    finally:
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        await subscription.aclose()


@pytest.mark.asyncio
async def test_running_turn_flushes_visible_prefix_without_waiting_for_more_events(
    submission_service,
    monkeypatch,
):
    """A quiet model/tool must not leave already visible work only in RAM (#1971)."""
    service, store, coordinator, registry, _ = submission_service
    streamed = asyncio.Event()
    finish = asyncio.Event()

    class SlowOrchestrator:
        async def handle(self, context):
            yield StreamEvent(type=StreamEventType.CONTENT, content="visible prefix", source="chat")
            streamed.set()
            await finish.wait()
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", SlowOrchestrator)
    _, turn = await service.start_turn({"content": "Hello"})
    try:
        await asyncio.wait_for(streamed.wait(), 3)
        await asyncio.sleep(0.6)
        restarted = SQLiteSessionStore(store.db_path)
        events = await restarted.get_events(turn["id"])
        assert any(e.get("content") == "visible prefix" for e in events)
        assert (await restarted.get_turn(turn["id"]))["status"] == "running"
    finally:
        finish.set()
        [event async for event in service.subscribe_turn(turn["id"])]


@pytest.mark.asyncio
async def test_reconnect_after_done_keeps_the_live_post_turn_title(tmp_path):
    store = SQLiteSessionStore(tmp_path / "turns.db")
    coordinator = MemoryCoordinator()
    service, _ = _service(store, coordinator, "worker")
    session = await store.ensure_session(None)
    lease = await coordinator.acquire_turn("title-tail", session["id"], "worker")
    await store.begin_turn(
        session["id"],
        turn_id=lease.turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    done = await coordinator.publish_event(
        lease.turn_id,
        {
            "type": "done",
            "metadata": {"status": "completed"},
        },
    )
    await store.append_events(lease.turn_id, [done], fencing_token=lease.fencing_token)
    await store.transition_turn(
        lease.turn_id, "completed", expected_status="running", fencing_token=lease.fencing_token
    )
    stream = service.subscribe_turn(lease.turn_id)
    assert (await anext(stream))["type"] == "done"
    waiting = asyncio.create_task(anext(stream))
    try:
        await asyncio.sleep(0.05)
        assert not waiting.done(), "terminal status is not the end of the owned title tail"
        title = await coordinator.publish_event(
            lease.turn_id,
            {
                "type": "session_meta",
                "metadata": {"title": "Cell membrane"},
            },
        )
        await store.append_events(lease.turn_id, [title], fencing_token=lease.fencing_token)
        await coordinator.release_turn(lease)
        await coordinator.acknowledge_expired_turn(lease.turn_id)
        assert (await asyncio.wait_for(waiting, 2))["metadata"]["title"] == "Cell membrane"
    finally:
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        await stream.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("evict", [False, True])
async def test_owner_release_after_live_snapshot_does_not_drop_title(tmp_path, monkeypatch, evict):
    store = SQLiteSessionStore(tmp_path / "turns.db")
    coordinator = MemoryCoordinator()
    service, _ = _service(store, coordinator, "subscriber")
    session = await store.ensure_session(None)
    lease = await coordinator.acquire_turn("title-tail-race", session["id"], "owner")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        turn_id=lease.turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    await store.transition_turn(
        lease.turn_id, "completed", expected_status="running", fencing_token=lease.fencing_token
    )
    done = await coordinator.publish_event(
        lease.turn_id, {"type": "done", "metadata": {"status": "completed"}}
    )
    read_events = coordinator.read_events
    released = False

    async def finish_after_snapshot(turn_id, after_seq=0):
        nonlocal released
        snapshot = await read_events(turn_id, after_seq)
        if not released:
            released = True
            title = await coordinator.publish_event(
                turn_id, {"type": "session_meta", "metadata": {"title": "Cell membrane"}}
            )
            await store.append_events(turn_id, [done, title], fencing_token=lease.fencing_token)
            assert await coordinator.release_turn(lease)
            if evict:
                await coordinator.acknowledge_expired_turn(turn_id)
        return snapshot

    monkeypatch.setattr(coordinator, "read_events", finish_after_snapshot)
    events = [event async for event in service.subscribe_turn(lease.turn_id)]
    assert [(event["seq"], event["type"]) for event in events] == [
        (1, "done"),
        (2, "session_meta"),
    ]
    assert events[-1]["metadata"]["title"] == "Cell membrane"


@pytest.mark.asyncio
async def test_replacement_endpoint_workflow_starts_once_and_branches_admitted_user(
    submission_service,
):
    service, store, _, _, calls = submission_service
    session, original_turn = await service.start_turn(
        {"content": "Original", "client_submission_id": "already-admitted"}
    )
    [event async for event in service.subscribe_turn(original_turn["id"])]
    payload = {
        "content": "Edited",
        "client_submission_id": "branch-edit",
        "session_id": session["id"],
    }
    receipt = await service.replace_submission("already-admitted", payload, start=True)
    assert receipt["status"] == "started"
    [event async for event in service.subscribe_turn(receipt["turn"]["id"])]
    replay = await service.replace_submission("already-admitted", payload, start=True)
    assert replay["turn"]["id"] == receipt["turn"]["id"]
    users = [row for row in await store.get_messages(session["id"]) if row["role"] == "user"]
    assert [row["content"] for row in users] == ["Original", "Edited"]
    assert users[0]["parent_message_id"] == users[1]["parent_message_id"]
    assert calls["count"] == 2


@pytest.mark.asyncio
async def test_edit_admitted_before_user_persistence_waits_for_cancellation(submission_service):
    service, store, _, _, calls = submission_service
    sid = await store.reserve_submission("before-user", "original-digest")
    original = await store.begin_turn(sid, submission_id="before-user")
    receipt = await service.replace_submission(
        "before-user",
        {
            "content": "Edited",
            "client_submission_id": "edit-before-user",
            "session_id": sid,
        },
        start=True,
    )
    assert (await store.get_turn(original["id"]))["status"] in {"cancelled", "failed"}
    [event async for event in service.subscribe_turn(receipt["turn"]["id"])]
    assert calls["count"] == 1
    assert [row["content"] for row in await store.get_messages(sid) if row["role"] == "user"] == [
        "Edited"
    ]


@pytest.mark.asyncio
async def test_reserved_edit_replays_exact_request_after_lost_receipt(submission_service):
    service, store, _, _, calls = submission_service
    payload = {
        "content": "Edited",
        "client_submission_id": "edited",
        "tools": ["reason"],
        "config": {},
        "attachments": [],
    }
    receipt = await service.replace_submission("unsent", payload)
    assert await service.replace_submission("unsent", payload) == receipt
    with pytest.raises(RuntimeError, match="superseded"):
        await service.start_turn({"content": "Original", "client_submission_id": "unsent"})
    session, turn = await service.start_turn({**payload, "session_id": receipt["session_id"]})
    [event async for event in service.subscribe_turn(turn["id"])]
    replay_session, replay_turn = await service.start_turn(payload)
    assert replay_session["id"] == session["id"]
    assert replay_turn["id"] == turn["id"]
    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_lost_first_session_ack_replays_the_same_submission_after_worker_restart(
    submission_service,
):
    service, store, coordinator, _registry, calls = submission_service
    payload = {"content": "Hello", "client_submission_id": "lost-first-ack"}
    first_session, first_turn = await service.start_turn(payload)
    [event async for event in service.subscribe_turn(first_turn["id"])]
    restarted_store = SQLiteSessionStore(store.db_path)
    restarted, _ = _service(restarted_store, coordinator, "worker-b")
    second_session, second_turn = await restarted.start_turn(payload)
    assert second_session["id"] == first_session["id"]
    assert second_turn["id"] == first_turn["id"]
    assert calls["count"] == 1
    assert len(await store.list_sessions()) == 1
    assert [row["role"] for row in await store.get_messages(first_session["id"])] == [
        "user",
        "assistant",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("plan", [False, True])
async def test_failed_first_submission_resends_in_its_original_conversation_without_a_duplicate_user(
    submission_service,
    monkeypatch,
    plan,
):
    async def check_plan(selection):
        return plan

    monkeypatch.setattr(
        "deeptutor.services.session.turns.request_preparer._check_plan_access", check_plan
    )
    service, store, _coordinator, _registry, calls = submission_service
    payload = {"content": "Hello", "client_submission_id": "failed-first-ack"}
    if plan:
        payload["parent_message_id"] = None
    calls["fail"] = True
    first_session, failed_turn = await service.start_turn(payload)
    [event async for event in service.subscribe_turn(failed_turn["id"])]
    original_user = await store.get_last_message(first_session["id"], role="user")
    assert original_user is not None
    calls["fail"] = False
    session, retried_turn = await service.start_turn(payload)
    events = [event async for event in service.subscribe_turn(retried_turn["id"])]
    assert session["id"] == first_session["id"]
    assert retried_turn["id"] != failed_turn["id"]
    rows = await store.get_messages(session["id"])
    assert [row["role"] for row in rows] == ["user", "assistant"]
    assert rows[0]["id"] == original_user["id"]
    assert rows[1]["parent_message_id"] == original_user["id"]
    done = next(event for event in events if event["type"] == "done")
    assert done["metadata"]["user_message_id"] == original_user["id"]
    assert calls["count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("retry", ["regenerate", "resend", "submission"])
@pytest.mark.parametrize("at_root", [True, False])
async def test_retry_keeps_an_unanswered_edit_on_its_branch(
    submission_service, monkeypatch, retry, at_root
):
    service, store, _, registry, calls = submission_service
    monkeypatch.setattr("deeptutor.services.session.context_builder.ContextBuilder", ContextBuilder)
    sid = (await store.create_session())["id"]
    parent = None
    if not at_root:
        await store.add_message(
            sid,
            "user",
            "Plan my revision",
            attachments=[{"id": "plan", "filename": "plan.txt", "extracted_text": "One week"}],
        )
        parent = await store.add_message(sid, "assistant", "Which subject?")
    await store.add_message(
        sid,
        "user",
        "Chemistry",
        attachments=[
            {"id": "chart", "mime_type": "image/png", "url": "/chemistry.png"},
            {"id": "notes", "filename": "notes.txt", "extracted_text": "Study sodium"},
        ],
    )
    old_answer = await store.add_message(sid, "assistant", "Study sodium")
    await store.update_summary(sid, "Chemistry summary", old_answer)

    # The provider fails after the edited question is saved, before any answer.
    payload = {
        "session_id": sid,
        "client_submission_id": "edit",
        "parent_message_id": parent,
        "content": "Algebra",
    }
    calls["fail"] = True
    _, failed = await service.start_turn(payload)
    await registry.close()
    assert (await store.get_turn(failed["id"]))["status"] == "failed"
    question = await store.get_last_message(sid)
    assert question["role"] == "user" and question["content"] == "Algebra"
    assert question["parent_message_id"] == parent

    calls["fail"] = False
    reopened = SQLiteSessionStore(store.db_path)
    worker, _ = _service(reopened, MemoryCoordinator(lease_ttl_seconds=30), "worker-b")
    if retry == "submission":
        _, turn = await worker.start_turn(payload)
    else:
        _, turn = await worker.regenerate_last_turn(
            sid, overrides={"replay_snapshot": retry == "resend"}
        )
    events = [event async for event in worker.subscribe_turn(turn["id"])]
    done = next(event["metadata"] for event in events if event["type"] == "done")
    assert done["status"] == "completed"
    assert done["user_message_id"] == question["id"]
    rows = await reopened.get_messages(sid)
    replies = [row["id"] for row in rows if row["parent_message_id"] == question["id"]]
    assert replies == [done["assistant_message_id"]]
    context = calls["context"]
    assert context.user_message == "Algebra"
    assert context.metadata["conversation_summary"] == ""
    assert [row["content"] for row in context.conversation_history] == (
        [] if at_root else ["Plan my revision", "Which subject?"]
    )
    assert not context.attachments
    assert context.metadata["source_index"] == ({} if at_root else {"at-plan": "One week"})


@pytest.mark.asyncio
async def test_submission_key_cannot_be_reused_for_different_content(submission_service):
    service, store, _coordinator, _registry, calls = submission_service
    payload = {"content": "Hello", "client_submission_id": "same-key"}
    session, turn = await service.start_turn(payload)
    [event async for event in service.subscribe_turn(turn["id"])]
    with pytest.raises(RuntimeError, match="different request"):
        await service.start_turn({**payload, "content": "Changed input"})
    assert len(await store.list_sessions()) == 1
    assert calls["count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_failed", [False, True])
@pytest.mark.parametrize("owner_fails", [False, True])
async def test_concurrent_submission_waits_for_lease_owner_to_record_receipt(
    submission_service, monkeypatch, retry_failed, owner_fails
):
    """A reconnect can reach another worker before begin_turn binds the ID."""
    service, store, coordinator, registry, calls = submission_service
    other_store = SQLiteSessionStore(store.db_path)
    other, other_registry = _service(other_store, coordinator, "worker-b")
    payload = {"content": "Hello", "client_submission_id": "concurrent-first-ack"}
    previous_turn = None
    if retry_failed:
        calls["fail"] = True
        _, previous_turn = await service.start_turn(payload)
        [event async for event in service.subscribe_turn(previous_turn["id"])]
    calls["fail"] = owner_fails

    owner_admitting = asyncio.Event()
    contender_blocked = asyncio.Event()
    release_owner = asyncio.Event()
    begin_turn = store.begin_turn
    acquire_turn = coordinator.acquire_turn

    async def delayed_begin(*args, **kwargs):
        owner_admitting.set()
        await release_owner.wait()
        return await begin_turn(*args, **kwargs)

    async def observed_acquire(turn_id, session_id, owner_id):
        lease = await acquire_turn(turn_id, session_id, owner_id)
        if owner_id == "worker-b" and lease is None:
            contender_blocked.set()
        return lease

    monkeypatch.setattr(store, "begin_turn", delayed_begin)
    monkeypatch.setattr(coordinator, "acquire_turn", observed_acquire)
    first = asyncio.create_task(service.start_turn(payload))
    tasks = [first]
    try:
        await asyncio.wait_for(owner_admitting.wait(), 3)
        second = asyncio.create_task(other.start_turn(payload))
        tasks.append(second)
        await asyncio.wait_for(contender_blocked.wait(), 3)
        release_owner.set()
        (session, turn), (replay_session, replay_turn) = await asyncio.wait_for(
            asyncio.gather(*tasks), 3
        )
        assert replay_session["id"] == session["id"]
        assert replay_turn["id"] == turn["id"]
        if previous_turn is not None:
            assert turn["id"] != previous_turn["id"]
        events = [event async for event in other.subscribe_turn(turn["id"])]
        assert any(event["type"] == "done" for event in events)
        assert calls["count"] == 1 + int(retry_failed)
        assert len(await store.list_sessions()) == 1
        rows = await other_store.get_messages(session["id"])
        expected_roles = ["user"] if owner_fails else ["user", "assistant"]
        assert [row["role"] for row in rows] == expected_roles
        assert rows[0]["metadata"]["client_submission_id"] == payload["client_submission_id"]
    finally:
        release_owner.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await registry.get(store).close()
        await other_registry.get(other_store).close()


@pytest.mark.asyncio
async def test_different_submission_during_admission_still_conflicts(
    submission_service, monkeypatch
):
    service, store, coordinator, registry, calls = submission_service
    other_store = SQLiteSessionStore(store.db_path)
    other, other_registry = _service(other_store, coordinator, "worker-b")
    session = await store.create_session()
    payload = {
        "content": "Hello",
        "session_id": session["id"],
        "client_submission_id": "original-admission",
    }
    owner_admitting = asyncio.Event()
    contender_blocked = asyncio.Event()
    release_owner = asyncio.Event()
    finish = asyncio.Event()
    begin_turn = store.begin_turn
    acquire_turn = coordinator.acquire_turn

    class ParkedOrchestrator:
        async def handle(self, context):
            await finish.wait()
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    async def delayed_begin(*args, **kwargs):
        owner_admitting.set()
        await release_owner.wait()
        return await begin_turn(*args, **kwargs)

    async def observed_acquire(turn_id, session_id, owner_id):
        lease = await acquire_turn(turn_id, session_id, owner_id)
        if owner_id == "worker-b" and lease is None:
            contender_blocked.set()
        return lease

    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", ParkedOrchestrator)
    monkeypatch.setattr(store, "begin_turn", delayed_begin)
    monkeypatch.setattr(coordinator, "acquire_turn", observed_acquire)
    first = asyncio.create_task(service.start_turn(payload))
    tasks = [first]
    try:
        await asyncio.wait_for(owner_admitting.wait(), 3)
        second = asyncio.create_task(
            other.start_turn({**payload, "client_submission_id": "different-admission"})
        )
        tasks.append(second)
        await asyncio.wait_for(contender_blocked.wait(), 3)
        release_owner.set()
        _, turn = await asyncio.wait_for(first, 3)
        with pytest.raises(RuntimeError, match="active or recovering turn"):
            await asyncio.wait_for(second, 3)
        assert await coordinator.get_lease(turn["id"]) is not None
        assert await store.submission_turn("different-admission") is None
        assert calls["count"] == 0
    finally:
        release_owner.set()
        finish.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await registry.get(store).close()
        await other_registry.get(other_store).close()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_submission", [False, True])
async def test_unrecorded_lease_owner_cannot_hold_admission_open_forever(
    submission_service, monkeypatch, with_submission
):
    service, store, coordinator, registry, calls = submission_service
    session = await store.create_session()
    runtime = registry.get(store)
    lease = await coordinator.acquire_turn(
        "unrecorded-owner", f"{runtime._coordination_scope}:{session['id']}", "worker-b"
    )
    assert lease is not None
    payload = {"content": "Hello", "session_id": session["id"]}
    if with_submission:
        payload["client_submission_id"] = "still-admitting"
    monkeypatch.setattr(service, "_SUBMISSION_ADMISSION_WAIT_SECONDS", 0.01)
    try:
        with pytest.raises(RuntimeError, match="active or recovering turn"):
            await asyncio.wait_for(service.start_turn(payload), 1)
        assert await coordinator.get_lease(lease.turn_id) == lease
        assert await store.get_active_turn(session["id"]) is None
        assert await store.submission_turn("still-admitting") is None
        assert calls["count"] == 0
    finally:
        await coordinator.release_turn(lease)
        await runtime.close()


@pytest.mark.asyncio
async def test_cancelling_receipt_wait_preserves_owner_and_later_replay(
    submission_service, monkeypatch
):
    service, store, coordinator, registry, calls = submission_service
    session = await store.create_session()
    runtime = registry.get(store)
    lease = await coordinator.acquire_turn(
        "admitting-owner", f"{runtime._coordination_scope}:{session['id']}", "worker-b"
    )
    assert lease is not None
    payload = {
        "content": "Hello",
        "session_id": session["id"],
        "client_submission_id": "cancelled-waiter",
    }
    waiting = asyncio.Event()
    get_active_turn = store.get_active_turn

    async def observed_active(session_id):
        row = await get_active_turn(session_id)
        waiting.set()
        return row

    monkeypatch.setattr(store, "get_active_turn", observed_active)
    retry = asyncio.create_task(service.start_turn(payload))
    try:
        await asyncio.wait_for(waiting.wait(), 3)
        retry.cancel()
        with pytest.raises(asyncio.CancelledError):
            await retry
        assert await coordinator.get_lease(lease.turn_id) == lease
        turn = await store.begin_turn(
            session["id"],
            submission_id=payload["client_submission_id"],
            turn_id=lease.turn_id,
            owner_id=lease.owner_id,
            fencing_token=lease.fencing_token,
        )
        replay_session, replay_turn = await service.start_turn(payload)
        assert replay_session["id"] == session["id"]
        assert replay_turn["id"] == turn["id"]
        assert calls["count"] == 0
    finally:
        retry.cancel()
        await asyncio.gather(retry, return_exceptions=True)
        await coordinator.release_turn(lease)
        await runtime.close()


@pytest.mark.asyncio
async def test_second_worker_reads_shared_event_tail_without_mutating_turn(tmp_path) -> None:
    db_path = tmp_path / "chat_history.db"
    owner_store = SQLiteSessionStore(db_path)
    subscriber_store = SQLiteSessionStore(db_path)
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    owner_service, owner_registry = _service(owner_store, coordinator, "worker-a")
    subscriber_service, _subscriber_registry = _service(subscriber_store, coordinator, "worker-b")

    session = await owner_store.ensure_session("shared-session")
    owner_runtime = owner_registry.get(owner_store)
    turn_id = "turn-shared-events"
    lease = await coordinator.acquire_turn(
        turn_id,
        f"{owner_runtime._coordination_scope}:{session['id']}",
        "worker-a",
    )
    assert lease is not None
    await owner_store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id="worker-a",
        fencing_token=lease.fencing_token,
    )
    await coordinator.publish_event(
        turn_id,
        {
            "type": "content",
            "content": "from worker a",
            "session_id": session["id"],
        },
    )
    await coordinator.publish_event(
        turn_id,
        {
            "type": "done",
            "content": "",
            "session_id": session["id"],
            "metadata": {"status": "completed"},
        },
    )

    active = await subscriber_service.check_active_turn(session["id"])
    assert active == {
        "turn_id": turn_id,
        "status": "running",
        "owner_id": "worker-a",
    }
    persisted = await subscriber_store.get_turn(turn_id)
    assert persisted is not None and persisted["status"] == "running"

    events = [event async for event in subscriber_service.subscribe_turn(turn_id)]
    assert [(event["seq"], event["type"]) for event in events] == [
        (1, "content"),
        (2, "done"),
    ]

    await owner_store.append_events(turn_id, events, fencing_token=lease.fencing_token)
    await owner_store.transition_turn(
        turn_id,
        "completed",
        expected_status="running",
        fencing_token=lease.fencing_token,
    )
    await coordinator.release_turn(lease)
    del owner_service


@pytest.mark.asyncio
async def test_durable_done_remains_terminal_when_post_turn_metadata_follows(tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    session = await store.ensure_session("post-turn-metadata")
    turn = await store.begin_turn(session["id"], capability="chat")
    await store.append_events(
        turn["id"],
        [
            {
                "type": "done",
                "metadata": {"status": "completed"},
                "session_id": session["id"],
                "turn_id": turn["id"],
            },
            {
                "type": "session_meta",
                "stage": "title",
                "content": "Recovered title",
                "metadata": {"title": "Recovered title"},
                "session_id": session["id"],
                "turn_id": turn["id"],
            },
        ],
    )
    assert await store.update_turn_status(turn["id"], "completed") is True

    events = [event async for event in service.subscribe_turn(turn["id"], after_seq=0)]

    assert [(event["seq"], event["type"]) for event in events] == [
        (1, "done"),
        (2, "session_meta"),
    ]


@pytest.mark.asyncio
async def test_legacy_terminal_row_synthesizes_protocol_valid_done(tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    session = await store.ensure_session("legacy-terminal")
    turn = await store.begin_turn(session["id"], capability="chat")
    assert await store.update_turn_status(turn["id"], "completed") is True

    events = [event async for event in service.subscribe_turn(turn["id"], after_seq=0)]

    assert len(events) == 1
    assert events[0]["type"] == "done"
    assert events[0]["seq"] == 1
    assert isinstance(events[0]["timestamp"], float)
    assert events[0]["metadata"]["synthesized"] is True
    assert [event async for event in service.subscribe_turn(turn["id"], after_seq=1)] == []


@pytest.mark.asyncio
async def test_second_worker_cancel_is_consumed_by_owner_worker(tmp_path) -> None:
    db_path = tmp_path / "chat_history.db"
    owner_store = SQLiteSessionStore(db_path)
    remote_store = SQLiteSessionStore(db_path)
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    _owner_service, owner_registry = _service(owner_store, coordinator, "worker-a")
    remote_service, _remote_registry = _service(remote_store, coordinator, "worker-b")

    session = await owner_store.ensure_session("shared-session")
    owner_runtime = owner_registry.get(owner_store)
    turn_id = "turn-remote-cancel"
    lease = await coordinator.acquire_turn(
        turn_id,
        f"{owner_runtime._coordination_scope}:{session['id']}",
        "worker-a",
    )
    assert lease is not None
    await owner_store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id="worker-a",
        fencing_token=lease.fencing_token,
    )

    execution = _TurnExecution(
        turn_id=turn_id,
        session_id=session["id"],
        capability="chat",
        payload={},
        lease=lease,
    )
    execution.task = asyncio.create_task(asyncio.Event().wait())
    owner_runtime._executions[turn_id] = execution
    execution.coordination_task = asyncio.create_task(
        owner_runtime._coordinate_execution(execution)
    )

    assert await remote_service.cancel_turn(turn_id, command_id="cancel-once") is True
    # A retry of an already accepted command is acknowledged as success so a
    # client that lost the first ACK can safely retire its outbox entry.
    assert await remote_service.cancel_turn(turn_id, command_id="cancel-once") is True
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(execution.task, timeout=1)
    await asyncio.wait_for(execution.coordination_task, timeout=1)

    # Command submission and observation are not allowed to write status; the
    # real owner coroutine performs that transition in its cancellation path.
    persisted = await remote_store.get_turn(turn_id)
    assert persisted is not None and persisted["status"] == "running"
    await owner_store.transition_turn(
        turn_id,
        "cancelled",
        expected_status="running",
        fencing_token=lease.fencing_token,
    )
    await coordinator.release_turn(lease)


@pytest.mark.asyncio
async def test_replacement_availability_matches_configured_store_before_mutation(
    submission_service, monkeypatch
):
    from fastapi import HTTPException

    from deeptutor.api.routers import sessions
    from deeptutor.core.turn_request import TurnRequest

    service, store, _, _, calls = submission_service
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    assert (await sessions.session_store_capabilities()).submission_replacement
    unsupported = SimpleNamespace()
    monkeypatch.setattr(sessions, "get_session_store", lambda: unsupported)
    monkeypatch.setattr(service, "_resolve", lambda: (unsupported, None))
    monkeypatch.setattr(sessions, "_turn_application_service", lambda: service)
    assert not (await sessions.session_store_capabilities()).submission_replacement
    body = sessions.SubmissionReplacementRequest(
        original_submission_id="original",
        request=TurnRequest(content="Edited", client_submission_id="edited"),
    )
    with pytest.raises(HTTPException) as error:
        await sessions.replace_submission(body)
    assert error.value.status_code == 501
    assert calls["count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("interruption", ["append", "cancel", "publish"])
@pytest.mark.parametrize("after_seq", [0, 1, 2, 3, 10])
async def test_interrupted_worker_loss_recovery_replays_failure(
    tmp_path, monkeypatch, interruption, after_seq
):
    from deeptutor.runtime.coordination.recovery import TurnRecoveryService

    store = SQLiteSessionStore(tmp_path / "interrupted.db")
    coordinator = MemoryCoordinator()
    session = await store.ensure_session(None)
    turn = await store.begin_turn(session["id"], capability="chat")
    await store.append_events(turn["id"], [{"type": "content", "content": "Partial answer"}])

    async def interrupt(*args, **kwargs):
        if interruption == "cancel":
            raise asyncio.CancelledError
        raise RuntimeError("Injected recovery interruption")

    with monkeypatch.context() as patch:
        if interruption == "publish":
            patch.setattr(coordinator, "publish_event", interrupt)
        else:
            patch.setattr(store, "transition_turn", interrupt)
        recovery = TurnRecoveryService(coordinator, store)
        if interruption == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await recovery.recover_once()
        else:
            await recovery.recover_once()

    restarted = MemoryCoordinator()
    assert await TurnRecoveryService(restarted, store).recover_once() == int(
        interruption != "publish"
    )
    assert (await store.get_turn(turn["id"]))["status"] == "failed"
    service, _ = _service(store, restarted, "replacement")

    async def collect():
        return [event async for event in service.subscribe_turn(turn["id"], after_seq)]

    events = await asyncio.wait_for(collect(), timeout=2)
    if after_seq >= 2:
        assert [(event["seq"], event["type"]) for event in events] == (
            [(3, "done")] if after_seq == 2 else []
        )
        return
    assert [event["type"] for event in events][-2:] == ["error", "done"]
    assert events[-2]["content"]
    assert events[-2]["metadata"]["turn_terminal"] is True
    for event in events[-2:]:
        assert event["metadata"]["error_code"] == "worker_lost"
        assert event["metadata"]["retryable"] is True
        assert event["turn_id"] == turn["id"]
        assert event["seq"] > after_seq
    assert events[-1]["seq"] == events[-2]["seq"] + 1
    if after_seq == 0:
        assert events[0]["content"] == "Partial answer"


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", [None, [], ["user-picked"]])
async def test_workspace_default_only_fills_an_absent_conversation_choice(
    submission_service, monkeypatch, choice
):
    from unittest.mock import Mock

    from deeptutor.services.workspace import knowledge

    defaults = Mock(return_value=["account:kb:physics"])
    monkeypatch.setattr(knowledge, "inherited_chat_knowledge_bases", defaults)
    service, store, _, _, calls = submission_service
    payload = {"content": "Explain gravity", "client_submission_id": "default-first"}
    if choice is not None:
        payload["knowledge_bases"] = choice
    session, turn = await service.start_turn(payload)
    _ = [event async for event in service.subscribe_turn(turn["id"])]
    expected = ["account:kb:physics"] if choice is None else choice
    assert (await store.get_session(session["id"]))["preferences"]["knowledge_bases"] == expected
    assert calls["knowledge_bases"] == expected
    assert defaults.call_count == (1 if choice is None else 0)
    # An explicit detach persists even if a later producer omits the field.
    _, turn = await service.start_turn(
        {
            "session_id": session["id"],
            "content": "Next",
            "knowledge_bases": [],
            "client_submission_id": "detach",
        }
    )
    _ = [event async for event in service.subscribe_turn(turn["id"])]
    _, turn = await service.start_turn(
        {"session_id": session["id"], "content": "Next again", "client_submission_id": "omitted"}
    )
    _ = [event async for event in service.subscribe_turn(turn["id"])]
    assert (await store.get_session(session["id"]))["preferences"]["knowledge_bases"] == []
    assert defaults.call_count == (1 if choice is None else 0)


@pytest.mark.asyncio
async def test_root_edit_and_implicit_append_use_only_the_new_branch(
    submission_service, monkeypatch
):
    service, store, _, registry, calls = submission_service
    monkeypatch.setattr("deeptutor.services.session.context_builder.ContextBuilder", ContextBuilder)
    monkeypatch.setattr(
        "deeptutor.services.llm.config.get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="fixture",
            context_window=8192,
            max_tokens=512,
        ),
    )
    seen = []
    original = ContextBuilder.build

    async def observe(builder, **kwargs):
        result = await original(builder, **kwargs)
        seen.append(result.model_history)
        return result

    monkeypatch.setattr(ContextBuilder, "build", observe)
    sid = (await store.create_session())["id"]
    await store.add_message(sid, "user", "old branch")
    old = await store.add_message(sid, "assistant", "old answer")
    await store.update_summary(sid, "old summary", old)
    try:
        for request in (
            {"content": "new branch", "parent_message_id": None},
            {"content": "follow-up"},
        ):
            _, turn = await service.start_turn({"session_id": sid, **request})
            events = [event async for event in service.subscribe_turn(turn["id"])]
            assert events[-1]["metadata"]["status"] == "completed"
        assert calls["count"] == 2
        assert seen == [
            [
                {"role": "user", "content": "new branch"},
                {"role": "assistant", "content": "Recovered answer"},
            ]
        ]
        rows = await store.get_messages(sid)
        assert rows[2]["parent_message_id"] is None
        assert rows[4]["parent_message_id"] == rows[3]["id"]
        # Regeneration of a failed question has no previous assistant to
        # replace. Its own user row is the tip, not the entire conversation.
        retry = await store.add_message(sid, "user", "unfinished", parent_message_id=None)
        _, turn = await service.regenerate_last_turn(sid)
        events = [event async for event in service.subscribe_turn(turn["id"])]
        assert events[-1]["metadata"]["status"] == "completed"
        assert seen[-1] == []
        assert (await store.get_last_message(sid))["parent_message_id"] == retry
    finally:
        await registry.get(store).close()


@pytest.mark.asyncio
async def test_subscribe_turn_does_not_poll_store_per_live_event(tmp_path, monkeypatch) -> None:
    store = SQLiteSessionStore(tmp_path / "hotpath.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    if hasattr(service, "_monotonic"):
        monkeypatch.setattr(service, "_monotonic", lambda: 100.0)

    session = await store.ensure_session("hotpath-session")
    turn_id = "turn-hotpath-single"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )

    wait_reached: dict[int, asyncio.Event] = {seq: asyncio.Event() for seq in range(51)}
    real_wait = coordinator.wait_for_events

    async def observed_wait(tid: str, after_seq: int, *, timeout: float = 1.0) -> None:
        if tid == turn_id and after_seq in wait_reached:
            wait_reached[after_seq].set()
        await real_wait(tid, after_seq, timeout=timeout)

    get_turn_calls = 0
    real_get_turn = store.get_turn

    async def counted_get_turn(tid: str):
        nonlocal get_turn_calls
        if tid == turn_id:
            get_turn_calls += 1
        return await real_get_turn(tid)

    monkeypatch.setattr(coordinator, "wait_for_events", observed_wait)
    monkeypatch.setattr(store, "get_turn", counted_get_turn)

    async def consume() -> list[dict]:
        return [event async for event in service.subscribe_turn(turn_id)]

    consumer = asyncio.create_task(consume())
    try:
        published: list[dict] = []
        for idx in range(50):
            await asyncio.wait_for(wait_reached[idx].wait(), timeout=3)
            ev = await coordinator.publish_event(
                turn_id,
                {"type": "content", "content": f"tok-{idx}", "session_id": session["id"]},
            )
            published.append(ev)
        await asyncio.wait_for(wait_reached[50].wait(), timeout=3)
        done = await coordinator.publish_event(
            turn_id,
            {
                "type": "done",
                "content": "",
                "session_id": session["id"],
                "metadata": {"status": "completed"},
            },
        )
        published.append(done)
        await store.append_events(turn_id, published, fencing_token=lease.fencing_token)
        await coordinator.release_turn(lease)

        received = await asyncio.wait_for(consumer, timeout=3)
        assert [event["seq"] for event in received] == list(range(1, 52))
        assert received[-1]["type"] == "done"
        assert get_turn_calls == 1
    finally:
        if not consumer.done():
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)


@pytest.mark.asyncio
async def test_subscribe_turn_multi_subscriber_avoids_store_amplification(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "hotpath_multi.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    if hasattr(service, "_monotonic"):
        monkeypatch.setattr(service, "_monotonic", lambda: 100.0)

    session = await store.ensure_session("hotpath-multi-session")
    turn_id = "turn-hotpath-multi"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )

    subscribers = 3
    wait_counts: dict[int, int] = {seq: 0 for seq in range(31)}
    wait_all_ready: dict[int, asyncio.Event] = {seq: asyncio.Event() for seq in range(31)}
    real_wait = coordinator.wait_for_events

    async def observed_wait(tid: str, after_seq: int, *, timeout: float = 1.0) -> None:
        if tid == turn_id and after_seq in wait_counts:
            wait_counts[after_seq] += 1
            if wait_counts[after_seq] >= subscribers:
                wait_all_ready[after_seq].set()
        await real_wait(tid, after_seq, timeout=timeout)

    get_turn_calls = 0
    real_get_turn = store.get_turn

    async def counted_get_turn(tid: str):
        nonlocal get_turn_calls
        if tid == turn_id:
            get_turn_calls += 1
        return await real_get_turn(tid)

    monkeypatch.setattr(coordinator, "wait_for_events", observed_wait)
    monkeypatch.setattr(store, "get_turn", counted_get_turn)

    async def consume() -> list[dict]:
        return [event async for event in service.subscribe_turn(turn_id)]

    tasks = [asyncio.create_task(consume()) for _ in range(subscribers)]
    try:
        published: list[dict] = []
        for idx in range(30):
            await asyncio.wait_for(wait_all_ready[idx].wait(), timeout=3)
            ev = await coordinator.publish_event(
                turn_id,
                {"type": "content", "content": f"tok-{idx}", "session_id": session["id"]},
            )
            published.append(ev)
        await asyncio.wait_for(wait_all_ready[30].wait(), timeout=3)
        done = await coordinator.publish_event(
            turn_id,
            {
                "type": "done",
                "content": "",
                "session_id": session["id"],
                "metadata": {"status": "completed"},
            },
        )
        published.append(done)
        await store.append_events(turn_id, published, fencing_token=lease.fencing_token)
        await coordinator.release_turn(lease)

        results = await asyncio.wait_for(asyncio.gather(*tasks), timeout=3)
        for received in results:
            assert [event["seq"] for event in received] == list(range(1, 32))
            assert received[-1]["type"] == "done"
        assert get_turn_calls == subscribers
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_subscribe_turn_reconciles_periodically_during_continuous_streaming(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "continuous_reconcile.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    clock = [0.0]
    monkeypatch.setattr(service, "_monotonic", lambda: clock[0])

    session = await store.ensure_session("continuous-reconcile-session")
    turn_id = "turn-continuous-reconcile"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )

    get_turn_calls = 0
    real_get_turn = store.get_turn

    async def counted_get_turn(tid: str):
        nonlocal get_turn_calls
        if tid == turn_id:
            get_turn_calls += 1
        return await real_get_turn(tid)

    real_read_events = coordinator.read_events
    batch_index = 0

    async def continuous_read_events(tid: str, after_seq: int = 0):
        nonlocal batch_index
        if tid == turn_id:
            batch_index += 1
            # Advance fake clock by 1.0s on every non-empty batch so the 2.0s
            # deadline is crossed twice despite continuous streaming.
            clock[0] += 1.0
            if batch_index <= 4:
                await coordinator.publish_event(
                    turn_id,
                    {
                        "type": "content",
                        "content": f"chunk-{batch_index}",
                        "session_id": session["id"],
                    },
                )
            elif batch_index == 5:
                await coordinator.publish_event(
                    turn_id,
                    {
                        "type": "done",
                        "content": "",
                        "session_id": session["id"],
                        "metadata": {"status": "failed"},
                    },
                )
        return await real_read_events(tid, after_seq)

    monkeypatch.setattr(store, "get_turn", counted_get_turn)
    monkeypatch.setattr(coordinator, "read_events", continuous_read_events)

    received = await asyncio.wait_for(
        asyncio.create_task(_collect_turn_events(service, turn_id)),
        timeout=3,
    )
    assert [event["seq"] for event in received] == [1, 2, 3, 4, 5]
    # Initial check (t=0) + due checks at t=2.0 and t=4.0 despite emitted=True.
    assert get_turn_calls == 3


async def _collect_turn_events(service: TurnApplicationService, turn_id: str) -> list[dict]:
    return [event async for event in service.subscribe_turn(turn_id)]


@pytest.mark.asyncio
async def test_subscribe_turn_exits_when_turn_deleted_during_continuous_streaming(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "delete_continuous.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    clock = [0.0]
    monkeypatch.setattr(service, "_monotonic", lambda: clock[0])

    session = await store.ensure_session("delete-continuous-session")
    turn_id = "turn-delete-continuous"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )

    real_read_events = coordinator.read_events
    batch_index = 0

    async def continuous_read_events(tid: str, after_seq: int = 0):
        nonlocal batch_index
        if tid == turn_id:
            batch_index += 1
            if batch_index == 2:
                assert await store.delete_session(session["id"]) is True
                clock[0] = service._LEASED_TURN_RECONCILE_SECONDS + 0.1
            await coordinator.publish_event(
                turn_id,
                {"type": "content", "content": f"chunk-{batch_index}", "session_id": session["id"]},
            )
        return await real_read_events(tid, after_seq)

    monkeypatch.setattr(coordinator, "read_events", continuous_read_events)

    received = await asyncio.wait_for(_collect_turn_events(service, turn_id), timeout=3)
    assert [event["seq"] for event in received] == [1, 2]
    assert await store.get_turn(turn_id) is None
    assert await coordinator.get_lease(turn_id) is not None


@pytest.mark.asyncio
async def test_subscribe_turn_exits_when_turn_deleted_during_idle_lease(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "delete_idle.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    clock = [0.0]
    monkeypatch.setattr(service, "_monotonic", lambda: clock[0])

    session = await store.ensure_session("delete-idle-session")
    turn_id = "turn-delete-idle"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )

    entered_wait = asyncio.Event()
    release_wait = asyncio.Event()

    async def gated_wait(tid: str, after_seq: int, *, timeout: float = 1.0) -> None:
        if tid == turn_id:
            entered_wait.set()
            await release_wait.wait()

    monkeypatch.setattr(coordinator, "wait_for_events", gated_wait)

    consumer = asyncio.create_task(_collect_turn_events(service, turn_id))
    try:
        await asyncio.wait_for(entered_wait.wait(), timeout=3)
        assert await store.delete_session(session["id"]) is True
        clock[0] = service._LEASED_TURN_RECONCILE_SECONDS + 0.1
        release_wait.set()
        received = await asyncio.wait_for(consumer, timeout=3)
        assert received == []
        assert await coordinator.get_lease(turn_id) is not None
    finally:
        release_wait.set()
        if not consumer.done():
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)


@pytest.mark.asyncio
async def test_subscribe_turn_synthesizes_terminal_immediately_when_lease_disappears(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "lease_loss_synth.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    # Freeze clock so any accidental reconciliation throttling would stall.
    monkeypatch.setattr(service, "_monotonic", lambda: 0.0)

    session = await store.ensure_session("lease-loss-synth-session")
    turn_id = "turn-lease-loss-synth"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    first = await coordinator.publish_event(
        turn_id,
        {"type": "content", "content": "partial", "session_id": session["id"]},
    )
    await store.append_events(turn_id, [first], fencing_token=lease.fencing_token)

    waiting_after_first = asyncio.Event()
    real_wait = coordinator.wait_for_events

    async def observed_wait(tid: str, after_seq: int, *, timeout: float = 1.0) -> None:
        if tid == turn_id and after_seq == 1:
            waiting_after_first.set()
        await real_wait(tid, after_seq, timeout=timeout)

    monkeypatch.setattr(coordinator, "wait_for_events", observed_wait)

    consumer = asyncio.create_task(_collect_turn_events(service, turn_id))
    try:
        await asyncio.wait_for(waiting_after_first.wait(), timeout=3)
        # Transition to ordinary failed status (NOT worker_lost, which
        # auto-appends durable terminal events in SQLiteSessionStore).
        transitioned = await store.transition_turn(
            turn_id,
            "failed",
            expected_status="running",
            fencing_token=lease.fencing_token,
            error="upstream crash",
            failure_code="upstream_crash",
            retryable=True,
        )
        assert transitioned is True
        assert [event["seq"] for event in await store.get_events(turn_id)] == [1]

        await coordinator.release_turn(lease)
        received = await asyncio.wait_for(consumer, timeout=3)
        assert [(event["seq"], event["type"]) for event in received] == [
            (1, "content"),
            (2, "error"),
            (3, "done"),
        ]
        assert received[1]["metadata"]["synthesized"] is True
        assert received[1]["metadata"]["turn_terminal"] is True
        assert received[2]["metadata"]["status"] == "failed"
        assert received[2]["metadata"]["synthesized"] is True
        assert received[2]["metadata"]["error_code"] == "upstream_crash"
    finally:
        if not consumer.done():
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)


@pytest.mark.asyncio
async def test_subscribe_turn_does_not_synthesize_while_owned_across_reconcile_deadline(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "owned_terminal_deadline.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    clock = [0.0]
    monkeypatch.setattr(service, "_monotonic", lambda: clock[0])

    session = await store.ensure_session("owned-terminal-deadline-session")
    turn_id = "turn-owned-terminal-deadline"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    await store.transition_turn(
        turn_id,
        "completed",
        expected_status="running",
        fencing_token=lease.fencing_token,
    )

    reconciled_terminal = asyncio.Event()
    real_get_turn = store.get_turn
    get_turn_calls = 0

    async def observed_get_turn(tid: str):
        nonlocal get_turn_calls
        row = await real_get_turn(tid)
        if tid == turn_id:
            get_turn_calls += 1
            if get_turn_calls >= 2:
                reconciled_terminal.set()
        return row

    entered_wait = asyncio.Event()
    release_wait = asyncio.Event()

    async def gated_wait(tid: str, after_seq: int, *, timeout: float = 1.0) -> None:
        if tid == turn_id:
            entered_wait.set()
            await release_wait.wait()

    monkeypatch.setattr(store, "get_turn", observed_get_turn)
    monkeypatch.setattr(coordinator, "wait_for_events", gated_wait)

    stream = service.subscribe_turn(turn_id)
    first_event = asyncio.create_task(anext(stream))
    try:
        await asyncio.wait_for(entered_wait.wait(), timeout=3)
        clock[0] = service._LEASED_TURN_RECONCILE_SECONDS + 0.1
        release_wait.set()
        await asyncio.wait_for(reconciled_terminal.wait(), timeout=3)
        await asyncio.sleep(0.05)
        assert not first_event.done(), "must not synthesize DONE while owner lease is active"

        done = await coordinator.publish_event(
            turn_id,
            {
                "type": "done",
                "metadata": {"status": "completed", "assistant_message_id": "real-msg-1"},
            },
        )
        await store.append_events(turn_id, [done], fencing_token=lease.fencing_token)
        await coordinator.release_turn(lease)

        received = await asyncio.wait_for(first_event, timeout=3)
        assert received["type"] == "done"
        assert received["metadata"]["assistant_message_id"] == "real-msg-1"
        assert not received["metadata"].get("synthesized")
    finally:
        release_wait.set()
        first_event.cancel()
        await asyncio.gather(first_event, return_exceptions=True)
        await stream.aclose()


@pytest.mark.asyncio
async def test_subscribe_turn_replays_durable_done_after_release_and_eviction_during_yield(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "evict_during_yield.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    monkeypatch.setattr(service, "_monotonic", lambda: 0.0)

    session = await store.ensure_session("evict-during-yield-session")
    turn_id = "turn-evict-during-yield"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    first = await coordinator.publish_event(
        turn_id,
        {"type": "content", "content": "chunk-1", "session_id": session["id"]},
    )

    wait_calls = 0
    real_wait = service._wait_for_turn_events

    async def spied_wait(tid: str, after_seq: int) -> None:
        nonlocal wait_calls
        wait_calls += 1
        await real_wait(tid, after_seq)

    monkeypatch.setattr(service, "_wait_for_turn_events", spied_wait)

    stream = service.subscribe_turn(turn_id)
    try:
        received_first = await asyncio.wait_for(anext(stream), timeout=3)
        assert received_first["seq"] == 1

        # While the subscriber is paused inside consumer yield, the owner
        # publishes DONE, persists both events, releases the lease, and
        # recovery evicts the in-memory stream.
        done = await coordinator.publish_event(
            turn_id,
            {
                "type": "done",
                "metadata": {"status": "completed", "assistant_message_id": "msg-evicted"},
            },
        )
        await store.append_events(turn_id, [first, done], fencing_token=lease.fencing_token)
        await coordinator.release_turn(lease)
        await coordinator.acknowledge_expired_turn(turn_id)

        remaining = [event async for event in stream]
        assert len(remaining) == 1
        assert remaining[0]["type"] == "done"
        assert remaining[0]["metadata"]["assistant_message_id"] == "msg-evicted"
        assert wait_calls == 0
    finally:
        await stream.aclose()


@pytest.mark.asyncio
async def test_subscribe_turn_recovers_when_lease_released_before_wait_registration(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "release_before_wait.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    monkeypatch.setattr(service, "_monotonic", lambda: 0.0)

    session = await store.ensure_session("release-before-wait-session")
    turn_id = "turn-release-before-wait"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )

    real_get_lease = coordinator.get_lease
    raced = False

    async def racing_get_lease(tid: str):
        nonlocal raced
        current = await real_get_lease(tid)
        if tid == turn_id and not raced and current is not None:
            raced = True
            # Release ownership right after get_lease() returns active, before
            # subscribe_turn registers a waiter in wait_for_events().
            await store.transition_turn(
                turn_id,
                "cancelled",
                expected_status="running",
                fencing_token=lease.fencing_token,
            )
            await coordinator.release_turn(lease)
        return current

    monkeypatch.setattr(coordinator, "get_lease", racing_get_lease)

    # Exercises MemoryCoordinator.wait_for_events' real 0.5s timeout recovery.
    received = await asyncio.wait_for(_collect_turn_events(service, turn_id), timeout=3)
    assert raced is True
    assert len(received) == 1
    assert received[0]["type"] == "done"
    assert received[0]["metadata"]["status"] == "cancelled"
    assert received[0]["metadata"]["synthesized"] is True


@pytest.mark.asyncio
async def test_subscribe_turn_backs_off_when_closed_coordinator_retains_lease(
    tmp_path, monkeypatch
) -> None:
    import deeptutor.app.service as service_module

    store = SQLiteSessionStore(tmp_path / "closed_coordinator.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    monkeypatch.setattr(service, "_monotonic", lambda: 0.0)

    session = await store.ensure_session("closed-coordinator-session")
    turn_id = "turn-closed-coordinator"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    # close() marks _closed=True without clearing active leases, causing
    # wait_for_events() to return immediately.
    await coordinator.close()

    wait_calls = 0
    backoff_sleeps = 0
    backoff_fired = asyncio.Event()
    real_wait = service._wait_for_turn_events
    real_sleep = service_module.asyncio.sleep

    async def bounded_wait(tid: str, after_seq: int) -> None:
        nonlocal wait_calls
        wait_calls += 1
        assert wait_calls <= 10, "closed coordinator spun without fast-wait backoff"
        await real_wait(tid, after_seq)

    async def observed_sleep(delay: float, *args, **kwargs):
        nonlocal backoff_sleeps
        if delay == service._FAST_WAIT_BACKOFF_SECONDS:
            backoff_sleeps += 1
            backoff_fired.set()
        return await real_sleep(delay, *args, **kwargs)

    monkeypatch.setattr(service, "_wait_for_turn_events", bounded_wait)
    monkeypatch.setattr(service_module.asyncio, "sleep", observed_sleep)

    heartbeat_ticks = 0

    async def heartbeat() -> None:
        nonlocal heartbeat_ticks
        while not backoff_fired.is_set():
            heartbeat_ticks += 1
            await real_sleep(0)

    consumer = asyncio.create_task(_collect_turn_events(service, turn_id))
    hb_task = asyncio.create_task(heartbeat())
    try:
        await asyncio.wait_for(backoff_fired.wait(), timeout=2)
        await asyncio.wait_for(hb_task, timeout=1)
        assert backoff_sleeps >= 1
        assert heartbeat_ticks >= 1
    finally:
        consumer.cancel()
        hb_task.cancel()
        await asyncio.gather(consumer, hb_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_subscribe_turn_handles_stale_only_coordinator_events_without_spinning(
    tmp_path, monkeypatch
) -> None:
    store = SQLiteSessionStore(tmp_path / "stale_events.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=30)
    service, _registry = _service(store, coordinator, "worker-a")
    monkeypatch.setattr(service, "_monotonic", lambda: 0.0)

    session = await store.ensure_session("stale-events-session")
    turn_id = "turn-stale-events"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker-a")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    first = await coordinator.publish_event(
        turn_id,
        {"type": "content", "content": "already-seen", "session_id": session["id"]},
    )
    await store.append_events(turn_id, [first], fencing_token=lease.fencing_token)

    get_lease_calls = 0
    real_get_lease = coordinator.get_lease

    async def observed_get_lease(tid: str):
        nonlocal get_lease_calls
        if tid == turn_id:
            get_lease_calls += 1
        return await real_get_lease(tid)

    stale_returned = False
    ready_done = False

    async def stale_then_done_read(tid: str, after_seq: int = 0):
        nonlocal stale_returned
        if tid == turn_id and not ready_done:
            stale_returned = True
            # Non-empty response containing only seq <= last_seq.
            return [dict(first)]
        return [
            {
                "type": "done",
                "seq": 2,
                "turn_id": turn_id,
                "session_id": session["id"],
                "metadata": {"status": "failed"},
            }
        ]

    wait_calls = 0

    async def advancing_wait(tid: str, after_seq: int) -> None:
        nonlocal wait_calls, ready_done
        wait_calls += 1
        assert wait_calls <= 2, "stale-only coordinator events spun"
        ready_done = True

    monkeypatch.setattr(coordinator, "get_lease", observed_get_lease)
    monkeypatch.setattr(coordinator, "read_events", stale_then_done_read)
    monkeypatch.setattr(service, "_wait_for_turn_events", advancing_wait)

    received = await asyncio.wait_for(_collect_turn_events(service, turn_id), timeout=3)
    assert stale_returned is True
    assert get_lease_calls >= 1
    assert wait_calls == 1
    assert [(event["seq"], event["type"]) for event in received] == [(1, "content"), (2, "done")]

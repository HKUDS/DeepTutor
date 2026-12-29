"""Exercise the product writer on a loopback-only PocketBase 0.22.46."""

import ast
from pathlib import Path

from pocketbase import PocketBase
import pytest

from deeptutor.runtime.coordination.worker_identity import new_worker_id
from deeptutor.services.session import pocketbase_store
from tests.services.session.test_pocketbase_atomic_turn_integration import serve_pocketbase


@pytest.fixture
def ownership_server(tmp_path):
    root = Path(__file__).resolve().parents[3]
    for http, _ in serve_pocketbase(
        tmp_path, deployment_hooks=root / "scripts/pocketbase/pb_hooks"
    ):
        # Use the real bootstrap collection literals without loading local integration settings.
        syntax = ast.parse((root / "scripts/pb_setup.py").read_text())
        schemas = next(
            ast.literal_eval(node.value)
            for node in ast.walk(syntax)
            if isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "collections"
        )
        for schema in schemas[:4]:
            for field in schema["schema"]:
                if field["type"] == "json":
                    field.setdefault("options", {"maxSize": 2_000_000})
            response = http.post("/api/collections", json=schema)
            assert response.status_code == 200, response.text
        yield http


@pytest.fixture
def protected_pocketbase(ownership_server, monkeypatch):
    from deeptutor.services import pocketbase_client
    from deeptutor.services.session import pocketbase_ownership_runtime

    http = ownership_server
    response = http.post("/api/deeptutor/ownership/v1/install", json={})
    assert response.status_code == 200, response.text
    client = PocketBase(str(http.base_url), trust_env=False)
    client.auth_store.save(http.headers["Authorization"])
    monkeypatch.setenv("DEEPTUTOR_POCKETBASE_RESOURCE_OWNERSHIP", "1")
    monkeypatch.setattr(pocketbase_ownership_runtime, "load_integrations_settings", dict)
    monkeypatch.setattr(pocketbase_ownership_runtime, "load_system_settings", dict)
    monkeypatch.setattr(pocketbase_store, "_pb", lambda: client)
    monkeypatch.setattr(pocketbase_client, "get_pb_client", lambda: client)
    try:
        yield http, client
    finally:
        client.http_client.close()


@pytest.mark.asyncio
async def test_product_writer_binds_turn_messages_and_event_replay(
    protected_pocketbase, monkeypatch
):
    from deeptutor.services.session.pocketbase_ownership_runtime import pocketbase_turn_writes

    http, client = protected_pocketbase
    store = pocketbase_store.PocketBaseSessionStore()
    store.ensure_resource_ownership_ready()
    session = await store.create_session(title="Isolated protected session")
    sid = session["id"]
    owner = new_worker_id()
    turn = await store.begin_turn(sid, "visualize", owner_id=owner, fencing_token=7)
    tid = turn["id"]
    with pocketbase_turn_writes(tid, owner, 7):
        user_id = await store.add_message(sid, "user", "Show a diagram")
        message_id = await store.add_message(sid, "assistant", "Here is a result")
        event = {"type": "result", "seq": 1, "metadata": {"render_type": "svg"}}
        first = await store.append_events(tid, [event], fencing_token=7)
        assert await store.append_events(tid, [event], fencing_token=7) == first
        assert await store.link_turn_message(tid, message_id)
    with monkeypatch.context() as offline:

        def fail_read(path, request):
            if path == "/api/collections/turns/records":
                raise OSError("PocketBase turn ownership lookup unavailable")
            return path, request

        offline.setattr(client, "before_send", fail_read)
        with pytest.raises(OSError, match="ownership lookup unavailable"):
            await store.transition_turn(tid, "cancelled", fencing_token=7)
    assert await store.transition_turn(tid, "completed", fencing_token=7)

    def rows(collection):
        response = http.get(f"/api/collections/{collection}/records")
        response.raise_for_status()
        return response.json()["items"]

    [parent] = rows("sessions")
    [stored_turn] = rows("turns")
    [stored_event] = rows("turn_events")
    assert parent["resource_ownership_version"] == 1
    assert stored_turn["session_ref"] == parent["id"]
    assert stored_turn["assistant_message_id"] == message_id
    assert stored_event["turn_ref"] == stored_turn["id"]
    assert stored_event["session_id"] == sid
    assert {row["id"]: row["session_ref"] for row in rows("messages")} == {
        user_id: parent["id"],
        message_id: parent["id"],
    }

    from deeptutor.services.session.pocketbase_ownership_runtime import PocketBaseOwnershipError

    assert await store.update_session_title(sid, "Renamed")
    assert await store.update_session_preferences(sid, {"draft": "kept"})
    with pocketbase_turn_writes(tid, owner, 6):
        with pytest.raises(PocketBaseOwnershipError, match="stale_generation"):
            await store.add_message(sid, "assistant", "Rejected stale write")
    with pytest.raises(PocketBaseOwnershipError, match="stale_generation"):
        await store.append_events(tid, [event], fencing_token=6)
    assert not await store.soft_delete_session(sid)
    assert not await store.delete_session(sid)
    assert not (await store.delete_turn_by_message(sid, message_id))["deleted"]
    assert len(rows("messages")) == 2
    assert len(rows("turn_events")) == 1
    with monkeypatch.context() as disabled:
        disabled.delenv("DEEPTUTOR_POCKETBASE_RESOURCE_OWNERSHIP")
        with pytest.raises(PocketBaseOwnershipError, match="unsupported_deployment"):
            await store.append_events(tid, [event])
        with pytest.raises(PocketBaseOwnershipError, match="unsupported_deployment"):
            await store.transition_turn(tid, "completed", fencing_token=7)
    with monkeypatch.context() as redis:
        from deeptutor.services.session import pocketbase_ownership_runtime

        redis.setattr(
            pocketbase_ownership_runtime,
            "load_integrations_settings",
            lambda: {"turn_coordination": {"backend": "redis"}},
        )
        with pytest.raises(PocketBaseOwnershipError, match="unsupported_deployment"):
            store.ensure_resource_ownership_ready()
    assert [stored_event] == rows("turn_events")


def test_upgrade_of_populated_database_is_additive_atomic_and_idempotent(ownership_server):
    http = ownership_server

    def checked(method, path, **kwargs):
        response = http.request(method, path, **kwargs)
        assert response.is_success, response.text
        return response.json()

    names = ("sessions", "messages", "turns", "turn_events")
    original_events = checked("GET", "/api/collections/turn_events")
    checked(
        "PATCH",
        "/api/collections/sessions",
        json={
            "schema": [
                *checked("GET", "/api/collections/sessions")["schema"],
                {"name": "legacy_label", "type": "text"},
            ],
            "indexes": ["CREATE INDEX custom_session_title ON sessions (title)"],
            "listRule": 'title != "internal"',
            "deleteRule": None,
        },
    )
    checked(
        "PATCH",
        "/api/collections/turn_events",
        json={"schema": [*original_events["schema"], {"name": "turn_ref", "type": "text"}]},
    )
    data = {
        "sessions": {
            "session_id": "old-session",
            "title": "History",
            "user_id": "local-admin",
            "legacy_label": "keep this",
            "preferences_json": {"custom": True},
        },
        "messages": {"session_id": "old-session", "role": "assistant", "content": "Old answer"},
        "turns": {"session_id": "old-session", "turn_id": "old-turn", "status": "completed"},
        "turn_events": {
            "session_id": "old-session",
            "turn_id": "old-turn",
            "seq": 1,
            "metadata_json": {"history": "keep this"},
        },
    }
    old_rows = {
        name: checked("POST", f"/api/collections/{name}/records", json=data[name]) for name in names
    }
    before_failure = {name: checked("GET", f"/api/collections/{name}") for name in names}
    install = "/api/deeptutor/ownership/v1/install"
    status = "/api/deeptutor/ownership/v1/status"
    assert http.get(status).status_code != 200
    assert http.post(install, json={}).status_code == 503
    assert {name: checked("GET", f"/api/collections/{name}") for name in names} == before_failure
    assert http.get(status).status_code != 200

    # Model correcting an incompatible preexisting field on the disposable DB.
    checked("PATCH", "/api/collections/turn_events", json={"schema": original_events["schema"]})
    old_rows["turn_events"].pop("turn_ref")
    before = {name: checked("GET", f"/api/collections/{name}") for name in names}
    assert checked("POST", install, json={}) == {"ready": True, "version": 1}
    after = {name: checked("GET", f"/api/collections/{name}") for name in names}
    assert checked("POST", install, json={}) == checked("GET", status)
    assert {name: checked("GET", f"/api/collections/{name}") for name in names} == after
    for name in names:
        old, new = before[name], after[name]
        assert new["schema"][:-1] == old["schema"]
        for attr in (
            "id",
            "name",
            "type",
            "indexes",
            "listRule",
            "viewRule",
            "createRule",
            "updateRule",
            "deleteRule",
        ):
            assert new[attr] == old[attr]
        row = checked("GET", f"/api/collections/{name}/records/{old_rows[name]['id']}")
        assert {k: row[k] for k in old_rows[name]} == old_rows[name]
        marker = (
            "resource_ownership_version"
            if name == "sessions"
            else ("turn_ref" if name == "turn_events" else "session_ref")
        )
        assert row[marker] in (0, "")

    assert http.post(install, json={}, headers={"Authorization": ""}).status_code in (401, 403)
    assert http.get(status, headers={"Authorization": ""}).status_code in (401, 403)
    # Old records continue to use the pre-existing PocketBase records API.
    legacy = checked(
        "PATCH",
        f"/api/collections/messages/records/{old_rows['messages']['id']}",
        json={"content": "Updated legacy answer"},
    )
    assert legacy["content"] == "Updated legacy answer" and legacy["session_ref"] == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outage_kind", ["prefix", "atomic-cancel", "separate-done", "terminal-row"]
)
async def test_cancel_preserves_journal_durability(
    protected_pocketbase, monkeypatch, tmp_path, outage_kind
):
    import asyncio
    from contextlib import closing
    import sqlite3
    import time
    from types import SimpleNamespace

    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.runtime.coordination import memory
    from deeptutor.runtime.coordination.recovery import TurnRecoveryService
    from deeptutor.services.session.turn_runtime import TurnRuntimeManager
    from tests.api.test_unified_ws_turn_runtime import _fake_skill_service, _patch_turn_services

    _, client = protected_pocketbase
    if outage_kind == "terminal-row":
        # Fail the status save inside the transaction, after DONE was inserted.
        with closing(sqlite3.connect(tmp_path / "data" / "data.db")) as db:
            db.execute(
                """CREATE TRIGGER test_fail_cancel BEFORE UPDATE ON turns
                   WHEN NEW.status = 'cancelled'
                   BEGIN SELECT RAISE(ABORT, 'test terminal write failure'); END"""
            )
            db.commit()
    now = time.time()
    clock = SimpleNamespace(time=lambda: now, monotonic=lambda: now)
    monkeypatch.setattr(memory, "time", clock)
    coordinator = memory.MemoryCoordinator(lease_ttl_seconds=30)
    store = pocketbase_store.PocketBaseSessionStore()
    partial = "Visible content before cancellation"
    streamed = asyncio.Event()

    class FakeOrchestrator:
        async def handle(self, context):
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content=partial)
            streamed.set()
            await asyncio.Event().wait()

    _patch_turn_services(monkeypatch, FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.skill.runtime.skill_sources",
        lambda **kwargs: [(_fake_skill_service(), None, "account")],
    )
    runtime = TurnRuntimeManager(store, coordinator=coordinator)
    failed_writes = 0

    def block_event_writes(path, request):
        nonlocal failed_writes
        body = request.get("body") or {}
        if path.endswith("/ownership/v1/write"):
            action = body.get("action")
            events = body.get("payload", {}).get("events", [])
            if (
                (outage_kind == "prefix" and action == "append_events")
                or (outage_kind == "atomic-cancel" and action == "cancel_turn")
                or (
                    outage_kind == "separate-done"
                    and action == "append_events"
                    and any(event["type"] == "done" for event in events)
                )
            ):
                failed_writes += 1
                raise OSError("Temporary PocketBase event write failure")
        return path, request

    with monkeypatch.context() as outage:
        outage.setattr(client, "before_send", block_event_writes)
        _, turn = await runtime.start_turn({"content": "Explain this", "auto_route": False})
        turn_id = turn["id"]
        await asyncio.wait_for(streamed.wait(), timeout=5)
        await runtime.cancel_turn(turn_id)
    if outage_kind == "separate-done":
        assert failed_writes == 0
        assert (await store.get_turn(turn_id))["status"] == "cancelled"
        replay = await store.get_turn_events(turn_id)
        assert replay[-1]["type"] == "done" and replay[-1]["metadata"]["status"] == "cancelled"
        assert [row for row in await coordinator.read_events(turn_id) if row["type"] == "done"] == [
            replay[-1]
        ]
        await runtime.close()
        await coordinator.close()
        return

    if outage_kind != "terminal-row":
        assert failed_writes >= (2 if outage_kind == "prefix" else 1)
    assert (await store.get_turn(turn_id))["status"] == "running"
    persisted = await store.get_turn_events(turn_id)
    if outage_kind == "prefix":
        assert persisted == []
    else:
        assert any(row["type"] == "content" for row in persisted)
        assert not any(row["type"] == "done" for row in persisted)
    assert not any(row["type"] == "done" for row in await coordinator.read_events(turn_id))

    # Recovery must retain this tail beyond normal release retention.
    now += coordinator.retention_seconds + 31
    assert await TurnRecoveryService(coordinator, store).recover_once() == 1
    turn = await store.get_turn(turn_id)
    assert (turn["status"], turn["failure_code"]) == ("failed", "worker_lost")
    replay = await store.get_turn_events(turn_id)
    assert [row["content"] for row in replay if row["type"] == "content"] == [partial]
    assert [row["seq"] for row in replay] == list(range(1, len(replay) + 1))
    assert replay[-1]["type"] == "done" and replay[-1]["metadata"]["error_code"] == "worker_lost"
    await runtime.close()
    await coordinator.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [False, True], ids=["new-session", "existing-session"])
async def test_protected_runtime_rejects_admission_without_memory_coordinator(
    protected_pocketbase, existing
):
    from types import SimpleNamespace

    from deeptutor.runtime.coordination.memory import MemoryCoordinator
    from deeptutor.services.session.pocketbase_ownership_runtime import PocketBaseOwnershipError
    from deeptutor.services.session.turn_runtime import TurnRuntimeManager

    http, _ = protected_pocketbase
    store = pocketbase_store.PocketBaseSessionStore()
    session_id = (await store.create_session())["id"] if existing else None
    closed = MemoryCoordinator()
    await closed.close()
    for coordinator in (None, SimpleNamespace(mode="memory"), closed):
        runtime = TurnRuntimeManager(store, coordinator=coordinator)
        with pytest.raises(PocketBaseOwnershipError, match="memory_coordinator_required"):
            await runtime.start_turn({"content": "Explain this", "session_id": session_id})
        for name, expected in (("sessions", int(existing)), ("turns", 0), ("messages", 0)):
            response = http.get(f"/api/collections/{name}/records")
            response.raise_for_status()
            assert response.json()["totalItems"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "cancel-write", "begin-receipt", "uncancelled-receipt"])
async def test_admission_interruption_preserves_protected_terminal_recovery(
    protected_pocketbase, monkeypatch, failure
):
    import asyncio
    import time
    from types import SimpleNamespace

    from deeptutor.runtime.coordination import memory
    from deeptutor.runtime.coordination.recovery import TurnRecoveryService
    from deeptutor.services.session.pocketbase_ownership_runtime import PocketBaseOwnershipError
    from deeptutor.services.session.turn_runtime import TurnRuntimeManager

    _, client = protected_pocketbase
    now = time.time()
    monkeypatch.setattr(memory, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    coordinator = memory.MemoryCoordinator(lease_ttl_seconds=30)
    store = pocketbase_store.PocketBaseSessionStore()
    runtime = TurnRuntimeManager(store, coordinator=coordinator)
    receipt_ready = asyncio.Event()
    deliver_receipt = asyncio.Event()
    begin_turn = store.begin_turn
    turn_id = ""

    async def delay_committed_receipt(*args, **kwargs):
        nonlocal turn_id
        turn = await begin_turn(*args, **kwargs)
        turn_id = turn["id"]
        receipt_ready.set()
        await deliver_receipt.wait()
        if failure in {"begin-receipt", "uncancelled-receipt"}:
            raise PocketBaseOwnershipError("write_failed")
        return turn

    def fail_terminal_write(path, request):
        if (request.get("body") or {}).get("action") == "cancel_turn":
            raise OSError("Temporary admission cancellation write failure")
        return path, request

    monkeypatch.setattr(store, "begin_turn", delay_committed_receipt)
    with monkeypatch.context() as outage:
        if failure == "cancel-write":
            outage.setattr(client, "before_send", fail_terminal_write)
        admission = asyncio.create_task(runtime.start_turn({"content": "Explain this"}))
        await asyncio.wait_for(receipt_ready.wait(), timeout=5)
        if failure == "uncancelled-receipt":
            deliver_receipt.set()
            with pytest.raises(PocketBaseOwnershipError, match="write_failed"):
                await asyncio.wait_for(admission, timeout=5)
        else:
            admission.cancel()
            deliver_receipt.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(admission, timeout=5)
    assert not await runtime.has_live_execution(turn_id)
    if failure is None:
        assert (await store.get_turn(turn_id))["status"] == "cancelled"
        [done] = await store.get_turn_events(turn_id)
        assert (done["seq"], done["type"], done["metadata"]["status"]) == (1, "done", "cancelled")
        assert await coordinator.read_events(turn_id) == [done]
        assert await coordinator.get_lease(turn_id) is None
    else:
        assert (await store.get_turn(turn_id))["status"] == "running"
        assert not await store.get_turn_events(turn_id)
        assert await coordinator.get_lease(turn_id) is not None
        now += 31
        assert await TurnRecoveryService(coordinator, store).recover_once() == 1
        replay = await store.get_turn_events(turn_id)
        assert replay[-1]["type"] == "done"
        assert replay[-1]["metadata"]["error_code"] == "worker_lost"
    await runtime.close()
    await coordinator.close()


def test_incomplete_base_schema_never_claims_ready(ownership_server):
    http = ownership_server
    turns = http.get("/api/collections/turns").json()
    response = http.patch(
        "/api/collections/turns",
        json={"schema": [field for field in turns["schema"] if field["name"] != "fencing_token"]},
    )
    assert response.is_success, response.text
    response = http.post("/api/deeptutor/ownership/v1/install", json={})
    assert response.status_code == 503, response.text
    assert "turns.fencing_token" in response.json()["message"]
    assert http.get("/api/deeptutor/ownership/v1/status").status_code == 503
    sessions = http.get("/api/collections/sessions").json()
    assert "resource_ownership_version" not in {field["name"] for field in sessions["schema"]}


@pytest.mark.asyncio
async def test_refused_session_delete_does_not_stop_a_streaming_reply(
    protected_pocketbase, monkeypatch
):
    """The HTTP deletion guard must run before stopping a live protected turn."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi import FastAPI
    import httpx

    from deeptutor.api.routers import sessions
    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.runtime.coordination.memory import MemoryCoordinator
    from deeptutor.services.session.turn_runtime import TurnRuntimeManager
    from tests.api.test_unified_ws_turn_runtime import _fake_skill_service, _patch_turn_services

    store = pocketbase_store.PocketBaseSessionStore()
    coordinator = MemoryCoordinator()
    runtime = TurnRuntimeManager(store, coordinator=coordinator)
    streamed = asyncio.Event()
    continue_reply = asyncio.Event()

    class FakeOrchestrator:
        async def handle(self, context):
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="First part. ")
            streamed.set()
            await continue_reply.wait()
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="Second part.")
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    _patch_turn_services(monkeypatch, FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.skill.runtime.skill_sources",
        lambda **kwargs: [(_fake_skill_service(), None, "account")],
    )
    cancel_and_wait = AsyncMock(side_effect=runtime.cancel_turn)
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    monkeypatch.setattr(
        sessions,
        "_turn_application_service",
        lambda: SimpleNamespace(cancel_turn_and_wait=cancel_and_wait),
    )
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")

    async def replay(tid):
        return [event async for event in runtime.subscribe_turn(tid, after_seq=0)]

    try:
        session, turn = await runtime.start_turn({"content": "Explain this", "auto_route": False})
        sid, tid = session["id"], turn["id"]
        await asyncio.wait_for(streamed.wait(), timeout=5)
        assert (await store.get_turn(tid))["status"] == "running"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.delete(f"/api/sessions/{sid}")
        assert response.status_code == 409
        cancel_and_wait.assert_not_awaited()
        assert (await store.get_turn(tid))["status"] == "running"
        assert await store.get_session(sid) is not None
        continue_reply.set()
        events = await asyncio.wait_for(replay(tid), timeout=10)
        assert "".join(event["content"] for event in events if event["type"] == "content") == (
            "First part. Second part."
        )
        [done] = [event for event in events if event["type"] == "done"]
        assert done["metadata"]["status"] == "completed"
        assert (await store.get_turn(tid))["status"] == "completed"
        persisted = await store.get_turn_events(tid)
        assert "".join(event["content"] for event in persisted if event["type"] == "content") == (
            "First part. Second part."
        )
        [persisted_done] = [event for event in persisted if event["type"] == "done"]
        assert persisted_done["metadata"]["status"] == "completed"
        assert await store.get_session(sid) is not None
    finally:
        continue_reply.set()
        await runtime.close()
        await coordinator.close()


@pytest.mark.asyncio
async def test_protected_explicit_root_keeps_history_and_sources_on_its_branch(
    protected_pocketbase,
):
    """Preserve the new explicit-null root semantics through the trusted writer."""
    from deeptutor.services.session.pocketbase_ownership_runtime import pocketbase_turn_writes
    from deeptutor.services.session.source_inventory import load_source_user_messages

    store = pocketbase_store.PocketBaseSessionStore()
    sid = (await store.create_session(title="Branch isolation"))["id"]
    owner = new_worker_id()
    first = (await store.begin_turn(sid, "chat", owner_id=owner, fencing_token=1))["id"]
    with pocketbase_turn_writes(first, owner, 1):
        old_root = await store.add_message(sid, "user", "Old branch question")
        old_answer = await store.add_message(
            sid, "assistant", "Old answer", parent_message_id=old_root
        )
        assert await store.link_turn_message(first, old_answer)
        assert await store.transition_turn(first, "completed", fencing_token=1)
    second = (await store.begin_turn(sid, "chat", owner_id=owner, fencing_token=2))["id"]
    with pocketbase_turn_writes(second, owner, 2):
        root = await store.add_message(sid, "user", "Independent new root", parent_message_id=None)
        answer = await store.add_message(sid, "assistant", "New answer", parent_message_id=root)
        assert await store.link_turn_message(second, answer)
        assert await store.transition_turn(second, "completed", fencing_token=2)
    assert [row["id"] for row in await store.get_messages_for_context(sid, answer)] == [
        root,
        answer,
    ]
    assert [row["id"] for row in await load_source_user_messages(store, sid, answer)] == [root]
    assert [row["id"] for row in await store.get_messages_for_context(sid, old_answer)] == [
        old_root,
        old_answer,
    ]
    by_id = {row["id"]: row for row in await store.get_messages(sid)}
    assert by_id[root]["parent_message_id"] is None
    assert set(by_id) == {old_root, old_answer, root, answer}


@pytest.mark.asyncio
async def test_protected_failed_turn_is_terminal_before_done(protected_pocketbase, monkeypatch):
    """Job failure commits before a subscriber sees DONE, including protected PocketBase."""
    import asyncio
    from unittest.mock import AsyncMock

    from deeptutor.core.stream import StreamEvent, StreamEventType
    from deeptutor.runtime.coordination.memory import MemoryCoordinator
    from deeptutor.services.session.turn_runtime import TurnRuntimeManager
    from tests.api.test_unified_ws_turn_runtime import _fake_skill_service, _patch_turn_services

    store = pocketbase_store.PocketBaseSessionStore()
    coordinator = MemoryCoordinator()
    runtime = TurnRuntimeManager(store, coordinator=coordinator)

    class FakeOrchestrator:
        async def handle(self, context):
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="Partial reply")
            raise RuntimeError("Synthetic generation failure")

    _patch_turn_services(monkeypatch, FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.skill.runtime.skill_sources",
        lambda **kwargs: [(_fake_skill_service(), None, "account")],
    )
    monkeypatch.setattr(runtime, "_maybe_generate_session_title", AsyncMock())
    original_publish = runtime._publish_live_event
    status_at_done = []

    async def capture_done(execution, event, **kwargs):
        if event.type == StreamEventType.DONE:
            status_at_done.append((await store.get_turn(execution.turn_id))["status"])
        return await original_publish(execution, event, **kwargs)

    monkeypatch.setattr(runtime, "_publish_live_event", capture_done)

    async def replay(turn_id):
        return [event async for event in runtime.subscribe_turn(turn_id, after_seq=0)]

    try:
        _, turn = await runtime.start_turn({"content": "Explain this", "auto_route": False})
        tid = turn["id"]
        events = await asyncio.wait_for(replay(tid), timeout=10)
        assert status_at_done == ["failed"]
        assert (await store.get_turn(tid))["status"] == "failed"
        [done] = [row for row in events if row["type"] == "done"]
        assert done["metadata"]["status"] == "failed"
        persisted = await store.get_turn_events(tid)
        assert any(row["type"] == "error" for row in persisted)
        assert any(
            row["type"] == "content" and row["content"] == "Partial reply" for row in persisted
        )
        assert [row for row in persisted if row["type"] == "done"] == [done]
    finally:
        await runtime.close()
        await coordinator.close()

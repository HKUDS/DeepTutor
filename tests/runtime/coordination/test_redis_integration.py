from __future__ import annotations

import asyncio
import copy
import os
import uuid

import pytest
import pytest_asyncio

from deeptutor.runtime.coordination import RedisCoordinator
from deeptutor.runtime.coordination.recovery import TurnRecoveryService
from deeptutor.services.session.sqlite_store import SQLiteSessionStore

pytestmark = [pytest.mark.asyncio, pytest.mark.redis_integration]


async def test_redis_event_json_types_survive_publication_and_replay(coordinator) -> None:
    """Redis must not reinterpret empty arrays or round JSON payload integers."""
    event = {
        "type": "tool_result",
        "metadata": {
            "tool_metadata": {
                "workspace_items": [],
                "artifacts": [],
                "object": {},
                "nested": [[], {}, {"items": [], "objects": [{}]}],
                "null": None,
                "integer": 2**53 + 1,
                "text": '中文 "seq":123 }',
            }
        },
    }
    original = copy.deepcopy(event)
    published = await coordinator.publish_event("turn-json", event)

    assert published == {**event, "turn_id": "turn-json", "seq": 1}
    assert event == original
    assert await coordinator.read_events("turn-json") == [published]
    assert await coordinator.publish_event("turn-json", published) == published
    assert len(await coordinator.read_events("turn-json")) == 1
    with pytest.raises(ValueError, match="Turn event conflict"):
        await coordinator.publish_event("turn-json", {**published, "metadata": {}})


@pytest.mark.parametrize("event", [{}, {"turn_id": ""}, {"turn_id": None}])
async def test_redis_event_defaults_turn_id_without_mutating_input(coordinator, event) -> None:
    """Even an empty event is a valid JSON object after adding its sequence."""
    original = dict(event)
    published = await coordinator.publish_event("turn-default", event)
    assert published == {"turn_id": "turn-default", "seq": 1}
    assert event == original
    assert await coordinator.publish_event("turn-default", {**event, "seq": 1}) == published


async def test_redis_explicit_event_sequence_keeps_arrays_and_advances_counter(coordinator) -> None:
    """Explicit replay sequences still determine the next automatic sequence."""
    event = {"seq": 7, "turn_id": "turn-explicit", "items": []}
    assert await coordinator.publish_event("turn-explicit", event) == event
    next_event = await coordinator.publish_event("turn-explicit", {"items": []})
    assert next_event == {"seq": 8, "turn_id": "turn-explicit", "items": []}
    assert await coordinator.read_events("turn-explicit", after_seq=7) == [next_event]


async def test_redis_concurrent_events_keep_json_arrays(coordinator) -> None:
    """Payload preservation must retain atomic allocation under concurrent writes."""
    events = await asyncio.gather(
        *(coordinator.publish_event("turn-concurrent", {"items": []}) for _ in range(20))
    )
    assert sorted(event["seq"] for event in events) == list(range(1, 21))
    assert all(event["items"] == [] for event in events)
    assert await coordinator.read_events("turn-concurrent") == sorted(
        events, key=lambda event: event["seq"]
    )


@pytest_asyncio.fixture
async def coordinator():
    url = os.environ.get("DEEPTUTOR_TEST_REDIS_URL", "")
    if not url:
        pytest.skip("DEEPTUTOR_TEST_REDIS_URL is not configured")
    prefix = f"deeptutor-test-{uuid.uuid4().hex}"
    instance = RedisCoordinator(url, key_prefix=prefix, lease_ttl_seconds=10)
    if not await instance.health():
        pytest.skip("test Redis is unavailable")
    try:
        yield instance
    finally:
        keys = [key async for key in instance.client.scan_iter(match=f"{prefix}:*")]
        if keys:
            await instance.client.delete(*keys)
        await instance.close()


async def test_redis_lease_event_command_and_leader_contract(coordinator) -> None:
    lease = await coordinator.acquire_turn("turn-a", "session-a", "worker-a")
    assert lease is not None
    assert await coordinator.acquire_turn("turn-b", "session-a", "worker-b") is None
    assert await coordinator.renew_turn(lease) is not None

    first = await coordinator.publish_event("turn-a", {"type": "content", "content": "hello"})
    assert first["seq"] == 1
    assert await coordinator.publish_event("turn-a", first) == first
    assert await coordinator.read_events("turn-a") == [first]

    command = await coordinator.submit_command("turn-a", "cancel", {}, command_id="command-a")
    assert command is not None
    assert await coordinator.submit_command("turn-a", "cancel", {}, command_id="command-a") is None
    assert (await coordinator.read_commands("turn-a"))[0][1] == command

    background = await coordinator.submit_background_command(
        "cron_reload", command_id="background-a"
    )
    assert background is not None
    background_rows = await coordinator.read_background_commands()
    assert background_rows[0][1] == background
    leader = await coordinator.acquire_leader("worker-a")
    assert leader is not None
    stale = leader.__class__("worker-b", leader.fencing_token, leader.expires_at)
    assert await coordinator.acknowledge_background_command(background_rows[0][0], stale) is False
    assert await coordinator.acknowledge_background_command(background_rows[0][0], leader) is True
    assert await coordinator.read_background_commands() == []

    assert await coordinator.acquire_leader("worker-b") is None
    assert await coordinator.leader_id() == "worker-a"
    assert await coordinator.release_leader(leader) is True
    assert await coordinator.release_turn(lease) is True


async def test_two_redis_coordinators_share_turn_and_background_streams(coordinator) -> None:
    second = RedisCoordinator(
        coordinator.redis_url,
        key_prefix=coordinator.key_prefix,
        lease_ttl_seconds=coordinator.lease_ttl_seconds,
    )
    try:
        lease = await coordinator.acquire_turn("turn-shared", "session-shared", "worker-a")
        assert lease is not None
        observed = await second.get_lease("turn-shared")
        assert observed is not None
        assert observed.turn_id == lease.turn_id
        assert observed.session_id == lease.session_id
        assert observed.owner_id == lease.owner_id
        assert observed.fencing_token == lease.fencing_token
        assert observed.expires_at == pytest.approx(lease.expires_at, abs=0.05)

        published = await coordinator.publish_event(
            "turn-shared", {"type": "content", "content": "from-a"}
        )
        assert await second.read_events("turn-shared") == [published]

        command = await second.submit_command("turn-shared", "cancel", command_id="cancel-from-b")
        assert command is not None
        assert (await coordinator.read_commands("turn-shared"))[0][1] == command

        background = await second.submit_background_command(
            "partner_reload",
            {"partner_id": "ada"},
            command_id="reload-from-b",
        )
        assert background is not None
        rows = await coordinator.read_background_commands()
        assert rows[0][1] == background
        await coordinator.acknowledge_background_command(rows[0][0])
        assert await second.read_background_commands() == []
        assert await coordinator.release_turn(lease) is True
    finally:
        await second.close()


async def test_recovery_preserves_shared_events_and_live_owner(coordinator, tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "recovery.db")
    session = await store.ensure_session(None)
    lease = await coordinator.acquire_turn("recover-me", session["id"], "worker")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        "chat",
        turn_id=lease.turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    content = await coordinator.publish_event(lease.turn_id, {"type": "content", "content": "kept"})
    recovery = TurnRecoveryService(coordinator, store)
    assert await recovery.recover_once() == 0
    assert (await store.get_turn(lease.turn_id))["status"] == "running"
    # Simulate lease expiry, not a graceful release (which removes the
    # expired-candidate index). Keep the shared event stream intact.
    await coordinator.client.pexpire(coordinator._key("lease", "turn", lease.turn_id), 1)
    await coordinator.client.zadd(coordinator._key("leases", "turns"), {lease.turn_id: 0})
    await asyncio.sleep(0.02)
    assert await recovery.recover_once() == 1
    events = await store.get_events(lease.turn_id)
    assert [event["type"] for event in events] == ["content", "error", "done"]
    assert [event["seq"] for event in events] == [1, 2, 3]
    assert events[0]["content"] == content["content"]
    assert [event["seq"] for event in await coordinator.read_events(lease.turn_id)] == [1, 2, 3]
    assert (await store.get_turn(lease.turn_id))["failure_code"] == "worker_lost"
    assert await recovery.recover_once() == 0


async def test_redis_read_events_incremental_cursor_reduces_scanned_rows(
    coordinator, monkeypatch
) -> None:
    """Interleaved publishing + polling scans incremental windows instead of full stream."""
    turn_id = "turn-incremental-cursor"
    real_xrange = coordinator.client.xrange
    xrange_calls: list[tuple[str, int]] = []

    async def spied_xrange(name, min="-", max="+", count=None):  # noqa: A002
        rows = await real_xrange(name, min=min, max=max, count=count)
        if _as_str(name) == coordinator._key("events", turn_id):
            xrange_calls.append((_as_str(min), len(rows)))
        return rows

    def _as_str(value) -> str:
        return value.decode() if isinstance(value, bytes) else str(value)

    monkeypatch.setattr(coordinator.client, "xrange", spied_xrange)

    cursor = 0
    collected = []
    for batch in range(5):
        for idx in range(5):
            await coordinator.publish_event(
                turn_id,
                {"type": "content", "content": f"batch-{batch}-{idx}", "items": []},
            )
        events = await coordinator.read_events(turn_id, cursor)
        assert len(events) == 5
        collected.extend(events)
        cursor = events[-1]["seq"]
        assert await coordinator.read_events(turn_id, cursor) == []

    assert [event["seq"] for event in collected] == list(range(1, 26))
    total_scanned_rows = sum(count for _, count in xrange_calls)
    # Batch 1 scans 5 rows; batches 2..5 scan 1 boundary + 5 new rows; 5 idle polls scan 1 row
    # each = 34 total rows vs 150 rows on unmodified full-stream XRANGE - +.
    assert total_scanned_rows <= 40
    assert all(min_bound != "-" for min_bound, _ in xrange_calls[1:])


async def test_redis_read_events_out_of_order_stale_counter_and_recreation(coordinator) -> None:
    """Verify real Redis handles out-of-order seqs, stale event_seq, sparse jumps, and recreation."""
    # 1. Out-of-order requested_seq
    turn_ooo = "turn-real-ooo"
    e10 = await coordinator.publish_event(turn_ooo, {"seq": 10, "content": "ten"})
    e5 = await coordinator.publish_event(turn_ooo, {"seq": 5, "content": "five"})
    e11 = await coordinator.publish_event(turn_ooo, {"seq": 11, "content": "eleven"})
    assert await coordinator.read_events(turn_ooo, 0) == [e5, e10, e11]
    assert await coordinator.read_events(turn_ooo, 5) == [e10, e11]
    assert await coordinator.read_events(turn_ooo, 10) == [e11]
    assert await coordinator.read_events(turn_ooo, 11) == []

    # 2. Stale event_seq recreated by idempotent duplicate publish must not hide 4..10
    turn_stale = "turn-real-stale-seq"
    published = [
        await coordinator.publish_event(turn_stale, {"content": f"msg-{i}"}) for i in range(1, 11)
    ]
    await coordinator.client.delete(coordinator._key("event_seq", turn_stale))
    assert await coordinator.publish_event(turn_stale, published[2]) == published[2]
    assert await coordinator.read_events(turn_stale, after_seq=3) == published[3:]

    # 3. Sparse explicit sequence jump
    turn_sparse = "turn-real-sparse"
    s1 = await coordinator.publish_event(turn_sparse, {"seq": 1, "content": "first"})
    s5000 = await coordinator.publish_event(turn_sparse, {"seq": 5000, "content": "jump"})
    assert await coordinator.read_events(turn_sparse, 0) == [s1, s5000]
    assert await coordinator.read_events(turn_sparse, 1) == [s5000]
    assert await coordinator.read_events(turn_sparse, 5000) == []

    # 4. Stream deletion + recreation while checkpoint is cached
    turn_recreate = "turn-real-recreate"
    r1 = await coordinator.publish_event(turn_recreate, {"content": "before-wipe"})
    assert await coordinator.read_events(turn_recreate, 0) == [r1]
    await coordinator.client.delete(coordinator._key("events", turn_recreate))
    r2 = await coordinator.publish_event(turn_recreate, {"content": "after-wipe"})
    assert await coordinator.read_events(turn_recreate, after_seq=1) == [r2]


async def test_redis_recovery_preserves_prefix_when_payload_hash_is_recreated(
    coordinator, tmp_path
) -> None:
    """Deleting and recreating event_payloads mid-turn must never drop events during recovery."""
    store = SQLiteSessionStore(tmp_path / "recovery_recreated_hash.db")
    session = await store.ensure_session(None)
    turn_id = "recover-recreated-hash"
    lease = await coordinator.acquire_turn(turn_id, session["id"], "worker")
    assert lease is not None
    await store.begin_turn(
        session["id"],
        "chat",
        turn_id=lease.turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    for idx in range(1, 6):
        await coordinator.publish_event(lease.turn_id, {"type": "content", "content": f"ev-{idx}"})
    # Warm subscriber cursor before hash loss, then delete event_payloads and publish seq=6.
    assert [e["seq"] for e in await coordinator.read_events(lease.turn_id, 0)] == [1, 2, 3, 4, 5]
    await coordinator.client.delete(coordinator._key("event_payloads", lease.turn_id))
    await coordinator.publish_event(lease.turn_id, {"type": "content", "content": "ev-6"})

    # Simulate lease expiry and run leader recovery.
    await coordinator.client.pexpire(coordinator._key("lease", "turn", lease.turn_id), 1)
    await coordinator.client.zadd(coordinator._key("leases", "turns"), {lease.turn_id: 0})
    await asyncio.sleep(0.02)
    recovery = TurnRecoveryService(coordinator, store)
    assert await recovery.recover_once() == 1

    events = await store.get_events(lease.turn_id)
    assert [event["seq"] for event in events] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert [event["type"] for event in events] == [
        "content",
        "content",
        "content",
        "content",
        "content",
        "content",
        "error",
        "done",
    ]
    assert [event["content"] for event in events[:6]] == [f"ev-{i}" for i in range(1, 7)]
    turn = await store.get_turn(lease.turn_id)
    assert turn is not None
    assert turn["failure_code"] == "worker_lost"
    assert turn["retryable"] is True
    # Repeating recovery must be idempotent and add no duplicates.
    assert await recovery.recover_once() == 0
    assert await store.get_events(lease.turn_id) == events

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from deeptutor.runtime.coordination.journal import TurnEventJournal
from deeptutor.runtime.coordination.redis import (
    CoordinationUnavailableError,
    RedisCoordinator,
    _decode,
    _parse_stream_id,
)
from deeptutor.runtime.coordination.types import TurnLease
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


def _parse_id_tuple(stream_id: str) -> tuple[int, int]:
    ms_part, seq_part = stream_id.split("-", 1)
    return (int(ms_part), int(seq_part))


class _FakeRedisStreamClient:
    """In-memory Redis client faithful to Redis Streams + _PUBLISH_EVENT_LUA semantics."""

    def __init__(self, *, decode_responses: bool = False) -> None:
        self.decode_responses = decode_responses
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.strings: dict[str, str] = {}
        self.xrange_calls: list[tuple[str, str, str, int]] = []
        self.total_rows_returned = 0
        self.clock_ms = 1_700_000_000_000
        self.closed = False
        self.xrange_hook: Any | None = None
        self.xrange_error: Exception | None = None

    def _encode_value(self, value: str) -> bytes | str:
        return value if self.decode_responses else value.encode("utf-8")

    def _encode_rows(
        self, rows: list[tuple[str, dict[str, str]]]
    ) -> list[tuple[bytes | str, dict[bytes | str, bytes | str]]]:
        return [
            (
                self._encode_value(stream_id),
                {self._encode_value(k): self._encode_value(v) for k, v in fields.items()},
            )
            for stream_id, fields in rows
        ]

    def _next_stream_id(self, stream_key: str) -> str:
        entries = self.streams.get(stream_key)
        if not entries:
            return f"{self.clock_ms}-0"
        last_ms, last_seq = _parse_id_tuple(entries[-1][0])
        if self.clock_ms > last_ms:
            return f"{self.clock_ms}-0"
        return f"{last_ms}-{last_seq + 1}"

    def append_raw_entry(self, stream_key: str, stream_id: str, fields: dict[str, str]) -> None:
        self.streams.setdefault(stream_key, []).append((stream_id, dict(fields)))

    async def eval(self, _script: str, numkeys: int, *args: Any) -> list[Any]:
        # Mirrors _PUBLISH_EVENT_LUA in deeptutor/runtime/coordination/redis.py
        assert numkeys == 3
        stream_key, payload_key, seq_key = str(args[0]), str(args[1]), str(args[2])
        requested_seq = int(args[3])
        raw_payload = str(args[4])
        if requested_seq > 0:
            seq = requested_seq
            current = int(self.strings.get(seq_key, "0"))
            if seq > current:
                self.strings[seq_key] = str(seq)
        else:
            seq = int(self.strings.get(seq_key, "0")) + 1
            self.strings[seq_key] = str(seq)
        payload_hash = self.hashes.setdefault(payload_key, {})
        existing = payload_hash.get(str(seq))
        if existing is not None:
            return [-1, self._encode_value(existing)]
        encoded = '{"seq":' + str(seq) + "," + raw_payload[1:]
        payload_hash[str(seq)] = encoded
        stream_id = self._next_stream_id(stream_key)
        self.streams.setdefault(stream_key, []).append(
            (stream_id, {"seq": str(seq), "payload": encoded})
        )
        return [seq, self._encode_value(encoded)]

    async def xrange(
        self,
        name: str,
        min: str = "-",  # noqa: A002
        max: str = "+",  # noqa: A002
    ) -> list[tuple[bytes | str, dict[bytes | str, bytes | str]]]:
        if self.xrange_error is not None:
            raise self.xrange_error
        if self.xrange_hook is not None:
            await self.xrange_hook(name, min, max)
        entries = list(self.streams.get(name, []))
        matched: list[tuple[str, dict[str, str]]] = []
        exclusive = min.startswith("(")
        min_bound = _parse_id_tuple(min[1:] if exclusive else min) if min != "-" else None
        max_bound = _parse_id_tuple(max) if max != "+" else None
        for stream_id, fields in entries:
            parsed = _parse_id_tuple(stream_id)
            if min_bound is not None:
                if exclusive and parsed <= min_bound:
                    continue
                if not exclusive and parsed < min_bound:
                    continue
            if max_bound is not None and parsed > max_bound:
                continue
            matched.append((stream_id, fields))
        self.xrange_calls.append((name, min, max, len(matched)))
        self.total_rows_returned += len(matched)
        return self._encode_rows(matched)

    async def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            if key in self.streams:
                del self.streams[key]
                deleted += 1
            if key in self.hashes:
                del self.hashes[key]
                deleted += 1
            if key in self.strings:
                del self.strings[key]
                deleted += 1
        return deleted

    async def aclose(self) -> None:
        self.closed = True


async def _reference_read_events(
    client: _FakeRedisStreamClient,
    coordinator: RedisCoordinator,
    turn_id: str,
    after_seq: int = 0,
) -> list[dict[str, Any]]:
    """Unmodified upstream full-stream XRANGE oracle."""
    entries = list(client.streams.get(coordinator._key("events", turn_id), []))
    cursor = max(0, int(after_seq))
    events = [
        json.loads(fields["payload"])
        for _stream_id, fields in entries
        if int(fields.get("seq", 0)) > cursor
    ]
    events.sort(key=lambda event: int(event["seq"]))
    return events


@pytest.mark.asyncio
@pytest.mark.parametrize("decode_responses", [False, True])
async def test_read_events_dense_advancing_cursor_avoids_full_stream_scan(
    decode_responses: bool,
) -> None:
    client = _FakeRedisStreamClient(decode_responses=decode_responses)
    coordinator = RedisCoordinator("", client=client)
    turn_id = "turn-dense"
    cursor = 0
    collected: list[dict[str, Any]] = []

    for batch in range(10):
        for idx in range(5):
            await coordinator.publish_event(
                turn_id,
                {"type": "content", "content": f"b{batch}-i{idx}", "items": []},
            )
        events = await coordinator.read_events(turn_id, cursor)
        expected = await _reference_read_events(client, coordinator, turn_id, cursor)
        assert events == expected
        assert len(events) == 5
        collected.extend(events)
        cursor = events[-1]["seq"]
        # Idle poll at the latest cursor returns no events.
        assert await coordinator.read_events(turn_id, cursor) == []

    assert [event["seq"] for event in collected] == list(range(1, 51))
    # First batch scans 5 rows; each subsequent active batch scans 1 boundary + 5 new rows;
    # each idle poll scans 1 boundary row (5 + 9*6 + 10*1 = 69 vs 550 full-stream rows).
    assert client.total_rows_returned <= 80
    assert all(call_min != "-" for _, call_min, _, _ in client.xrange_calls[1:])


@pytest.mark.asyncio
@pytest.mark.parametrize("decode_responses", [False, True])
async def test_read_events_differential_oracle_core_cases(decode_responses: bool) -> None:
    client = _FakeRedisStreamClient(decode_responses=decode_responses)
    coordinator = RedisCoordinator("", client=client)

    # Empty turn
    assert await coordinator.read_events("turn-empty", 0) == []
    assert await coordinator.read_events("turn-empty", 5) == []

    # JSON type fidelity + negative cursor + cursor above max
    rich = {
        "type": "tool_result",
        "metadata": {
            "empty_list": [],
            "empty_obj": {},
            "null": None,
            "big_int": 2**53 + 1,
            "text": '中文 "seq":999 }',
        },
    }
    published = await coordinator.publish_event("turn-rich", rich)
    assert await coordinator.read_events("turn-rich", -10) == [published]
    assert await coordinator.read_events("turn-rich", 0) == [published]
    assert await coordinator.read_events("turn-rich", 1) == []
    assert await coordinator.read_events("turn-rich", 999) == []

    # Explicit seq=7 followed by automatic seq=8
    await coordinator.publish_event("turn-explicit", {"seq": 7, "items": []})
    await coordinator.publish_event("turn-explicit", {"items": []})
    for cursor in (0, 6, 7, 8):
        assert await coordinator.read_events("turn-explicit", cursor) == (
            await _reference_read_events(client, coordinator, "turn-explicit", cursor)
        )

    # Out-of-order backfill: 10, 5, 11, 7
    await coordinator.publish_event("turn-ooo", {"seq": 10, "content": "ten"})
    await coordinator.publish_event("turn-ooo", {"seq": 5, "content": "five"})
    await coordinator.publish_event("turn-ooo", {"seq": 11, "content": "eleven"})
    await coordinator.publish_event("turn-ooo", {"seq": 7, "content": "seven"})
    for cursor in (0, 4, 5, 6, 7, 9, 10, 11):
        assert await coordinator.read_events("turn-ooo", cursor) == (
            await _reference_read_events(client, coordinator, "turn-ooo", cursor)
        )

    # Long same-maximum backfill: 1000 followed by 1..50
    await coordinator.publish_event("turn-same-max", {"seq": 1000, "content": "top"})
    for seq in range(1, 51):
        await coordinator.publish_event("turn-same-max", {"seq": seq, "content": f"s-{seq}"})
    for cursor in (0, 10, 49, 50, 999, 1000):
        assert await coordinator.read_events("turn-same-max", cursor) == (
            await _reference_read_events(client, coordinator, "turn-same-max", cursor)
        )

    # Extreme sparse jump
    await coordinator.publish_event("turn-sparse", {"seq": 1, "content": "one"})
    await coordinator.publish_event("turn-sparse", {"seq": 1_000_000, "content": "million"})
    for cursor in (0, 1, 500_000, 1_000_000):
        assert await coordinator.read_events("turn-sparse", cursor) == (
            await _reference_read_events(client, coordinator, "turn-sparse", cursor)
        )


@pytest.mark.asyncio
async def test_read_events_immune_to_auxiliary_key_loss_and_stale_counter() -> None:
    client = _FakeRedisStreamClient(decode_responses=False)
    coordinator = RedisCoordinator("", client=client)

    # B-B2 repro: publish 1..10, delete event_seq, duplicate-publish seq=3 -> counter becomes 3
    events_1_to_10 = [
        await coordinator.publish_event("turn-stale-seq", {"content": f"e-{i}"})
        for i in range(1, 11)
    ]
    await client.delete(coordinator._key("event_seq", "turn-stale-seq"))
    assert await coordinator.publish_event("turn-stale-seq", events_1_to_10[2]) == events_1_to_10[2]
    assert client.strings[coordinator._key("event_seq", "turn-stale-seq")] == "3"
    assert await coordinator.read_events("turn-stale-seq", after_seq=3) == events_1_to_10[3:]

    # B-B1 repro: publish 1..5, delete event_payloads, publish 6 -> full prefix preserved
    first_five = [
        await coordinator.publish_event("turn-recreated-hash", {"content": f"e-{i}"})
        for i in range(1, 6)
    ]
    await client.delete(coordinator._key("event_payloads", "turn-recreated-hash"))
    sixth = await coordinator.publish_event("turn-recreated-hash", {"content": "e-6"})
    assert await coordinator.read_events("turn-recreated-hash", 0) == [*first_five, sixth]
    assert await coordinator.read_events("turn-recreated-hash", 2) == [*first_five[2:], sixth]

    # Duplicate seq in stream after payload_hash deletion preserves upstream stable order
    await client.delete(coordinator._key("event_payloads", "turn-dup-stream"))
    await coordinator.publish_event("turn-dup-stream", {"seq": 1, "content": "v1"})
    await client.delete(coordinator._key("event_payloads", "turn-dup-stream"))
    await coordinator.publish_event("turn-dup-stream", {"seq": 1, "content": "v2"})
    await coordinator.publish_event("turn-dup-stream", {"seq": 2, "content": "v3"})
    for cursor in (0, 1, 2):
        assert await coordinator.read_events("turn-dup-stream", cursor) == (
            await _reference_read_events(client, coordinator, "turn-dup-stream", cursor)
        )

    # B-B3 repro: stream deleted while auxiliary keys survive -> empty (stream authoritative)
    await coordinator.publish_event("turn-stream-gone", {"content": "gone"})
    await coordinator.read_events("turn-stream-gone", 0)  # warm cache
    await client.delete(coordinator._key("events", "turn-stream-gone"))
    assert await coordinator.read_events("turn-stream-gone", 0) == []
    assert await coordinator.read_events("turn-stream-gone", 1) == []


@pytest.mark.asyncio
async def test_read_events_detects_stream_recreation_and_rollback(tmp_path) -> None:
    """P0 continuity tests: same-ms recreation, lower-ID recreation, rollback, flush_terminal."""
    client = _FakeRedisStreamClient(decode_responses=False)
    coordinator = RedisCoordinator("", client=client)

    # 1. Same-millisecond stream recreation (1000-4 cached -> deleted -> recreated at 1000-0 seq=11)
    client.clock_ms = 1_000
    for i in range(1, 6):
        await coordinator.publish_event("turn-same-ms", {"content": f"e-{i}"})
    assert [e["seq"] for e in await coordinator.read_events("turn-same-ms", 0)] == [1, 2, 3, 4, 5]
    assert client.streams[coordinator._key("events", "turn-same-ms")][-1][0] == "1000-4"

    await client.delete(coordinator._key("events", "turn-same-ms"))
    # Keep clock at 1000 so recreated stream starts at 1000-0 < 1000-4 while event_seq=5 advances to 6
    ev6 = await coordinator.publish_event("turn-same-ms", {"content": "after-same-ms-recreate"})
    assert ev6["seq"] == 6
    assert client.streams[coordinator._key("events", "turn-same-ms")][0][0] == "1000-0"
    assert await coordinator.read_events("turn-same-ms", after_seq=5) == [ev6]

    # 2. Lower-ID stream recreation (clock moved backwards)
    client.clock_ms = 5_000
    await coordinator.publish_event("turn-lower-id", {"content": "old-1"})
    await coordinator.read_events("turn-lower-id", 0)
    await client.delete(coordinator._key("events", "turn-lower-id"))
    client.clock_ms = 2_000
    ev2 = await coordinator.publish_event("turn-lower-id", {"content": "new-2"})
    assert await coordinator.read_events("turn-lower-id", after_seq=1) == [ev2]

    # 3. History rollback followed by new IDs advancing beyond the old cached boundary
    client.clock_ms = 8_000
    for i in range(1, 5):
        await coordinator.publish_event("turn-rollback", {"content": f"orig-{i}"})
    assert [e["seq"] for e in await coordinator.read_events("turn-rollback", 0)] == [1, 2, 3, 4]
    # Simulate failover rollback replacing the stream with different entries passing 8000-3
    stream_key = coordinator._key("events", "turn-rollback")
    client.streams[stream_key] = [
        (
            "8000-0",
            {"seq": "1", "payload": json.dumps({"seq": 1, "turn_id": "turn-rollback", "c": "r1"})},
        ),
        (
            "8000-1",
            {"seq": "5", "payload": json.dumps({"seq": 5, "turn_id": "turn-rollback", "c": "r5"})},
        ),
        (
            "8000-3",
            {"seq": "6", "payload": json.dumps({"seq": 6, "turn_id": "turn-rollback", "c": "r6"})},
        ),
        (
            "8000-5",
            {"seq": "7", "payload": json.dumps({"seq": 7, "turn_id": "turn-rollback", "c": "r7"})},
        ),
    ]
    assert await coordinator.read_events("turn-rollback", after_seq=4) == (
        await _reference_read_events(client, coordinator, "turn-rollback", after_seq=4)
    )

    # 4. Positive-cursor TurnEventJournal.flush_terminal() after stream replacement
    store = SQLiteSessionStore(tmp_path / "flush_terminal.db")
    session = await store.ensure_session("flush-session")
    lease = TurnLease("turn-flush", session["id"], "worker-a", 1, 9_999_999_999.0)
    await store.begin_turn(
        session["id"],
        capability="chat",
        turn_id=lease.turn_id,
        owner_id=lease.owner_id,
        fencing_token=lease.fencing_token,
    )
    journal = TurnEventJournal(coordinator, store, lease, batch_size=10, flush_interval_seconds=60)
    client.clock_ms = 9_000
    await journal.publish({"type": "content", "content": "one"})
    await journal.publish({"type": "content", "content": "two"})
    await journal.flush()
    # Warm cache at seq=2 (stream_id 9000-1)
    assert [e["seq"] for e in await coordinator.read_events(lease.turn_id, 0)] == [1, 2]
    # Stream deleted & recreated in same ms (9000-0) with seq=3
    await client.delete(coordinator._key("events", lease.turn_id))
    await coordinator.publish_event(lease.turn_id, {"type": "content", "content": "three"})
    flushed = await journal.flush_terminal()
    assert flushed == 1
    assert [e["seq"] for e in await store.get_events(lease.turn_id)] == [1, 2, 3]


@pytest.mark.asyncio
async def test_read_events_compaction_and_lru_memory_bounds() -> None:
    """P1 bound tests: 32,000-event cold scan <= 128 checkpoints, LRU <= 1024 turns."""
    client = _FakeRedisStreamClient(decode_responses=False)
    coordinator = RedisCoordinator("", client=client)

    # Populate 32,000 events directly into the stream for a fast single cold scan
    stream_key = coordinator._key("events", "turn-huge")
    client.streams[stream_key] = [
        (f"{10_000 + i}-0", {"seq": str(i), "payload": f'{{"seq":{i},"turn_id":"turn-huge"}}'})
        for i in range(1, 32_001)
    ]
    events = await coordinator.read_events("turn-huge", 0)
    assert len(events) == 32_000
    assert (
        len(coordinator._stream_checkpoints["turn-huge"]) <= coordinator._MAX_CHECKPOINTS_PER_TURN
    )

    # Idle read preserves bound and scans only the boundary row
    client.xrange_calls.clear()
    assert await coordinator.read_events("turn-huge", 32_000) == []
    assert (
        len(coordinator._stream_checkpoints["turn-huge"]) <= coordinator._MAX_CHECKPOINTS_PER_TURN
    )
    assert client.xrange_calls[-1][3] == 1

    # Cursor below earliest retained checkpoint falls back safely without omission
    small_client = _FakeRedisStreamClient(decode_responses=False)
    small_coord = RedisCoordinator("", client=small_client)
    for i in range(1, 101):
        await small_coord.publish_event("turn-below-first", {"content": f"e-{i}"})
    await small_coord.read_events("turn-below-first", 0)
    small_client.xrange_calls.clear()
    got = await small_coord.read_events("turn-below-first", after_seq=10)
    assert len(got) == 90
    assert got[0]["seq"] == 11
    assert small_client.xrange_calls[-1][1] == "-"

    # LRU eviction keeps tracked turns bounded
    lru_client = _FakeRedisStreamClient(decode_responses=False)
    lru_coord = RedisCoordinator("", client=lru_client)
    lru_coord._MAX_TRACKED_TURNS = 8
    for idx in range(15):
        tid = f"turn-lru-{idx}"
        await lru_coord.publish_event(tid, {"content": "x"})
        await lru_coord.read_events(tid, 0)
    assert len(lru_coord._stream_checkpoints) == 8
    assert "turn-lru-0" not in lru_coord._stream_checkpoints
    assert "turn-lru-14" in lru_coord._stream_checkpoints
    # Evicted turn still replays cleanly
    assert len(await lru_coord.read_events("turn-lru-0", 0)) == 1


@pytest.mark.asyncio
async def test_read_events_concurrent_cache_ordering_reset_and_close() -> None:
    """P1 concurrency tests: delayed full scan, delayed empty scan, reset, and close."""
    # 1. Delayed older non-empty full scan finishes after newer incremental read
    client = _FakeRedisStreamClient(decode_responses=False)
    coordinator = RedisCoordinator("", client=client)
    for i in range(1, 6):
        await coordinator.publish_event("turn-conc-1", {"content": f"e-{i}"})
    await coordinator.read_events("turn-conc-1", 0)  # warm up to seq=5

    gate_a_entered = asyncio.Event()
    gate_a_release = asyncio.Event()

    async def hook_delay_full(_name: str, call_min: str, _call_max: str) -> None:
        if call_min == "-" and not gate_a_entered.is_set():
            gate_a_entered.set()
            await gate_a_release.wait()

    client.xrange_hook = hook_delay_full
    # Snapshot current stream state BEFORE releasing A: publish 6..10 while A is paused?
    # Note: our hook runs before slicing client.streams, so instead capture a delayed snapshot:
    orig_xrange = client.xrange
    first_full_done = False

    async def delayed_snapshot_xrange(name: str, min: str = "-", max: str = "+"):  # noqa: A002
        nonlocal first_full_done
        result = await orig_xrange(name, min=min, max=max)
        if min == "-" and not first_full_done:
            first_full_done = True
            gate_a_entered.set()
            await gate_a_release.wait()
        return result

    client.xrange_hook = None
    client.xrange = delayed_snapshot_xrange  # type: ignore[method-assign]

    task_a = asyncio.create_task(coordinator.read_events("turn-conc-1", 0))
    await asyncio.wait_for(gate_a_entered.wait(), timeout=2)
    for i in range(6, 11):
        await coordinator.publish_event("turn-conc-1", {"content": f"e-{i}"})
    assert [e["seq"] for e in await coordinator.read_events("turn-conc-1", 5)] == [6, 7, 8, 9, 10]
    tip_before = coordinator._stream_checkpoints["turn-conc-1"][-1].max_seq
    assert tip_before == 10

    gate_a_release.set()
    res_a = await asyncio.wait_for(task_a, timeout=2)
    assert [e["seq"] for e in res_a] == [1, 2, 3, 4, 5]
    # Cache must NOT regress from 10 back to 5!
    assert coordinator._stream_checkpoints["turn-conc-1"][-1].max_seq == 10
    client.xrange = orig_xrange  # type: ignore[method-assign]
    client.xrange_calls.clear()
    assert await coordinator.read_events("turn-conc-1", 10) == []
    assert client.xrange_calls[-1][1] != "-"

    # 2. Delayed empty full scan finishes after populated read
    client2 = _FakeRedisStreamClient(decode_responses=False)
    coord2 = RedisCoordinator("", client=client2)
    orig_xrange2 = client2.xrange
    empty_entered = asyncio.Event()
    empty_release = asyncio.Event()
    delayed_empty = False

    async def delayed_empty_xrange(name: str, min: str = "-", max: str = "+"):  # noqa: A002
        nonlocal delayed_empty
        result = await orig_xrange2(name, min=min, max=max)
        if min == "-" and not delayed_empty and result == []:
            delayed_empty = True
            empty_entered.set()
            await empty_release.wait()
        return result

    client2.xrange = delayed_empty_xrange  # type: ignore[method-assign]
    task_empty = asyncio.create_task(coord2.read_events("turn-conc-2", 0))
    await asyncio.wait_for(empty_entered.wait(), timeout=2)
    await coord2.publish_event("turn-conc-2", {"content": "arrived"})
    assert len(await coord2.read_events("turn-conc-2", 0)) == 1
    assert "turn-conc-2" in coord2._stream_checkpoints

    empty_release.set()
    assert await asyncio.wait_for(task_empty, timeout=2) == []
    # Populated cache must survive delayed empty full scan!
    assert "turn-conc-2" in coord2._stream_checkpoints
    assert coord2._stream_checkpoints["turn-conc-2"][-1].max_seq == 1

    # 3. Reset during in-flight incremental read: old generation cannot repopulate cache
    client3 = _FakeRedisStreamClient(decode_responses=False)
    coord3 = RedisCoordinator("", client=client3)
    client3.clock_ms = 20_000
    await coord3.publish_event("turn-conc-3", {"content": "e-1"})
    await coord3.read_events("turn-conc-3", 0)
    await coord3.publish_event("turn-conc-3", {"content": "e-2"})

    inc_entered = asyncio.Event()
    inc_release = asyncio.Event()
    orig_xrange3 = client3.xrange
    inc_delayed = False

    async def delayed_inc_xrange(name: str, min: str = "-", max: str = "+"):  # noqa: A002
        nonlocal inc_delayed
        result = await orig_xrange3(name, min=min, max=max)
        if min != "-" and not inc_delayed:
            inc_delayed = True
            inc_entered.set()
            await inc_release.wait()
        return result

    client3.xrange = delayed_inc_xrange  # type: ignore[method-assign]
    task_inc = asyncio.create_task(coord3.read_events("turn-conc-3", 1))
    await asyncio.wait_for(inc_entered.wait(), timeout=2)
    # Concurrent stream wipe + read triggers continuity-mismatch reset (bumps _cache_epoch)
    await client3.delete(
        client3._key if hasattr(client3, "_key") else coord3._key("events", "turn-conc-3")
    )
    assert await coord3.read_events("turn-conc-3", 1) == []
    assert "turn-conc-3" not in coord3._stream_checkpoints

    inc_release.set()
    await asyncio.wait_for(task_inc, timeout=2)
    assert "turn-conc-3" not in coord3._stream_checkpoints

    # 4. close() during in-flight read leaves cache cleared
    client4 = _FakeRedisStreamClient(decode_responses=False)
    coord4 = RedisCoordinator("", client=client4)
    await coord4.publish_event("turn-conc-4", {"content": "e-1"})
    close_entered = asyncio.Event()
    close_release = asyncio.Event()
    orig_xrange4 = client4.xrange

    async def delayed_close_xrange(name: str, min: str = "-", max: str = "+"):  # noqa: A002
        result = await orig_xrange4(name, min=min, max=max)
        if not close_entered.is_set():
            close_entered.set()
            await close_release.wait()
        return result

    client4.xrange = delayed_close_xrange  # type: ignore[method-assign]
    task_close = asyncio.create_task(coord4.read_events("turn-conc-4", 0))
    await asyncio.wait_for(close_entered.wait(), timeout=2)
    await coord4.close()
    close_release.set()
    await asyncio.wait_for(task_close, timeout=2)
    assert coord4._stream_checkpoints == {}


@pytest.mark.asyncio
async def test_read_events_stream_id_validation_and_error_mapping() -> None:
    """P2 tests: canonical numeric Stream IDs, malformed IDs skip caching, errors wrapped."""
    assert _parse_stream_id("0-1") == (0, 1)
    assert _parse_stream_id("9-99") < _parse_stream_id("10-0")  # type: ignore[operator]
    assert _parse_stream_id("1000-9") < _parse_stream_id("1000-10")  # type: ignore[operator]
    assert _parse_stream_id("1000-10") < _parse_stream_id("1001-0")  # type: ignore[operator]
    assert _parse_stream_id("18446744073709551615-18446744073709551615") == (
        18446744073709551615,
        18446744073709551615,
    )
    for bad in ("10--1", "+10-2", "10- 2", "10", "", "abc-1", "-1-0", "1-²"):
        assert _parse_stream_id(bad) is None

    # Non-canonical stream ID from mock still replays valid events without caching
    class _MalformedIdClient:
        async def xrange(self, _name: str, min: str = "-", max: str = "+"):  # noqa: A002
            return [(b"not-a-valid-id", {b"seq": b"1", b"payload": b'{"seq":1,"content":"ok"}'})]

    coord = RedisCoordinator("", client=_MalformedIdClient())
    assert await coord.read_events("turn-bad-id", 0) == [{"seq": 1, "content": "ok"}]
    assert "turn-bad-id" not in coord._stream_checkpoints

    # Redis client failure wraps in CoordinationUnavailableError with __cause__
    failing_client = _FakeRedisStreamClient(decode_responses=False)
    failing_coord = RedisCoordinator("", client=failing_client)
    cause = ConnectionError("redis down")
    failing_client.xrange_error = cause
    with pytest.raises(CoordinationUnavailableError, match="Redis event replay failed") as exc_info:
        await failing_coord.read_events("turn-err", 0)
    assert exc_info.value.__cause__ is cause


@pytest.mark.asyncio
async def test_read_events_defers_payload_decoding_for_skipped_entries() -> None:
    """Verify coordinator-level _decode skips payloads whose seq <= cursor."""
    client = _FakeRedisStreamClient(decode_responses=False)
    coordinator = RedisCoordinator("", client=client)
    stream_key = coordinator._key("events", "turn-deferred")
    # Put raw non-UTF-8 bytes in skipped entries' payloads — must NOT be decoded when seq <= 2.
    client.streams[stream_key] = []

    class _RawBytesClient:
        async def xrange(self, _name: str, min: str = "-", max: str = "+"):  # noqa: A002
            return [
                (b"1000-0", {b"seq": b"1", b"payload": b"\xff\xfeinvalid"}),
                (b"1000-1", {b"seq": b"2", b"payload": b"\xff\xfeinvalid"}),
                (b"1000-2", {b"seq": b"3", b"payload": b'{"seq":3,"content":"valid"}'}),
            ]

    raw_coord = RedisCoordinator("", client=_RawBytesClient())
    assert await raw_coord.read_events("turn-deferred", after_seq=2) == [
        {"seq": 3, "content": "valid"}
    ]
    assert _decode(b"ok") == "ok"

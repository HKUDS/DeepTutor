"""Failure-branch tests for the PocketBase session store (audit gap #13).

Covers the three arms of the coverage card in
``evidence/coverage-2026-10-02/top15-gaps.md`` (item 13):

1. write/upsert degradation — every failing backend write must return the
   documented sentinel (``False`` / ``0`` / ``[]`` / ``None``) instead of
   raising, a failed write must leave the stored row untouched, and a retry
   after the backend recovers must succeed. One test pins the known
   silent-orphan risk in ``add_message`` for the fix card.
2. missing-field defaults — rows written by older PocketBase schemas (no
   title/status/preferences/JSON columns) must read back with the same
   defaults the SQLite backend guarantees.
3. list pagination boundaries — offset clamping, the page+1 skip fetch,
   recycle-bin ordering slices, and the defensive soft-delete re-check.

The real ``pocketbase`` package is not a test dependency; these tests stand up
the same in-memory fake used by ``test_pocketbase_isolation.py`` plus a flaky
wrapper that raises once on named ``<collection>.<op>`` calls.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace

import pytest

from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.services.session.pocketbase_store import (
    PocketBaseSessionStore,
    _json_loads,
    _to_float,
)
from deeptutor.services.session.protocol import ActiveTurnConflict

pytestmark = pytest.mark.asyncio

_CLAUSE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')


@contextmanager
def as_user(uid: str, *, role: str = "user"):
    scope = UserScope(kind=role, user_id=uid, root=Path("/tmp") / uid)  # noqa: S108
    token = set_current_user(CurrentUser(id=uid, username=uid, role=role, scope=scope))
    try:
        yield
    finally:
        reset_current_user(token)


class _Record:
    def __init__(self, pb_id: str, data: dict) -> None:
        self.id = pb_id
        for key, value in data.items():
            setattr(self, key, value)


class _Result:
    def __init__(self, items: list[_Record], total_items: int) -> None:
        self.items = items
        self.total_items = total_items


class _Collection:
    """In-memory stand-in for a PocketBase collection (equality filters only)."""

    def __init__(self) -> None:
        self._rows: list[_Record] = []
        self._seq = 0

    def _matches(self, record: _Record, query_params: dict | None) -> bool:
        flt = (query_params or {}).get("filter") or ""
        workspace = re.search(r'preferences_json\.workspace_id=("(?:\\.|[^"\\])*"|null)', flt)
        if workspace:
            expected = json.loads(workspace.group(1)) or ""
            prefs = getattr(record, "preferences_json", {}) or {}
            if isinstance(prefs, str):
                prefs = json.loads(prefs)
            if (prefs.get("workspace_id") or "") != expected:
                return False
            flt = re.sub(r'preferences_json\.workspace_id=("(?:\\.|[^"\\])*"|null)', "", flt)
        role_pair = '(role="user" || role="assistant")'
        if role_pair in flt:
            if str(getattr(record, "role", "")) not in {"user", "assistant"}:
                return False
            flt = flt.replace(role_pair, "")
        contains = re.search(r"content~(\"(?:\\.|[^\"])*\")", flt)
        if contains is not None:
            needle = json.loads(contains.group(1))
            if needle.casefold() not in str(getattr(record, "content", "")).casefold():
                return False
            flt = flt.replace(contains.group(0), "")
        for field, expected in _CLAUSE.findall(flt):
            if str(getattr(record, field, "")) != expected:
                return False
        return True

    def create(self, data: dict) -> _Record:
        self._seq += 1
        record = _Record(f"pb{self._seq:04d}", data)
        self._rows.append(record)
        return record

    def get_full_list(self, query_params: dict | None = None) -> list[_Record]:
        matched = [r for r in self._rows if self._matches(r, query_params)]
        sort = str((query_params or {}).get("sort") or "")
        if sort:
            for part in reversed(sort.split(",")):
                field = part.lstrip("-")
                matched.sort(
                    key=lambda record: getattr(
                        record, field, record.id if field == "created" else 0
                    ),
                    reverse=part.startswith("-"),
                )
        return matched

    def get_list(self, page: int, per_page: int, query_params: dict | None = None) -> _Result:
        matched = self.get_full_list(query_params)
        start = (page - 1) * per_page
        return _Result(matched[start : start + per_page], len(matched))

    def update(self, pb_id: str, data: dict) -> _Record:
        record = next(r for r in self._rows if r.id == pb_id)
        for key, value in data.items():
            setattr(record, key, value)
        return record

    def get_one(self, pb_id: str) -> _Record:
        return next(row for row in self._rows if row.id == pb_id)

    def delete(self, pb_id: str) -> None:
        self._rows = [r for r in self._rows if r.id != pb_id]


class _FlakyCollection:
    """Delegates to a real collection; popped ``<name>.<op>`` keys raise once."""

    def __init__(self, name: str, inner: _Collection, failures: dict[str, Exception]) -> None:
        self._name = name
        self._inner = inner
        self._failures = failures

    def _gate(self, op: str, *args, **kwargs):
        exc = self._failures.pop(f"{self._name}.{op}", None)
        if exc is not None:
            raise exc
        return getattr(self._inner, op)(*args, **kwargs)

    def create(self, data: dict) -> _Record:
        return self._gate("create", data)

    def update(self, pb_id: str, data: dict) -> _Record:
        return self._gate("update", pb_id, data)

    def delete(self, pb_id: str) -> None:
        return self._gate("delete", pb_id)

    def get_one(self, pb_id: str) -> _Record:
        return self._gate("get_one", pb_id)

    def get_full_list(self, query_params: dict | None = None) -> list[_Record]:
        return self._gate("get_full_list", query_params)

    def get_list(self, page: int, per_page: int, query_params: dict | None = None) -> _Result:
        return self._gate("get_list", page, per_page, query_params)


class _FakeClient:
    def __init__(self) -> None:
        self._collections: dict[str, _Collection] = {}

    def collection(self, name: str) -> _Collection:
        return self._collections.setdefault(name, _Collection())


class _FlakyClient(_FakeClient):
    """Fake client whose named ``<collection>.<op>`` calls fail exactly once.

    Clearing ``failures`` (or letting the gate pop the key) simulates the
    backend recovering, so tests can exercise retry-after-failure.
    """

    def __init__(self, failures: dict[str, Exception] | None = None) -> None:
        super().__init__()
        self.failures: dict[str, Exception] = failures or {}

    def collection(self, name: str):
        inner = super().collection(name)
        if any(key.startswith(f"{name}.") for key in self.failures):
            return _FlakyCollection(name, inner, self.failures)
        return inner


def _install_client(monkeypatch, failures: dict[str, Exception] | None = None) -> _FlakyClient:
    client = _FlakyClient(failures)
    monkeypatch.setattr(
        "deeptutor.services.pocketbase_client.get_pb_client", lambda: client, raising=True
    )
    return client


@pytest.fixture
def fake_pb(monkeypatch) -> _FlakyClient:
    return _install_client(monkeypatch)


@pytest.fixture
def flaky_pb(monkeypatch):
    def install(failures: dict[str, Exception]) -> _FlakyClient:
        return _install_client(monkeypatch, failures)

    return install


# ----------------------------------------------------------------------
# 1. Upsert / write degradation — soft-fail contract, then retry succeeds
# ----------------------------------------------------------------------


async def test_update_session_title_fails_soft_then_retry_succeeds(flaky_pb) -> None:
    client = flaky_pb({"sessions.update": ConnectionError("pb down")})
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(title="orig", session_id="s_title")
        assert await store.update_session_title("s_title", "renamed") is False
        client.failures.clear()  # backend recovers
        assert await store.update_session_title("s_title", "renamed") is True
        session = await store.get_session("s_title")
    assert session is not None and session["title"] == "renamed"


async def test_update_summary_degrades_to_false_and_keeps_old_value(flaky_pb) -> None:
    client = flaky_pb({"sessions.update": ConnectionError("pb down")})
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_sum")
        assert await store.update_summary("s_sum", "summary text", 3) is False
        session = await store.get_session("s_sum")
    assert session is not None
    assert session["compressed_summary"] == ""
    assert session["summary_up_to_msg_id"] == 0


async def test_update_session_preferences_preserves_existing_on_failure(flaky_pb) -> None:
    client = flaky_pb({"sessions.update": ConnectionError("pb down")})
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_pref")
        assert await store.update_session_preferences("s_pref", {"pinned": True}) is False
        session = await store.get_session("s_pref")
    assert session is not None
    assert "pinned" not in session["preferences"]
    [row] = client.collection("sessions").get_full_list()
    assert row.preferences_json.get("pinned") is None


async def test_add_message_returns_zero_when_create_fails(flaky_pb) -> None:
    client = flaky_pb({"messages.create": ConnectionError("pb down")})
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_msg")
        assert await store.add_message("s_msg", "user", "hello") == 0
    assert client.collection("messages").get_full_list() == []


async def test_add_message_touch_failure_orphans_persisted_row(flaky_pb) -> None:
    """Pins the silent-orphan risk named by the audit card.

    ``add_message`` persists the message row before stamping the session; when
    the stamp fails the caller still sees the ``0`` sentinel while the row
    lives on in the backend. A fix that cleans up the orphan row must update
    this assertion together with its own regression test.
    """
    client = flaky_pb({"sessions.update": ConnectionError("pb down")})
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_orphan")
        [session_row] = client.collection("sessions").get_full_list()
        stamped_at = session_row.session_updated_at
        assert await store.add_message("s_orphan", "user", "hello") == 0
    rows = client.collection("messages").get_full_list()
    assert len(rows) == 1
    assert rows[0].content == "hello"
    assert session_row.session_updated_at == stamped_at


async def test_recycle_bin_writes_degrade_to_false_then_retry(flaky_pb) -> None:
    client = flaky_pb({"sessions.update": ConnectionError("pb down")})
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_bin")
        assert await store.soft_delete_session("s_bin") is False
        client.failures.clear()
        assert await store.soft_delete_session("s_bin") is True
        client.failures["sessions.update"] = ConnectionError("pb down")
        assert await store.restore_session("s_bin") is False
        client.failures.clear()
        assert await store.restore_session("s_bin") is True
        client.failures["sessions.delete"] = ConnectionError("pb down")
        assert await store.soft_delete_session("s_bin") is True
        assert await store.hard_delete_session("s_bin") is False
        [row] = client.collection("sessions").get_full_list()
    assert bool(row.deleted_at)


async def test_delete_session_degrades_and_preserves_every_row(flaky_pb) -> None:
    client = flaky_pb({"messages.delete": ConnectionError("pb down")})
    store = PocketBaseSessionStore()
    with as_user("alice"):
        session = await store.create_session(session_id="s_del")
        await store.add_message(session["id"], "user", "keep me")
        assert await store.delete_session("s_del") is False
        client.failures["messages.delete"] = ConnectionError("pb down")
        with pytest.raises(ConnectionError, match="pb down"):
            await store.delete_session("s_del", raise_on_error=True)
        assert await store.delete_session("missing", raise_on_error=True) is False
    assert len(client.collection("sessions").get_full_list()) == 1
    assert len(client.collection("messages").get_full_list()) == 1


async def test_session_reads_degrade_to_empty_when_backend_fails(flaky_pb) -> None:
    flaky_pb(
        {
            "sessions.get_full_list": ConnectionError("pb down"),
            "sessions.get_list": ConnectionError("pb down"),
        }
    )
    store = PocketBaseSessionStore()
    with as_user("alice"):
        assert await store.get_session("s_any") is None
        assert await store.list_sessions() == []
        assert await store.list_deleted_sessions() == []
        assert await store.search_sessions("anything") == {"sessions": [], "total": 0}


async def test_message_reads_degrade_to_empty_when_backend_fails(flaky_pb) -> None:
    flaky_pb(
        {
            "messages.get_full_list": ConnectionError("pb down"),
            "messages.get_list": ConnectionError("pb down"),
        }
    )
    store = PocketBaseSessionStore()
    with as_user("alice"):
        session = await store.create_session(session_id="s_reads")
        assert await store.get_messages(session["id"]) == []
        assert await store.get_last_message(session["id"]) is None
        [summary] = await store.get_session_summaries([session["id"]])
    assert summary["message_count"] == 0
    assert summary["last_message"] == ""


@pytest.mark.parametrize("role", [None, "user", "system"])
async def test_get_last_message_reads_only_one_row(fake_pb, monkeypatch, role) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        session = await store.create_session(session_id="s_latest")
        await store.add_message(session["id"], "user", "older question")
        user_id = await store.add_message(
            session["id"], "user", "latest question", metadata={"saved": True}
        )
        assistant_id = await store.add_message(session["id"], "assistant", "latest answer")
        other = await store.create_session(session_id="s_other")
        await store.add_message(other["id"], "assistant", "another session")

        messages = fake_pb.collection("messages")
        original_get_list = messages.get_list
        reads = []

        def get_list(page, per_page, query_params=None):
            reads.append((page, per_page, dict(query_params or {})))
            return original_get_list(page, per_page, query_params)

        monkeypatch.setattr(messages, "get_list", get_list)
        last = await store.get_last_message(session["id"], role=role)

    expected_filter = 'session_id="s_latest"'
    if role:
        expected_filter += f' && role="{role}"'
    assert reads == [(1, 1, {"filter": expected_filter, "sort": "-msg_created_at,-created,-id"})]
    if role == "system":
        assert last is None
    else:
        assert last is not None
        assert last["id"] == (user_id if role == "user" else assistant_id)
        assert last["content"] == ("latest question" if role == "user" else "latest answer")
        if role == "user":
            assert last["metadata"] == {"saved": True}


async def test_tied_message_order_is_consistent_across_readers(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_tied")
        # Deliberately disagree with both insertion order and id-only ordering.
        for mid, created in [("bb", 101), ("zz", 100), ("aa", 101)]:
            fake_pb.collection("messages").create(
                {
                    "id": mid,
                    "session_id": "s_tied",
                    "role": "user",
                    "content": f"message {mid}",
                    "msg_created_at": 123.0,
                    "created": created,
                }
            )

        for read in (store.get_messages, store.get_messages_for_sources):
            assert [row["id"] for row in await read("s_tied")] == ["zz", "aa", "bb"]
        assert (await store.get_last_message("s_tied"))["id"] == "bb"
        assert (await store.get_last_message("s_tied", role="user"))["id"] == "bb"
        [summary] = await store.get_session_summaries(["s_tied"])
        assert summary["last_message"] == "message bb"
        [match] = (await store.search_sessions("message"))["sessions"]
        assert match["match_message_id"] == "bb"
        assert match["last_message"] == "message bb"


async def test_message_writes_preserve_order_with_a_frozen_clock(fake_pb, monkeypatch) -> None:
    monkeypatch.setattr(
        "deeptutor.services.session.pocketbase_store.time", SimpleNamespace(time=lambda: 123.0)
    )
    store = PocketBaseSessionStore()
    with as_user("alice"):
        session = await store.create_session(session_id="s_tick")
        for content in ("first", "second", "third"):
            await store.add_message(session["id"], "user", content)

        first, second, third = fake_pb.collection("messages").get_full_list()
        first.created = second.created = third.created = 123.0
        first.id = "zzz"
        last = await store.get_last_message(session["id"])
        assert last["content"] == "third"
        assert first.msg_created_at < second.msg_created_at < third.msg_created_at


async def test_get_last_message_does_not_read_another_users_messages(fake_pb, monkeypatch) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_private")
        await store.add_message("s_private", "user", "private question")

    def unexpected_read(*args, **kwargs):
        pytest.fail("An inaccessible session must not query its messages")

    monkeypatch.setattr(fake_pb.collection("messages"), "get_list", unexpected_read)
    monkeypatch.setattr(fake_pb.collection("messages"), "get_full_list", unexpected_read)
    with as_user("bob"):
        assert await store.get_last_message("s_private") is None


async def test_turn_event_reads_degrade_to_empty_when_backend_fails(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        session = await store.create_session(session_id="s_evt")
        turn = await store.begin_turn(session["id"])
        assert len(await store.append_events(turn["id"], [{"type": "delta"}])) == 1
        fake_pb.failures["turn_events.get_full_list"] = ConnectionError("pb down")
        assert await store.get_turn_events(turn["id"]) == []


async def test_append_events_retry_is_idempotent(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        session = await store.create_session(session_id="s_idem")
        turn = await store.begin_turn(session["id"])
        batch = [
            {
                "seq": 1,
                "type": "delta",
                "source": "llm",
                "stage": "answer",
                "content": "hi",
                "metadata": {},
                "timestamp": 100.0,
            }
        ]
        first = await store.append_events(turn["id"], batch)
        retry = await store.append_events(turn["id"], batch)
        [row] = fake_pb.collection("turn_events").get_full_list()
    assert first[0]["seq"] == 1
    assert retry == first
    assert row.seq == 1
    assert row.event_timestamp == 100.0


async def test_append_events_conflicting_retry_raises(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        session = await store.create_session(session_id="s_conflict")
        turn = await store.begin_turn(session["id"])
        await store.append_events(turn["id"], [{"seq": 1, "type": "delta", "content": "a"}])
        with pytest.raises(ValueError, match="Turn event conflict"):
            await store.append_events(turn["id"], [{"seq": 1, "type": "delta", "content": "b"}])
    assert len(fake_pb.collection("turn_events").get_full_list()) == 1


async def test_append_events_with_stale_fencing_token_raises(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        session = await store.create_session(session_id="s_lease")
        turn = await store.begin_turn(session["id"])
        with pytest.raises(RuntimeError, match="lease lost"):
            await store.append_events(turn["id"], [{"type": "delta"}], fencing_token=99)
    assert fake_pb.collection("turn_events").get_full_list() == []


# ----------------------------------------------------------------------
# 2. Missing-field defaults at the read boundary
# ----------------------------------------------------------------------


async def test_session_reads_fill_defaults_for_missing_fields(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        fake_pb.collection("sessions").create({"session_id": "s_min", "user_id": "alice"})
        session = await store.get_session("s_min")
    assert session is not None
    assert session["session_id"] == "s_min"
    assert session["title"] == "New conversation"
    assert session["status"] == "idle"
    assert session["capability"] == ""
    assert session["compressed_summary"] == ""
    assert session["summary_up_to_msg_id"] == 0
    assert session["preferences"] == {}
    assert session["active_turn_id"] == ""
    assert session["is_deleted"] is False
    assert session["deleted_at"] is None
    assert session["created_at"] > 0
    assert session["updated_at"] > 0


async def test_legacy_empty_deleted_at_reads_as_not_deleted(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        fake_pb.collection("sessions").create(
            {"session_id": "s_legacy", "user_id": "alice", "deleted_at": ""}
        )
        session = await store.get_session("s_legacy")
    assert session is not None
    assert session["is_deleted"] is False
    assert session["deleted_at"] is None


async def test_message_reads_fill_defaults_for_missing_fields(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        fake_pb.collection("sessions").create({"session_id": "s_mmin", "user_id": "alice"})
        fake_pb.collection("messages").create({"session_id": "s_mmin", "role": "user"})
        [message] = await store.get_messages("s_mmin")
    assert message["content"] == ""
    assert message["capability"] == ""
    assert message["events"] == []
    assert message["attachments"] == []
    assert message["metadata"] == {}
    assert message["created_at"] == 0.0
    assert "parent_message_id" not in message


def test_json_loads_tolerates_missing_and_corrupt_values() -> None:
    assert _json_loads(None, []) == []
    assert _json_loads("", {}) == {}
    assert _json_loads("not json", {"a": 1}) == {"a": 1}
    assert _json_loads('{"ok": true}', {}) == {"ok": True}
    assert _json_loads({"a": 1}, {}) == {"a": 1}
    assert _json_loads([1, 2], []) == [1, 2]


def test_to_float_tolerates_missing_and_corrupt_values() -> None:
    assert _to_float(None) == 0.0
    assert _to_float(None, 5.0) == 5.0
    assert _to_float("junk") == 0.0
    assert _to_float(7) == 7.0
    iso = _to_float("2026-10-02T00:00:00Z")
    assert iso > 0
    assert _to_float("2026-10-02T00:00:00+00:00") == iso


# ----------------------------------------------------------------------
# 3. List pagination boundaries
# ----------------------------------------------------------------------


async def test_list_sessions_offset_beyond_total_returns_empty(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        for i in range(3):
            await store.create_session(session_id=f"pg-{i}")
        assert await store.list_sessions(limit=5, offset=10) == []


async def test_list_sessions_clamps_zero_limit_and_negative_offset(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        for i in range(4):
            await store.create_session(session_id=f"clamp-{i}")
        one = await store.list_sessions(limit=0, offset=-3)
        full = await store.list_sessions(limit=10)
    assert len(one) == 1
    assert [row["session_id"] for row in one] == [row["session_id"] for row in full[:1]]


async def test_list_sessions_page_boundaries_match_full_listing(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        for i in range(5):
            await store.create_session(session_id=f"edge-{i}")
        full = await store.list_sessions(limit=20)
        mid = await store.list_sessions(limit=2, offset=1)
        tail = await store.list_sessions(limit=2, offset=4)
        beyond = await store.list_sessions(limit=2, offset=6)
    ids = [row["session_id"] for row in full]
    assert [row["session_id"] for row in mid] == ids[1:3]
    assert [row["session_id"] for row in tail] == ids[4:6]
    assert beyond == []


async def test_list_deleted_sessions_orders_and_paginates(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        for i in range(4):
            await store.create_session(session_id=f"bin-{i}")
        rows = fake_pb.collection("sessions").get_full_list()
        for i, row in enumerate(rows):
            row.deleted_at = 1000.0 + i
        page = await store.list_deleted_sessions(limit=2, offset=1)
        beyond = await store.list_deleted_sessions(limit=2, offset=10)
    assert [row["session_id"] for row in page] == ["bin-2", "bin-1"]
    assert beyond == []


async def test_list_sessions_defensively_hides_soft_deleted_rows(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_live")
        await store.create_session(session_id="s_gone")
        assert await store.soft_delete_session("s_gone") is True
        listed = await store.list_sessions(limit=10)
    assert {row["session_id"] for row in listed} == {"s_live"}


async def test_search_sessions_offset_beyond_total_keeps_count(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        for sid in ("q-1", "q-2"):
            await store.create_session(title="Riemann hypothesis", session_id=sid)
        await store.create_session(title="Other topic", session_id="q-3")
        result = await store.search_sessions("riemann", limit=1, offset=5)
    assert result == {"sessions": [], "total": 2}


def test_preference_lock_is_shared_across_event_loops(fake_pb) -> None:
    store = PocketBaseSessionStore()

    async def lock_for(session_id: str):
        return store._prefs_lock(session_id, "alice")

    with as_user("alice"):
        first = asyncio.run(lock_for("s_shared"))
        second = asyncio.run(lock_for("s_shared"))

    assert first is second
    assert isinstance(first, type(threading.Lock()))


def test_two_event_loops_preserve_distinct_preference_keys(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        asyncio.run(store.create_session(title="race", session_id="s_race"))
        asyncio.run(store.update_session_preferences("s_race", {"seed": 1}))

    collection = fake_pb.collection("sessions")
    original_update = collection.update

    def slow_update(pb_id: str, data: dict):
        # Window in which an unserialized read-modify-write would overwrite the
        # other writer's whole preferences document.
        time.sleep(0.05)
        return original_update(pb_id, data)

    collection.update = slow_update
    barrier = threading.Barrier(2)

    def write(marker: str) -> None:
        with as_user("alice"):
            barrier.wait(timeout=10)
            asyncio.run(store.update_session_preferences("s_race", {marker: True}))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(write, key) for key in ("from_a", "from_b")]
        for future in futures:
            future.result(timeout=30)

    with as_user("alice"):
        session = asyncio.run(store.get_session("s_race"))
    assert session is not None
    assert session["preferences"]["from_a"] is True
    assert session["preferences"]["from_b"] is True


async def _run_in_two_event_loops(first, second) -> None:
    barrier = threading.Barrier(2)

    def worker(coro_factory):
        def run():
            with as_user("alice"):
                barrier.wait(timeout=10)
                asyncio.run(coro_factory())

        return run

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker(first)), pool.submit(worker(second))]
        for future in futures:
            future.result(timeout=30)


async def test_cross_loop_detach_wins_over_a_backfill(fake_pb) -> None:
    from deeptutor.services.session.thread_attribution import (
        BACKFILL_ATTEMPTED_KEY,
        TUTOR_SOURCE_KEY,
    )

    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(title="thread", session_id="s_race_detach")
        await store.update_session_preferences("s_race_detach", {"seed": 1})

    collection = fake_pb.collection("sessions")
    original_update = collection.update

    def slow_update(pb_id: str, data: dict):
        time.sleep(0.05)
        return original_update(pb_id, data)

    collection.update = slow_update

    async def backfill():
        await store.update_session_preferences_if_unset(
            "s_race_detach",
            {TUTOR_SOURCE_KEY: 7, BACKFILL_ATTEMPTED_KEY: True},
            unset=(TUTOR_SOURCE_KEY, BACKFILL_ATTEMPTED_KEY),
            touch=False,
        )

    async def detach():
        await store.update_session_preferences(
            "s_race_detach",
            {TUTOR_SOURCE_KEY: "", BACKFILL_ATTEMPTED_KEY: True},
            touch=False,
        )

    await _run_in_two_event_loops(backfill, detach)
    with as_user("alice"):
        session = await store.get_session("s_race_detach")
    assert session is not None
    assert session["preferences"][TUTOR_SOURCE_KEY] == ""


async def test_cross_loop_move_wins_over_a_backfill(fake_pb) -> None:
    from deeptutor.services.session.thread_attribution import (
        BACKFILL_ATTEMPTED_KEY,
        TUTOR_SOURCE_KEY,
    )

    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(title="thread", session_id="s_race_move")
        await store.update_session_preferences("s_race_move", {"seed": 1})

    collection = fake_pb.collection("sessions")
    original_update = collection.update

    def slow_update(pb_id: str, data: dict):
        time.sleep(0.05)
        return original_update(pb_id, data)

    collection.update = slow_update

    async def backfill():
        await store.update_session_preferences_if_unset(
            "s_race_move",
            {TUTOR_SOURCE_KEY: 7, BACKFILL_ATTEMPTED_KEY: True},
            unset=(TUTOR_SOURCE_KEY, BACKFILL_ATTEMPTED_KEY),
            touch=False,
        )

    async def move():
        await store.update_session_preferences("s_race_move", {TUTOR_SOURCE_KEY: 9}, touch=False)

    await _run_in_two_event_loops(backfill, move)
    with as_user("alice"):
        session = await store.get_session("s_race_move")
    assert session is not None
    assert session["preferences"][TUTOR_SOURCE_KEY] == 9


async def test_regenerate_delete_detaches_only_owned_anchored_threads(fake_pb):
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="parent")
        mid = await store.add_message("parent", "assistant", "answer")
        for sid, anchor in [("thread", mid), ("unrelated", "other")]:
            await store.create_session(session_id=sid)
            await store.update_session_preferences(
                sid,
                {
                    "parent_session_id": "parent",
                    "tutor_source_message_id": anchor,
                    "retained": "value",
                },
            )
    with as_user("bob"):
        await store.create_session(session_id="foreign")
        await store.update_session_preferences(
            "foreign",
            {
                "parent_session_id": "parent",
                "tutor_source_message_id": mid,
            },
        )
    with as_user("alice"):
        assert await store.delete_message(mid)
        prefs = (await store.get_session("thread"))["preferences"]
        assert prefs["tutor_source_message_id"] == ""
        assert prefs["tutor_source_backfill_attempted"] is True
        assert prefs["retained"] == "value"
        assert (await store.get_session("unrelated"))["preferences"][
            "tutor_source_message_id"
        ] == "other"
    with as_user("bob"):
        assert (await store.get_session("foreign"))["preferences"]["tutor_source_message_id"] == mid


async def test_restored_tutor_thread_does_not_keep_a_deleted_source_message(fake_pb):
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="parent")
        message_id = await store.add_message("parent", "assistant", "answer")
        await store.create_session(session_id="thread")
        await store.update_session_preferences(
            "thread",
            {
                "parent_session_id": "parent",
                "tutor_source_message_id": message_id,
                "retained": "value",
            },
        )
        assert await store.soft_delete_session("thread")
        assert await store.delete_message(message_id)
        assert await store.restore_session("thread")
        preferences = (await store.get_session("thread"))["preferences"]
        assert preferences["tutor_source_message_id"] == ""
        assert preferences["tutor_source_backfill_attempted"] is True
        assert preferences["retained"] == "value"


async def test_pb_context_follows_only_the_selected_branch(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        sid = "s_branches"
        await store.create_session(session_id=sid, title=sid)
        root = await store.add_message(sid, "user", "root")
        answer = await store.add_message(sid, "assistant", "answer", parent_message_id=root)
        old = await store.add_message(sid, "user", "old", parent_message_id=answer)
        await store.add_message(sid, "assistant", "discarded", parent_message_id=old)
        edit = await store.add_message(sid, "user", "edit", parent_message_id=answer)
        leaf = await store.add_message(sid, "assistant", "new", parent_message_id=edit)

        rows = await store.get_messages_for_context(sid, leaf)
        assert [row["id"] for row in rows] == [root, answer, edit, leaf]
        assert len(await store.get_messages_for_context(sid)) == 6
        assert await store.get_messages_for_context(sid, "missing") == []

        # A malformed back edge must not cause repeated context or an infinite walk.
        fake_pb.collection("messages").update(
            str(root), {"metadata_json": {"_parent_message_id": leaf}}
        )
        rows = await store.get_messages_for_context(sid, leaf)
        assert [row["id"] for row in rows] == [root, answer, edit, leaf]


async def test_pb_context_distinguishes_a_saved_root_edit_from_legacy_rows(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        sid = "s_root_edit"
        await store.create_session(session_id=sid, title=sid)
        first = await store.add_message(sid, "user", "first")
        second = await store.add_message(sid, "assistant", "second")
        assert "parent_message_id" not in await store.get_last_message(sid)
        edit = await store.add_message(sid, "user", "edit", parent_message_id=None)

        saved = await store.get_last_message(sid, role="user")
        assert saved["id"] == edit
        assert saved["parent_message_id"] is None
        assert "_parent_message_id" not in saved["metadata"]
        assert [row["id"] for row in await store.get_messages_for_context(sid, edit)] == [edit]
        legacy = await store.get_messages_for_context(sid, second)
        assert [row["id"] for row in legacy] == [first, second]


async def test_pb_context_keeps_legacy_prefix_without_parent_links(fake_pb) -> None:
    from deeptutor.services.session.source_inventory import load_source_user_messages

    store = PocketBaseSessionStore()
    with as_user("alice"):
        sid = "s_legacy"
        await store.create_session(session_id=sid, title=sid)
        first = await store.add_message(sid, "user", "first")
        second = await store.add_message(sid, "assistant", "second")
        await store.add_message(sid, "user", "third")
        rows = await store.get_messages_for_context(sid, second)
        assert [row["id"] for row in rows] == [first, second]
        assert await store.get_messages_for_context(sid, "missing") == []
        assert [m["id"] for m in await load_source_user_messages(store, sid, second)] == [first]
        # The first edit after an upgrade can fail before its answer is saved.
        # Its explicit root must not inherit the legacy transcript or images.
        root = await store.add_message(sid, "user", "new", parent_message_id=None)
        assert [m["id"] for m in await store.get_messages_for_context(sid, root)] == [root]
        assert [m["id"] for m in await load_source_user_messages(store, sid, root)] == [root]
        assert [m["id"] for m in await store.get_messages_for_context(sid, second)] == [
            first,
            second,
        ]


# ----------------------------------------------------------------------
# Turn deletion (PocketBase string ids)
# ----------------------------------------------------------------------


async def _seed_pb_turn(store: PocketBaseSessionStore, sid: str, turn_id: str):
    await store.create_session(session_id=sid, title=sid)
    await store.begin_turn(sid, turn_id=turn_id)
    user_id = str(await store.add_message(sid, "user", "question", metadata={"turn_id": turn_id}))
    assistant_id = str(
        await store.add_message(sid, "assistant", "answer", parent_message_id=user_id)
    )
    assert await store.link_turn_message(turn_id, assistant_id)
    assert await store.transition_turn(turn_id, "completed")
    await store.append_events(turn_id, [{"type": "content", "content": "answer"}])
    return user_id, assistant_id


async def test_pb_delete_user_turn_removes_pair_turn_and_events(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        user_id, assistant_id = await _seed_pb_turn(store, "s_delete", "t_delete")

        result = await store.delete_turn_by_message("s_delete", user_id)

        assert result["deleted"] is True
        assert result["was_active"] is False
        assert result["turn_id"] == "t_delete"
        assert set(result["deleted_message_ids"]) == {user_id, assistant_id}
        assert await store.get_messages("s_delete") == []
        assert await store.get_turn("t_delete") is None
    assert fake_pb.collection("turn_events").get_full_list() == []


async def test_pb_delete_active_turn_is_refused(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_active", title="active")
        await store.begin_turn("s_active", turn_id="t_active")
        assert await store.transition_turn("t_active", "waiting_input")
        user_id = str(await store.add_message("s_active", "user", "parked"))

        result = await store.delete_turn_by_message("s_active", user_id)

        assert result["deleted"] is False
        assert result["was_active"] is True
        assert result["turn_id"] == "t_active"
        assert [m["content"] for m in await store.get_messages("s_active")] == ["parked"]


async def test_pb_delete_middle_turn_keeps_chain_connected(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        first_user, first_assistant = await _seed_pb_turn(store, "s_chain", "t1")
        # Second turn on the same session: begin_turn rejects an active turn,
        # but t1 is completed, so this is allowed.
        await store.begin_turn("s_chain", turn_id="t2")
        second_user = str(
            await store.add_message(
                "s_chain",
                "user",
                "q2",
                metadata={"turn_id": "t2"},
                parent_message_id=first_assistant,
            )
        )
        second_assistant = str(
            await store.add_message("s_chain", "assistant", "a2", parent_message_id=second_user)
        )
        assert await store.link_turn_message("t2", second_assistant)
        assert await store.transition_turn("t2", "completed")

        result = await store.delete_turn_by_message("s_chain", first_user)

        assert result["deleted"] is True
        assert set(result["deleted_message_ids"]) == {first_user, first_assistant}
        messages = {str(m["id"]): m for m in await store.get_messages("s_chain")}
        assert set(messages) == {second_user, second_assistant}
        assert messages[second_user].get("parent_message_id") is None
        assert messages[second_assistant]["parent_message_id"] == second_user


async def test_hard_delete_session_purges_children(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_purge", title="purge")
        await store.begin_turn("s_purge", turn_id="t_purge")
        await store.add_message("s_purge", "user", "question")
        await store.append_events("t_purge", [{"type": "content", "content": "x"}])
        assert await store.soft_delete_session("s_purge")

        assert await store.hard_delete_session("s_purge") is True

        assert await store.get_session("s_purge") is None
    assert fake_pb.collection("messages").get_full_list() == []
    assert fake_pb.collection("turns").get_full_list() == []
    assert fake_pb.collection("turn_events").get_full_list() == []


async def test_update_summary_keeps_other_preferences(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_summary", title="summary")
        await store.update_session_preferences("s_summary", {"pinned": True})
        assistant_id = str(await store.add_message("s_summary", "assistant", "answer"))

        assert await store.update_summary("s_summary", "compressed", assistant_id)

        session = await store.get_session("s_summary")
        assert session is not None
        assert session["preferences"]["pinned"] is True
        # PocketBase keeps opaque cursors in preferences and reports them
        # through summary_up_to_msg_id, while the numeric column stays zero.
        assert session["summary_up_to_msg_id"] == assistant_id
        assert session["compressed_summary"] == "compressed"


async def test_begin_turn_translates_unique_race(fake_pb, monkeypatch) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_race", title="race")
        collection = fake_pb.collection("turns")

        def failed_create(_data):
            raise RuntimeError("UNIQUE constraint failed: turns.session_id")

        monkeypatch.setattr(collection, "create", failed_create)

        with pytest.raises(ActiveTurnConflict):
            await store.begin_turn("s_race", turn_id="t_race")


@pytest.mark.parametrize(
    "failure", ["turn_events.delete", "turns.delete", "sessions.update", "messages.delete"]
)
async def test_retrying_turn_deletion_never_claims_the_previous_turn(fake_pb, failure) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        sid = "retry_delete"
        first_user, first_answer = await _seed_pb_turn(store, sid, "first")
        await store.begin_turn(sid, turn_id="second")
        user = await store.add_message(
            sid, "user", "q2", metadata={"turn_id": "second"}, parent_message_id=first_answer
        )
        answer = await store.add_message(sid, "assistant", "a2", parent_message_id=user)
        assert await store.link_turn_message("second", answer)
        assert await store.transition_turn("second", "completed")
        await store.append_events("second", [{"type": "content", "content": "a2"}])
        assert await store.update_summary(sid, "also mentions q2", answer)

        fake_pb.failures[failure] = ConnectionError("one interrupted write")
        assert not (await store.delete_turn_by_message(sid, user))["deleted"]
        result = await store.delete_turn_by_message(sid, user)
        assert result["deleted"]
        assert set(result["deleted_message_ids"]) == {user, answer}
        assert [m["id"] for m in await store.get_messages(sid)] == [first_user, first_answer]
        assert await store.get_turn("second") is None
        assert await store.get_turn("first") is not None
        assert [e.turn_id for e in fake_pb.collection("turn_events").get_full_list()] == ["first"]
        session = await store.get_session(sid)
        assert not session["summary_up_to_msg_id"]
        assert not session["compressed_summary"]


async def test_unstamped_answer_retry_preserves_the_original_sibling(fake_pb) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        sid = "siblings"
        user, first = await _seed_pb_turn(store, sid, "original")
        await store.begin_turn(sid, turn_id="replacement")
        other = await store.add_message(sid, "assistant", "second answer", parent_message_id=user)
        assert await store.link_turn_message("replacement", other)
        assert await store.transition_turn("replacement", "completed")

        fake_pb.failures["messages.delete"] = ConnectionError("one interrupted write")
        assert not (await store.delete_turn_by_message(sid, other))["deleted"]
        assert (await store.delete_turn_by_message(sid, other))["deleted"]
        assert [m["id"] for m in await store.get_messages(sid)] == [user, first]
        assert await store.get_turn("original") is not None
        assert await store.get_turn("replacement") is None


async def test_begin_turn_does_not_relabel_a_duplicate_turn_id(fake_pb, monkeypatch) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_duplicate")
        error = RuntimeError("UNIQUE constraint failed: turns.turn_id")

        def failed_create(_data):
            raise error

        monkeypatch.setattr(fake_pb.collection("turns"), "create", failed_create)
        with pytest.raises(RuntimeError) as caught:
            await store.begin_turn("s_duplicate", turn_id="duplicate")
        assert caught.value is error


async def test_begin_turn_rechecks_generic_pocketbase_create_errors(fake_pb, monkeypatch) -> None:
    store = PocketBaseSessionStore()
    with as_user("alice"):
        await store.create_session(session_id="s_busy")
        collection = fake_pb.collection("turns")
        create = collection.create

        def insert_competing_turn(data):
            create({**data, "turn_id": "concurrent"})
            raise RuntimeError("Failed to create record")

        monkeypatch.setattr(collection, "create", insert_competing_turn)
        with pytest.raises(ActiveTurnConflict) as caught:
            await store.begin_turn("s_busy", turn_id="mine")
        assert caught.value.turn_id == "concurrent"


async def test_deleted_turn_invalidates_later_summary_snapshots(fake_pb):
    from deeptutor.services.session.model_history import replay_history, summary_snapshot

    store = PocketBaseSessionStore()
    with as_user("alice"):
        sid = "s_invalidate"
        _, first = await _seed_pb_turn(store, sid, "t1")
        user = await store.add_message(sid, "user", "Next", parent_message_id=first)
        messages = [
            summary_snapshot("Deleted topic"),
            {"role": "user", "content": "Next"},
            {"role": "assistant", "content": "Reply"},
        ]
        leaf = await store.add_message(
            sid,
            "assistant",
            "Reply",
            parent_message_id=user,
            metadata={"model_turn": {"version": 1, "messages": messages}},
        )
        prior = await store.get_session(sid)
        assert await store.update_summary(sid, "Deleted topic", first, expected=prior)
        assert not await store.update_summary(sid, "Stale write", first, expected=prior)
        assert (await store.delete_turn_by_message(sid, first))["deleted"]
        assert not (await store.get_session(sid))["compressed_summary"]
        retained = await store.get_messages_for_context(sid, leaf_message_id=leaf)
        assert replay_history(retained) == messages[1:]

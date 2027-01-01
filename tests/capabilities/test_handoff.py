"""Handing a turn over: the delegate's run becomes the conversation's own."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from deeptutor.capabilities.handoff import capability as handoff
from deeptutor.core.context import TurnRuntimeContext, UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.core.turn_request import TurnRequest
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.session._turn_runtime_shared import _should_capture_assistant_content
from deeptutor.services.subagent.types import ConsultResult, SubagentEvent


async def _drain(bus: StreamBus, work) -> list:
    events = []

    async def collect():
        async for event in bus.subscribe():
            events.append(event)

    reader = asyncio.create_task(collect())
    await asyncio.sleep(0)
    await work()
    await bus.close()
    await reader
    return events


def _context(answer_by: str) -> UnifiedContext:
    return UnifiedContext(
        session_id="chat-1",
        user_message="Why does BM25 saturate?",
        runtime=TurnRuntimeContext(answer_by=answer_by),
    )


def test_answer_by_names_a_kind_and_a_target() -> None:
    assert handoff.parse_answer_by("partner:p1") == ("partner", "p1")
    assert handoff.parse_answer_by("subagent:Claude Code") == ("subagent", "Claude Code")
    assert handoff.parse_answer_by("deeptutor:x") is None
    assert handoff.parse_answer_by("partner:") is None
    assert TurnRequest(content="hi", answer_by="partner:p1").answer_by == "partner:p1"
    with pytest.raises(ValueError):
        TurnRequest(content="hi", answer_by="everyone")


def test_a_blank_answer_by_hands_the_thread_back() -> None:
    # The web client sends "" when Dito answers, e.g. in an "Ask Dito" side chat.
    for blank in ("", "  "):
        request = TurnRequest.model_validate({"content": "hi", "answer_by": blank})
        assert request.answer_by is None
        # Still restated, so the preparer clears a stored hand-off.
        assert request.to_payload()["answer_by"] is None
    assert "answer_by" not in TurnRequest(content="hi").to_payload()


@pytest.mark.asyncio
async def test_an_agent_run_is_written_as_rounds_and_tool_rows(monkeypatch) -> None:
    """Running text becomes deltas; a tool closes the round it interrupts; the
    last round is the finish — so the answer persists and the process folds."""

    class Backend:
        async def consult(self, question, *, on_event, config, **_):
            assert question == "Why does BM25 saturate?"
            seen_config["prompt"] = config.system_prompt
            await on_event(SubagentEvent("reasoning", "Check the", meta={"merge_id": "r:1"}))
            await on_event(
                SubagentEvent("reasoning", "Check the formula", meta={"merge_id": "r:1"})
            )
            await on_event(SubagentEvent("text", "Let me look", meta={"merge_id": "t:1"}))
            await on_event(SubagentEvent("tool", "Bash: grep -n k1 bm25.py"))
            await on_event(SubagentEvent("tool_result", "12: k1 = 1.2"))
            await on_event(SubagentEvent("text", "Term frequency", meta={"merge_id": "t:2"}))
            await on_event(
                SubagentEvent("text", "Term frequency saturates at k1.", meta={"merge_id": "t:2"})
            )
            return ConsultResult(final_text="Term frequency saturates at k1.", session_id="s-9")

    import deeptutor.multi_user.knowledge_access as access
    import deeptutor.services.subagent as subagent
    import deeptutor.services.subagent.sessions as sessions

    monkeypatch.setattr(
        access,
        "resolve_kb_metadata",
        lambda ref: {"type": "subagent", "agent_kind": "claude_code", "name": ref, "cwd": "/repo"},
    )
    monkeypatch.setattr(subagent, "get_backend", lambda kind: Backend())
    seen_config = {}

    from deeptutor.services.subagent.config import BackendConfig

    monkeypatch.setattr(
        subagent,
        "load_subagent_settings",
        lambda: SimpleNamespace(backend=lambda kind: BackendConfig()),
    )
    remembered = {}
    monkeypatch.setattr(sessions, "get_session", lambda key: None)
    monkeypatch.setattr(
        sessions, "remember_session", lambda key, sid, **_: remembered.setdefault(key, sid)
    )

    bus = StreamBus()
    events = await _drain(
        bus, lambda: handoff.HandoffCapability().run(_context("subagent:Claude Code"), bus)
    )

    answer = "".join(e.content for e in events if _should_capture_assistant_content(e))
    assert answer == "Let me look\n\nTerm frequency saturates at k1."
    thinking = "".join(e.content for e in events if e.type == StreamEventType.THINKING)
    assert thinking == "Check the formula"
    roles = [
        e.metadata["call_role"]
        for e in events
        if e.metadata.get("trace_kind") == "call_status"
        and e.metadata.get("call_kind") == "agent_loop_round"
        and e.metadata.get("call_state") == "complete"
    ]
    assert roles == ["narration", "finish"]
    tool = next(e for e in events if e.type == StreamEventType.TOOL_CALL)
    result = next(e for e in events if e.type == StreamEventType.TOOL_RESULT)
    assert tool.content == "Bash" and tool.metadata["args"] == {"input": "grep -n k1 bm25.py"}
    assert result.metadata["call_id"] == tool.metadata["call_id"]
    final = next(e for e in events if e.type == StreamEventType.RESULT)
    assert final.metadata["response"] == "Term frequency saturates at k1."
    assert final.metadata["metadata"]["answered_by"]["name"] == "Claude Code"
    assert final.metadata["metadata"]["answered_by"]["agent"] == "claude_code"
    assert remembered == {"chat-1::Claude Code": "s-9"}
    # It is told it is answering the learner, not being consulted by DeepTutor.
    assert "answering the user directly" in seen_config["prompt"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "second"),
    [({"step": 0}, {"step": 1}), ({"message_id": "a"}, {"message_id": "b"})],
)
async def test_handoff_joins_partial_text_within_a_block(first, second) -> None:
    writer = handoff._Writer(StreamBus(), {"name": "Tutor"})
    relay = handoff._AgentRelay(writer)

    for text in ("ha", "ha", "!"):
        await relay(SubagentEvent("text", text, meta={"partial": True, **first}))
    await relay(SubagentEvent("text", "Next", meta={"partial": True, **second}))

    assert "".join(writer.answer) == "haha!\n\nNext"


@pytest.mark.asyncio
async def test_handoff_splits_anonymous_partial_text_at_tools_not_chunks() -> None:
    writer = handoff._Writer(StreamBus(), {"name": "Tutor"})
    relay = handoff._AgentRelay(writer)
    meta = {"partial": True, "message_id": None}

    await relay(SubagentEvent("text", "Look", meta=meta))
    await relay(SubagentEvent("text", "ing", meta=meta))
    await relay(SubagentEvent("tool", "Search: docs"))
    await relay(SubagentEvent("tool_result", "result"))
    await relay(SubagentEvent("text", "Found it.", meta=meta))

    assert "".join(writer.answer) == "Looking\n\nFound it."


@pytest.mark.asyncio
async def test_a_partner_reply_is_forwarded_as_its_own_work(monkeypatch) -> None:
    """The partner already speaks this protocol: its events pass through,
    tagged with who wrote them, and its own turn frames stay behind."""

    class Live:
        def __init__(self):
            self.task = None
            self.subscribers = set()
            self.queue: asyncio.Queue = asyncio.Queue()

        def subscribe(self):
            self.subscribers.add(self.queue)
            return self.queue

    live = Live()
    round_meta = {"call_id": "r1", "call_kind": "agent_loop_round"}
    for frame in (
        {"type": "stream_event", "event": {"type": "stage_start", "metadata": {}}},
        {
            "type": "stream_event",
            "event": {"type": "content", "content": "Hi, ", "metadata": round_meta},
        },
        {
            "type": "stream_event",
            "event": {"type": "content", "content": "I'm Ada.", "metadata": round_meta},
        },
        {"type": "stream_event", "event": {"type": "result", "metadata": {"response": "x"}}},
        {"type": "content", "content": "Hi, I'm Ada."},
        {"type": "done"},
    ):
        live.queue.put_nowait(frame)

    started = {}

    class Manager:
        def partner_exists(self, pid):
            return True

        def get_partner(self, pid):
            return SimpleNamespace(running=True)

        def subscribe_web_turn(self, pid, key):
            return None

        def start_web_turn(self, pid, key, content, media=None, *, handoff=False):
            assert handoff
            started.update(pid=pid, key=key, content=content)
            return live

    import deeptutor.multi_user.partner_access as access
    import deeptutor.services.partners as partners
    import deeptutor.services.subagent.sessions as sessions

    monkeypatch.setattr(access, "assert_partner_allowed", lambda pid: None)
    monkeypatch.setattr(
        access,
        "visible_partner_cards",
        lambda: [{"partner_id": "p1", "name": "Ada", "emoji": "🦉", "color": "#8b5cf6"}],
    )
    monkeypatch.setattr(partners, "get_partner_manager", lambda: Manager())
    monkeypatch.setattr(sessions, "get_session", lambda key: "dt-kept")
    monkeypatch.setattr(sessions, "remember_session", lambda *a, **k: None)

    bus = StreamBus()
    events = await _drain(bus, lambda: handoff.HandoffCapability().run(_context("partner:p1"), bus))

    assert started == {"pid": "p1", "key": "dt-kept", "content": "Why does BM25 saturate?"}
    contents = [e for e in events if e.type == StreamEventType.CONTENT]
    assert [e.content for e in contents] == ["Hi, ", "I'm Ada."]
    assert all(e.metadata["delegate_name"] == "Ada" for e in contents)
    # Enough to draw the partner's mark, nothing heavier.
    assert contents[0].metadata["delegate_emoji"] == "🦉"
    assert contents[0].metadata["delegate_color"] == "#8b5cf6"
    # Its own stage and result never reach this turn; only ours does.
    assert not [
        e for e in events if e.type == StreamEventType.STAGE_START and e.source != "handoff"
    ]
    results = [e for e in events if e.type == StreamEventType.RESULT]
    assert len(results) == 1 and results[0].metadata["response"] == "Hi, I'm Ada."
    assert results[0].metadata["metadata"]["answered_by"] == {
        "kind": "partner",
        "id": "p1",
        "name": "Ada",
        "emoji": "🦉",
        "color": "#8b5cf6",
    }


@pytest.mark.asyncio
async def test_handoff_and_sidebar_share_session_serialization(monkeypatch, tmp_path) -> None:
    """Connected-agent handoff and sidebar direct message share the same session lock."""
    import importlib

    import deeptutor.multi_user.knowledge_access as access
    import deeptutor.services.subagent as subagent
    from deeptutor.services.subagent import sessions as sess
    from deeptutor.services.subagent.config import BackendConfig
    from tests.capabilities.test_subagent_capability import (
        _ControlledBackend,
        _wait_for_contention,
        _watch_session_lock,
    )

    subagents_module = importlib.import_module("deeptutor.api.routers.subagents")
    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "sessions.json")
    monkeypatch.setattr(
        "deeptutor.services.subagent.config._settings_path",
        lambda: tmp_path / "subagent.json",
    )
    waiter_queued = _watch_session_lock(monkeypatch, sess)

    meta = {"type": "subagent", "agent_kind": "claude_code", "name": "Claude Code", "cwd": "/repo"}
    monkeypatch.setattr(access, "resolve_kb_metadata", lambda ref: meta)
    monkeypatch.setattr(
        subagents_module,
        "account_kb_manager",
        lambda: SimpleNamespace(get_metadata=lambda _name: meta),
    )
    monkeypatch.setattr(
        subagent,
        "load_subagent_settings",
        lambda: SimpleNamespace(backend=lambda kind: BackendConfig()),
    )

    backend = _ControlledBackend()
    sidebar_entered, sidebar_release = backend.gate("from-sidebar")
    monkeypatch.setattr(subagent, "get_backend", lambda kind: backend)

    async def run_sidebar():
        resp = await subagents_module.message_connection(
            "Claude Code",
            subagents_module.SubagentMessageRequest(
                chat_session_id="chat-1", message="from-sidebar"
            ),
        )
        return [chunk async for chunk in resp.body_iterator]

    async def run_handoff():
        bus = StreamBus()
        return await _drain(
            bus, lambda: handoff.HandoffCapability().run(_context("subagent:Claude Code"), bus)
        )

    t_side = asyncio.create_task(run_sidebar())
    await asyncio.wait_for(sidebar_entered.wait(), timeout=2.0)
    t_handoff = asyncio.create_task(run_handoff())
    await _wait_for_contention(waiter_queued, backend.second_entered)
    assert waiter_queued.is_set() and backend.in_flight == 1
    sidebar_release.set()
    await asyncio.wait_for(asyncio.gather(t_side, t_handoff), timeout=2.0)

    assert backend.max_in_flight == 1
    assert backend.calls == [("from-sidebar", None), ("Why does BM25 saturate?", "sess-1")]
    assert sess.get_session(sess.session_key("chat-1", "Claude Code")) == "sess-1"
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_handoff_subagent_disconnect_blocks_stale_writeback_and_queued_run(
    monkeypatch, tmp_path
) -> None:
    """Disconnecting during in-flight handoff prevents session resurrection;
    a queued handoff after disconnect raises HandoffError without calling backend."""
    import deeptutor.multi_user.knowledge_access as access
    import deeptutor.services.subagent as subagent
    from deeptutor.services.subagent import sessions as sess
    from deeptutor.services.subagent.config import BackendConfig
    from tests.capabilities.test_subagent_capability import (
        _ControlledBackend,
        _wait_for_contention,
        _watch_session_lock,
    )

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "sessions.json")
    waiter_queued = _watch_session_lock(monkeypatch, sess)
    meta = {
        "type": "subagent",
        "agent_kind": "claude_code",
        "name": "Claude Code",
        "cwd": "/repo",
        "connection_id": "conn-h1",
    }
    monkeypatch.setattr(access, "resolve_kb_metadata", lambda ref: meta)
    monkeypatch.setattr(
        subagent,
        "load_subagent_settings",
        lambda: SimpleNamespace(backend=lambda kind: BackendConfig()),
    )

    backend = _ControlledBackend()
    first_entered, first_release = backend.gate("first-q")
    monkeypatch.setattr(subagent, "get_backend", lambda kind: backend)

    skey = sess.session_key("chat-1", "Claude Code")
    sess.remember_session(skey, "sess-old", connection="Claude Code", connection_id="conn-h1")

    async def run_handoff(msg: str):
        bus = StreamBus()
        ctx = _context("subagent:Claude Code")
        ctx.user_message = msg
        return await _drain(bus, lambda: handoff.HandoffCapability().run(ctx, bus))

    t1 = asyncio.create_task(run_handoff("first-q"))
    await asyncio.wait_for(first_entered.wait(), timeout=2.0)
    t2 = asyncio.create_task(run_handoff("queued-q"))
    await _wait_for_contention(waiter_queued, backend.second_entered)

    sess.forget_connection("Claude Code")
    first_release.set()
    events1 = await asyncio.wait_for(t1, timeout=2.0)
    with pytest.raises(handoff.HandoffError, match="disconnected"):
        await asyncio.wait_for(t2, timeout=2.0)

    assert any(e.type == StreamEventType.RESULT for e in events1)
    assert backend.calls == [("first-q", "sess-old")]
    assert sess.get_session(skey) is None
    assert getattr(sess, "_session_locks", {}) == {}

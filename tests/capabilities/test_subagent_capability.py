"""Tests for the subagent capability: binding, activation, tool budget/streaming.

The capability is the connected-agent twin of Obsidian — selecting a
``type: subagent`` KB runs the turn exclusively on ``consult_subagent``. These
tests stub the KB metadata resolver and the backend, so nothing spawns a real
CLI; they verify the wiring (binding, exclusivity, injected spec) and the tool's
authoritative consult-budget + session continuity + event streaming.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from deeptutor.agents._shared.tool_composition import ToolMountFlags, compose_enabled_tools
from deeptutor.capabilities import any_exclusive_capability_active
from deeptutor.capabilities.subagent import (
    SUBAGENT_TOOL_NAMES,
    ConsultSubagentTool,
    SubagentCapability,
    connection_for_turn,
)
from deeptutor.capabilities.subagent import binding as subagent_binding
from deeptutor.core.context import (
    TurnRuntimeContext,
    UnifiedContext,
    WorkspaceRuntimeContext,
)
from deeptutor.runtime.registry.tool_registry import get_tool_registry
from deeptutor.services.subagent.config import BackendConfig
from deeptutor.services.subagent.types import ConsultResult, SubagentEvent


def _bind(monkeypatch, *, kind: str = "claude_code", cwd: str = "", name: str = "myagent") -> None:
    """Make ``resolve_kb_metadata`` report ``name`` as a connected subagent."""
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_metadata",
        lambda ref: (
            {"name": ref, "type": "subagent", "agent_kind": kind, "cwd": cwd}
            if ref == name
            else {"name": ref, "type": None}
        ),
    )


# ---- binding & activation ----------------------------------------------------


def test_inactive_without_subagent_kb(monkeypatch) -> None:
    _bind(monkeypatch)
    cap = SubagentCapability()
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["plain-kb"])
    assert cap.is_active(ctx) is False
    assert cap.system_block(ctx, language="en", prompts={}) is None


def test_active_injects_spec_and_min_rounds(monkeypatch) -> None:
    _bind(monkeypatch, kind="codex", cwd="/tmp/proj")
    cap = SubagentCapability()
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["myagent"])
    assert cap.is_active(ctx) is True
    assert tuple(cap.owned_tools) == SUBAGENT_TOOL_NAMES

    block = cap.system_block(ctx, language="en", prompts={})
    assert block is not None and "myagent" in block.content
    # The loop budget floor is lifted so the full consult budget + a finish
    # round always fit.
    assert ctx.runtime.min_loop_rounds >= 2

    spec = cap.augment_kwargs("consult_subagent", {"question": "q"}, ctx)["_subagent"]
    assert spec["kind"] == "codex"
    assert spec["cwd"] == "/tmp/proj"
    assert spec["budget"] >= 1
    assert isinstance(spec["config"], BackendConfig)
    assert spec["state"] == {"count": 0, "session_id": None, "name": "myagent"}
    # Never injected for a non-owned tool.
    assert "_subagent" not in cap.augment_kwargs("rag", {}, ctx)


def test_consult_budget_override_from_runtime_context(monkeypatch) -> None:
    _bind(monkeypatch)
    cap = SubagentCapability()
    # Typed per-turn override from the composer wins over the default.
    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        runtime=TurnRuntimeContext(subagent_consult_budget=3),
    )
    assert (
        cap.augment_kwargs("consult_subagent", {"question": "q"}, ctx)["_subagent"]["budget"] == 3
    )
    # Out-of-range values are clamped, not trusted.
    ctx_hi = UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        runtime=TurnRuntimeContext(subagent_consult_budget=999),
    )
    assert (
        cap.augment_kwargs("consult_subagent", {"question": "q"}, ctx_hi)["_subagent"]["budget"]
        == 12
    )


def _ctx_with_turn(tmp_path, turn: str) -> UnifiedContext:
    output_dir = tmp_path / "outputs" / "subagent" / "chat-1" / turn
    return UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        runtime=TurnRuntimeContext(
            workspace=WorkspaceRuntimeContext(
                output_dir=str(output_dir),
                logical_output_dir=f"outputs/subagent/chat-1/{turn}",
            )
        ),
    )


def test_empty_cwd_defaults_to_stable_session_dir(monkeypatch, tmp_path) -> None:
    # Issue #3626: a connection without a configured cwd must not start the
    # agent in the DeepTutor server process directory — relative-path files
    # would land there and the chat could not find them. Default to the chat
    # session's workspace directory (parent of the turn output directory),
    # with this turn's output folder passed separately.
    _bind(monkeypatch, kind="hermes", cwd="")
    cap = SubagentCapability()
    spec = cap.augment_kwargs(
        "consult_subagent", {"question": "q"}, _ctx_with_turn(tmp_path, "turn-1")
    )["_subagent"]
    session_dir = tmp_path / "outputs" / "subagent" / "chat-1"
    assert spec["cwd"] == str(session_dir)
    assert spec["output_subdir"] == "turn-1"
    assert session_dir.is_dir()
    assert (session_dir / "turn-1").is_dir()


def test_default_cwd_stable_across_turns_and_keeps_relative_files(monkeypatch, tmp_path) -> None:
    # Backend sessions resume across turns, so the default cwd must not move
    # with the turn: a relative-path file written in turn 1 must still be
    # reachable by the same relative path in turn 2, while each turn keeps
    # its own output subdirectory for deliverables.
    _bind(monkeypatch, kind="opencode", cwd="")
    cap = SubagentCapability()
    spec1 = cap.augment_kwargs(
        "consult_subagent", {"question": "q"}, _ctx_with_turn(tmp_path, "turn-1")
    )["_subagent"]
    from pathlib import Path

    (Path(spec1["cwd"]) / "notes.md").write_text("from turn 1", encoding="utf-8")
    spec2 = cap.augment_kwargs(
        "consult_subagent", {"question": "q"}, _ctx_with_turn(tmp_path, "turn-2")
    )["_subagent"]
    assert spec2["cwd"] == spec1["cwd"]
    assert spec2["output_subdir"] == "turn-2"
    assert (Path(spec2["cwd"]) / "notes.md").read_text(encoding="utf-8") == "from turn 1"
    assert (Path(spec2["cwd"]) / spec2["output_subdir"]).is_dir()


def test_configured_cwd_wins_over_turn_output_dir(monkeypatch, tmp_path) -> None:
    _bind(monkeypatch, kind="hermes", cwd="/tmp/proj")
    cap = SubagentCapability()
    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        runtime=TurnRuntimeContext(workspace=WorkspaceRuntimeContext(output_dir=str(tmp_path))),
    )
    spec = cap.augment_kwargs("consult_subagent", {"question": "q"}, ctx)["_subagent"]
    assert spec["cwd"] == "/tmp/proj"
    assert spec["output_subdir"] == ""


def test_empty_cwd_without_workspace_stays_empty(monkeypatch) -> None:
    # Direct calls without a runtime workspace keep the previous behavior.
    _bind(monkeypatch, kind="hermes", cwd="")
    cap = SubagentCapability()
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["myagent"])
    spec = cap.augment_kwargs("consult_subagent", {"question": "q"}, ctx)["_subagent"]
    assert spec["cwd"] == ""
    assert spec["output_subdir"] == ""


def test_binding_cached(monkeypatch) -> None:
    calls = {"n": 0}

    def fake(ref):
        calls["n"] += 1
        return {"name": ref, "type": "subagent", "agent_kind": "claude_code", "cwd": ""}

    monkeypatch.setattr("deeptutor.multi_user.knowledge_access.resolve_kb_metadata", fake)
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["a"])
    subagent_binding.connection_for_turn(ctx)
    subagent_binding.connection_for_turn(ctx)
    assert calls["n"] == 1  # second call hits the per-turn cache


# ---- exclusivity -------------------------------------------------------------


def test_exclusive_compose_drops_builtins_but_keeps_coexisting_rag() -> None:
    # Issue #650: the KB built-ins coexist when has_kb is set (a co-selected
    # real KB the capability does not own is searchable and enumerable);
    # other built-ins/toggles stay dropped.
    composed = compose_enabled_tools(
        registry=get_tool_registry(),
        requested_tools=["web_search", "rag"],
        optional_whitelist=["web_search", "rag"],
        mount_flags=ToolMountFlags(has_kb=True, has_exec=True, has_memory=True),
        capability_owned=["consult_subagent"],
        exclusive=True,
    )
    assert set(composed) == {
        "workspace_list",
        "workspace_read",
        "workspace_search",
        "workspace_present",
        "write_note",
        "search_notes",
        "consult_subagent",
        "rag",
        "kb_files",
        "knowledge_frontier",
        "ask_user",
    }


def test_exclusive_compose_pure_subagent_mounts_no_rag() -> None:
    composed = compose_enabled_tools(
        registry=get_tool_registry(),
        requested_tools=["web_search"],
        optional_whitelist=["web_search"],
        mount_flags=ToolMountFlags(has_kb=False),
        capability_owned=["consult_subagent"],
        exclusive=True,
    )
    assert set(composed) == {
        "workspace_list",
        "workspace_read",
        "workspace_search",
        "workspace_present",
        "write_note",
        "search_notes",
        "consult_subagent",
        "ask_user",
    }


def test_registry_flags_subagent_turn_as_exclusive(monkeypatch) -> None:
    _bind(monkeypatch)
    subagent_turn = UnifiedContext(user_message="hi", knowledge_bases=["myagent"])
    plain_turn = UnifiedContext(user_message="hi", knowledge_bases=["plain-kb"])
    assert any_exclusive_capability_active(subagent_turn) is True
    assert any_exclusive_capability_active(plain_turn) is False


def test_owned_kbs_reports_only_agent_ref(monkeypatch) -> None:
    # Issue #650: the agent ref is owned (consulted, not rag'd); a co-selected
    # LlamaIndex KB is not owned, so it keeps its rag surface.
    _bind(monkeypatch)  # only "myagent" resolves as a subagent
    cap = SubagentCapability()
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["myagent", "kb-plain"])
    assert cap.owned_kbs(ctx) == {"myagent"}
    assert subagent_binding.subagent_refs(ctx) == {"myagent"}


# ---- consult tool ------------------------------------------------------------


class _FakeBackend:
    kind = "claude_code"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []
        self.cwds: list[str | None] = []
        self.last_images: list[str] | None = None

    async def consult(
        self, question, *, on_event, cwd, session_id, config, images=None, partner_id=None
    ):
        self.calls.append((question, session_id))
        self.cwds.append(cwd)
        self.last_images = images
        await on_event(SubagentEvent(kind="tool", text="$ ls"))
        await on_event(SubagentEvent(kind="result", text=f"answer:{question}"))
        return ConsultResult(
            final_text=f"answer:{question}",
            session_id="sess-1",
            success=True,
            event_count=2,
        )


def _spec(state: dict, *, budget: int = 2) -> dict:
    return {
        "kind": "claude_code",
        "cwd": "",
        "name": "myagent",
        "budget": budget,
        "config": BackendConfig(),
        "state": state,
    }


@pytest.mark.asyncio
async def test_consult_streams_events_and_threads_session(monkeypatch) -> None:
    backend = _FakeBackend()
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)
    tool = ConsultSubagentTool()
    state: dict = {"count": 0, "session_id": None, "name": "myagent"}
    streamed: list[tuple[str, str, str]] = []

    async def sink(event_type, message, metadata=None):
        streamed.append((event_type, message, (metadata or {}).get("subagent_channel", "")))

    res1 = await tool.execute(question="Q1", _subagent=_spec(state), event_sink=sink)
    assert res1.success is True
    assert "answer:Q1" in res1.content
    assert state["count"] == 1
    assert state["session_id"] == "sess-1"  # captured for continuity
    # Every native event streamed out under the single subagent trace_kind.
    assert all(etype == "subagent_event" for etype, _, _ in streamed)
    channels = {chan for _, _, chan in streamed}
    assert "tool" in channels and "result" in channels

    # Second consult resumes the same backend session.
    await tool.execute(question="Q2", _subagent=_spec(state), event_sink=sink)
    assert backend.calls[1] == ("Q2", "sess-1")


@pytest.mark.asyncio
async def test_consult_points_deliverables_at_turn_output_subdir(monkeypatch) -> None:
    # With a defaulted (stable session) cwd, the agent is told where this
    # turn's deliverables go; without an output subdir the question is
    # passed through untouched.
    backend = _FakeBackend()
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)
    tool = ConsultSubagentTool()
    state: dict = {"count": 0, "session_id": None, "name": "myagent"}

    async def sink(*_a, **_k):
        return None

    spec = _spec(state)
    spec["cwd"] = "/tmp/session-dir"
    spec["output_subdir"] = "turn-2"
    await tool.execute(question="make a file", _subagent=spec, event_sink=sink)
    assert backend.cwds == ["/tmp/session-dir"]
    assert "./turn-2/" in backend.calls[0][0]
    assert backend.calls[0][0].startswith("make a file")


@pytest.mark.asyncio
async def test_consult_budget_is_authoritative(monkeypatch) -> None:
    backend = _FakeBackend()
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)
    tool = ConsultSubagentTool()
    state: dict = {"count": 0, "session_id": None, "name": "myagent"}

    async def sink(*_a, **_k):
        return None

    await tool.execute(question="Q1", _subagent=_spec(state, budget=1), event_sink=sink)
    # Budget of 1 is spent → the second consult is refused without driving the backend.
    refused = await tool.execute(question="Q2", _subagent=_spec(state, budget=1), event_sink=sink)
    assert refused.success is False
    assert "budget" in refused.content.lower()
    assert len(backend.calls) == 1  # backend never invoked the second time


@pytest.mark.asyncio
async def test_consult_without_spec_is_graceful() -> None:
    res = await ConsultSubagentTool().execute(question="hi")
    assert res.success is False and "no subagent" in res.content.lower()


@pytest.mark.asyncio
async def test_session_id_persists_across_turns(monkeypatch, tmp_path) -> None:
    # A backend session id captured in one turn is remembered (keyed by chat
    # session + connection) and resumed by the next turn's augment_kwargs — so
    # the local agent keeps context across DeepTutor's separate messages.
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    _bind(monkeypatch)  # "myagent" → claude_code
    backend = _FakeBackend()
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    cap = SubagentCapability()
    tool = ConsultSubagentTool()

    async def sink(*_a, **_k):
        return None

    # Turn 1: nothing remembered yet → consult creates "sess-1", which persists.
    ctx1 = UnifiedContext(user_message="hi", knowledge_bases=["myagent"], session_id="chatA")
    spec1 = cap.augment_kwargs("consult_subagent", {"question": "Q1"}, ctx1)["_subagent"]
    assert spec1["state"]["session_id"] is None
    await tool.execute(question="Q1", _subagent=spec1, event_sink=sink)
    assert sess.get_session(sess.session_key("chatA", "myagent")) == "sess-1"

    # Turn 2 (fresh context): augment_kwargs seeds the remembered session.
    ctx2 = UnifiedContext(user_message="more", knowledge_bases=["myagent"], session_id="chatA")
    spec2 = cap.augment_kwargs("consult_subagent", {"question": "Q2"}, ctx2)["_subagent"]
    assert spec2["state"]["session_id"] == "sess-1"

    # A different chat session does not inherit the agent session.
    ctx3 = UnifiedContext(user_message="hi", knowledge_bases=["myagent"], session_id="chatB")
    spec3 = cap.augment_kwargs("consult_subagent", {"question": "Q"}, ctx3)["_subagent"]
    assert spec3["state"]["session_id"] is None


def test_group_selection_requires_discussion_and_uses_stable_identity(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        "deeptutor.services.partner_groups.manager.get_partner_group_manager",
        lambda: SimpleNamespace(get_group=lambda _id: SimpleNamespace(name="Study panel")),
    )
    context = UnifiedContext(
        user_message="Original question",
        runtime=TurnRuntimeContext(partner_discussion_group_id="group-1"),
    )
    cap = SubagentCapability()
    assert cap.is_active(context)
    assert "MUST" in cap.system_block(context, language="en", prompts={}).content
    assert cap.finish_instruction(context, "An answer without discussion")
    spec = cap.augment_kwargs("consult_subagent", {}, context)["_subagent"]
    assert spec["kind"] == "partner_group"
    assert spec["partner_id"] == "group-1"
    assert spec["budget"] == 1
    assert spec["original_question"] == "Original question"
    spec["state"]["count"] = 1
    assert not cap.finish_instruction(context, "Synthesis")


def test_partner_selected_directly_without_connection_kb(monkeypatch):
    monkeypatch.setattr(
        "deeptutor.multi_user.partner_access.visible_partner_cards",
        lambda: [{"partner_id": "panda", "name": "Panda"}],
    )
    context = UnifiedContext(
        user_message="Question", runtime=TurnRuntimeContext(consult_partner_id="panda")
    )
    conn = connection_for_turn(context)
    assert conn == {"name": "Panda", "kind": "partner", "partner_id": "panda", "cwd": ""}
    assert SubagentCapability().finish_instruction(context, "Must consult first")


def test_legacy_partner_kb_is_not_a_subagent_selection(monkeypatch):
    _bind(monkeypatch, kind="partner")
    context = UnifiedContext(user_message="hi", knowledge_bases=["myagent"])
    assert not SubagentCapability().is_active(context)


def test_exclusive_turn_attempts_native_tools_on_local_provider(monkeypatch) -> None:
    """Issue #3888: a vLLM-backed turn must still offer ``consult_subagent``.

    Local providers are opted out of native tool calling for ordinary chat,
    but an exclusive capability's owned tools are the whole surface — without
    schemas the model can only emit the call as text and the turn ends.
    """
    from deeptutor.agents.loop.pipeline import AgenticLoopPipeline

    pipeline = object.__new__(AgenticLoopPipeline)
    pipeline.binding = "vllm"
    pipeline.model = "qwen3-30b-a3b-instruct-2507"
    context = UnifiedContext(user_message="hi", knowledge_bases=["myagent"])

    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.any_exclusive_capability_active",
        lambda _context: True,
    )
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.catalog_capability_override",
        lambda *_args: None,
    )
    assert pipeline._can_use_native_tool_calling() is False
    assert pipeline._use_native_tools(context, ["consult_subagent", "ask_user"]) is True

    # An explicit user declaration that the model has no tool support wins.
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.catalog_capability_override",
        lambda *_args: False,
    )
    assert pipeline._use_native_tools(context, ["consult_subagent", "ask_user"]) is False

    # Ordinary (non-exclusive) chat on a local provider stays opted out.
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.any_exclusive_capability_active",
        lambda _context: False,
    )
    monkeypatch.setattr(
        "deeptutor.agents.loop.pipeline.catalog_capability_override",
        lambda *_args: None,
    )
    assert pipeline._use_native_tools(context, ["web_search"]) is False
    assert pipeline._use_native_tools(context, []) is False


# ---- session serialization & concurrency -------------------------------------


class _SignalingLock(asyncio.Lock):
    def __init__(self, on_wait: asyncio.Event) -> None:
        super().__init__()
        self._on_wait = on_wait

    async def acquire(self) -> bool:
        if self.locked():
            self._on_wait.set()
        return await super().acquire()


def _watch_session_lock(monkeypatch, sess_mod) -> asyncio.Event:
    """Signal an event the moment a second caller blocks on ``session_lock``."""
    waiter_queued = asyncio.Event()
    entry_cls = getattr(sess_mod, "_LockEntry", None)
    if entry_cls is not None:

        def _make_entry(_lock=None, refs: int = 0):
            return entry_cls(_SignalingLock(waiter_queued), refs)

        monkeypatch.setattr(sess_mod, "_LockEntry", _make_entry)
    return waiter_queued


async def _wait_for_contention(
    waiter_queued: asyncio.Event, second_entered: asyncio.Event, *, timeout: float = 2.0
) -> None:
    """Wait until the second caller either queues on the lock or overlaps in the backend."""
    t_wait = asyncio.create_task(waiter_queued.wait())
    t_overlap = asyncio.create_task(second_entered.wait())
    try:
        done, pending = await asyncio.wait(
            (t_wait, t_overlap), timeout=timeout, return_when=asyncio.FIRST_COMPLETED
        )
        for p in pending:
            p.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        assert done, "timed out waiting for second consultation to contend"
    finally:
        for t in (t_wait, t_overlap):
            if not t.done():
                t.cancel()


class _ControlledBackend:
    """Driver-controlled async backend using asyncio.Event (no sleeps)."""

    kind = "claude_code"

    def __init__(self, *, fail_on: set[str] | None = None) -> None:
        self.in_flight = 0
        self.max_in_flight = 0
        self.calls: list[tuple[str, str | None]] = []
        self.entered: dict[str, asyncio.Event] = {}
        self.release: dict[str, asyncio.Event] = {}
        self.second_entered = asyncio.Event()
        self.fail_on = set(fail_on or ())
        self._next_id = 0

    def gate(self, question: str) -> tuple[asyncio.Event, asyncio.Event]:
        ent, rel = asyncio.Event(), asyncio.Event()
        self.entered[question] = ent
        self.release[question] = rel
        return ent, rel

    async def consult(
        self,
        question: str,
        *,
        on_event,
        cwd=None,
        session_id=None,
        config=None,
        images=None,
        partner_id=None,
    ) -> ConsultResult:
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        if self.in_flight >= 2:
            self.second_entered.set()
        self.calls.append((question, session_id))
        if question in self.entered:
            self.entered[question].set()
        try:
            if question in self.release:
                await asyncio.wait_for(self.release[question].wait(), timeout=2.0)
            if question in self.fail_on:
                raise RuntimeError(f"boom:{question}")
            if not session_id:
                self._next_id += 1
                sid = f"sess-{self._next_id}"
            else:
                sid = session_id
            await on_event(SubagentEvent(kind="result", text=f"answer:{question}"))
            return ConsultResult(
                final_text=f"answer:{question}",
                session_id=sid,
                success=True,
                event_count=1,
            )
        finally:
            self.in_flight -= 1


async def _dispatch_consults(
    ctx: UnifiedContext,
    tool_calls: list[dict],
    *,
    cap: SubagentCapability | None = None,
    extra_tools: tuple = (),
):
    from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls
    from deeptutor.runtime.registry.tool_registry import ToolRegistry
    from deeptutor.runtime.stream_bus import StreamBus

    reg = ToolRegistry()
    reg.register(ConsultSubagentTool())
    for extra in extra_tools:
        reg.register(extra)
    capability = cap or SubagentCapability()
    return await dispatch_tool_calls(
        tool_calls=tool_calls,
        context=ctx,
        stream=StreamBus(),
        source="chat",
        stage="responding",
        iteration_index=0,
        registry=reg,
        kwarg_augmenter=capability.augment_kwargs,
        rebinding_tools=frozenset(getattr(capability, "rebinding_tools", ())),
    )


def _consult_calls(*questions: str) -> list[dict]:
    return [
        {"id": f"tc{i}", "name": "consult_subagent", "arguments": json.dumps({"question": q})}
        for i, q in enumerate(questions, start=1)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("existing_sid", "expected_calls"),
    [
        (None, [("Q1", None), ("Q2", "sess-1")]),
        ("sess-0", [("Q1", "sess-0"), ("Q2", "sess-0")]),
    ],
    ids=["fresh_session", "existing_session"],
)
async def test_parallel_consults_serialize_on_same_session(
    monkeypatch, tmp_path, existing_sid, expected_calls
) -> None:
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    waiter_queued = _watch_session_lock(monkeypatch, sess)
    skey = sess.session_key("chat-serial", "myagent")
    if existing_sid:
        sess.remember_session(skey, existing_sid, kind="claude_code")
    _bind(monkeypatch)
    backend = _ControlledBackend()
    q1_entered, q1_release = backend.gate("Q1")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        session_id="chat-serial",
        runtime=TurnRuntimeContext(subagent_consult_budget=2),
    )
    task = asyncio.create_task(_dispatch_consults(ctx, _consult_calls("Q1", "Q2")))
    await asyncio.wait_for(q1_entered.wait(), timeout=2.0)
    await _wait_for_contention(waiter_queued, backend.second_entered)
    assert waiter_queued.is_set() and backend.in_flight == 1
    q1_release.set()
    outcome = await asyncio.wait_for(task, timeout=2.0)

    expected_sid = existing_sid or "sess-1"
    assert backend.max_in_flight == 1
    assert backend.calls == expected_calls
    assert sess.get_session(skey) == expected_sid
    assert ctx.extension("subagent")["session"]["session_id"] == expected_sid
    assert "[1 consult(s) left" in outcome.tool_messages[0]["content"]
    assert "[No consults left" in outcome.tool_messages[1]["content"]
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_waiting_consult_reads_latest_session(monkeypatch, tmp_path) -> None:
    """Two independent state dicts sharing one persisted session_key: the waiter
    must re-read the registry inside the lock rather than using its stale seed."""
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    waiter_queued = _watch_session_lock(monkeypatch, sess)
    backend = _ControlledBackend()
    q1_entered, q1_release = backend.gate("Q1")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    tool = ConsultSubagentTool()
    skey = sess.session_key("chat-wait", "myagent")
    state_a: dict = {"count": 0, "session_id": None, "name": "myagent", "_seeded": True}
    state_b: dict = {"count": 0, "session_id": None, "name": "myagent", "_seeded": True}

    t1 = asyncio.create_task(
        tool.execute(question="Q1", _subagent={**_spec(state_a), "session_key": skey})
    )
    await asyncio.wait_for(q1_entered.wait(), timeout=2.0)
    t2 = asyncio.create_task(
        tool.execute(question="Q2", _subagent={**_spec(state_b), "session_key": skey})
    )
    await _wait_for_contention(waiter_queued, backend.second_entered)
    assert waiter_queued.is_set() and backend.in_flight == 1
    q1_release.set()
    await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2.0)

    assert backend.calls == [("Q1", None), ("Q2", "sess-1")]
    assert state_b["session_id"] == "sess-1"
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_missing_registry_entry_does_not_resume_stale_seed(monkeypatch, tmp_path) -> None:
    """When a persisted session_key has been cleared from the registry, the tool
    must not fall back to a stale in-memory session_id."""
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    skey = sess.session_key("chat-cleared", "myagent")
    sess.remember_session(skey, "sess-old", kind="claude_code")
    _bind(monkeypatch)
    backend = _ControlledBackend()
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    ctx = UnifiedContext(user_message="hi", knowledge_bases=["myagent"], session_id="chat-cleared")
    spec = SubagentCapability().augment_kwargs("consult_subagent", {"question": "Q1"}, ctx)[
        "_subagent"
    ]
    assert spec["state"]["session_id"] == "sess-old"

    # Clear the persisted registry entry directly (without disconnecting the
    # connection) to verify the tool does not resume a stale in-memory seed.
    (tmp_path / "subagent_sessions.json").write_text("{}", encoding="utf-8")
    assert sess.get_session(skey) is None

    await ConsultSubagentTool().execute(question="Q1", _subagent=spec)
    assert backend.calls == [("Q1", None)]
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_disconnected_connection_blocks_inflight_writeback_and_clears_state(
    monkeypatch, tmp_path
) -> None:
    """Disconnecting while consult_subagent is in flight must skip remember_session
    and clear state['session_id'] so the deleted mapping is not resurrected."""
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    skey = sess.session_key("chat-inflight-disc", "myagent")
    sess.remember_session(skey, "sess-old", kind="claude_code")
    _bind(monkeypatch)
    backend = _ControlledBackend()
    q1_entered, q1_release = backend.gate("Q1")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        session_id="chat-inflight-disc",
        runtime=TurnRuntimeContext(subagent_consult_budget=2),
    )
    spec = SubagentCapability().augment_kwargs("consult_subagent", {"question": "Q1"}, ctx)[
        "_subagent"
    ]
    t1 = asyncio.create_task(ConsultSubagentTool().execute(question="Q1", _subagent=spec))
    await asyncio.wait_for(q1_entered.wait(), timeout=2.0)

    sess.forget_connection("myagent")
    assert sess.get_session(skey) is None

    q1_release.set()
    res = await asyncio.wait_for(t1, timeout=2.0)
    assert res.success is True
    assert sess.get_session(skey) is None
    assert spec["state"]["session_id"] is None
    assert getattr(sess, "_session_locks", {}) == {}

    # A second round in the same turn (using cached binding) must refuse to run.
    spec2 = SubagentCapability().augment_kwargs("consult_subagent", {"question": "Q2"}, ctx)[
        "_subagent"
    ]
    res2 = await ConsultSubagentTool().execute(question="Q2", _subagent=spec2)
    assert res2.success is False
    assert "disconnected" in res2.content.lower()
    assert backend.calls == [("Q1", "sess-old")]
    assert sess.get_session(skey) is None


@pytest.mark.asyncio
async def test_disconnected_connection_rejects_queued_stream_gap_and_qualified_ref(
    monkeypatch, tmp_path
) -> None:
    """Queued waiters, disconnect during question streaming, and qualified KB refs
    with nonzero generations all follow the canonical connection lifecycle."""
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    # Advance generation before binding a qualified ref ('admin:kb:myagent' -> 'myagent').
    sess.forget_connection("myagent")
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_metadata",
        lambda ref: (
            {
                "name": "myagent",
                "type": "subagent",
                "agent_kind": "claude_code",
                "cwd": "",
                "connection_id": "conn-q",
            }
            if ref == "admin:kb:myagent"
            else None
        ),
    )
    backend = _ControlledBackend()
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["admin:kb:myagent"],
        session_id="chat-qual",
        runtime=TurnRuntimeContext(subagent_consult_budget=2),
    )
    spec = SubagentCapability().augment_kwargs("consult_subagent", {"question": "Q1"}, ctx)[
        "_subagent"
    ]
    # Valid consult with nonzero generation succeeds.
    res_ok = await ConsultSubagentTool().execute(question="Q1", _subagent=spec)
    assert res_ok.success is True
    assert backend.calls == [("Q1", None)]

    # Disconnect during await _stream("question", ...) must abort before backend.consult.
    async def disconnecting_sink(_kind, _text, metadata):
        if metadata.get("subagent_channel") == "question":
            sess.forget_connection("myagent")

    res_gap = await ConsultSubagentTool().execute(
        question="Q2", _subagent=spec, event_sink=disconnecting_sink
    )
    assert res_gap.success is False
    assert "disconnected" in res_gap.content.lower()
    assert backend.calls == [("Q1", None)]
    assert spec["state"]["session_id"] is None
    assert sess.get_session(sess.session_key("chat-qual", "myagent")) is None
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_sessionless_disconnect_clears_state_on_error_and_cancel(
    monkeypatch, tmp_path
) -> None:
    """In sessionless turns, disconnect during a failing or cancelled consult
    still clears stale state['session_id']."""
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    backend = _ControlledBackend(fail_on={"Q-err"})
    err_entered, err_release = backend.gate("Q-err")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    state = {"count": 0, "session_id": "sess-prior", "name": "myagent"}
    spec = _spec(state, budget=3)
    t_err = asyncio.create_task(ConsultSubagentTool().execute(question="Q-err", _subagent=spec))
    await asyncio.wait_for(err_entered.wait(), timeout=2.0)
    sess.forget_connection("myagent")
    err_release.set()
    res = await asyncio.wait_for(t_err, timeout=2.0)
    assert res.success is False
    assert state["session_id"] is None
    assert getattr(sess, "_session_locks", {}) == {}

    # Independent cancellation path: disconnect + task.cancel() also clears state.
    cancel_entered, _cancel_release = backend.gate("Q-cancel")
    state_cancel = {"count": 0, "session_id": "sess-prior-cancel", "name": "myagent"}
    spec_cancel = _spec(state_cancel, budget=3)
    t_cancel = asyncio.create_task(
        ConsultSubagentTool().execute(question="Q-cancel", _subagent=spec_cancel)
    )
    await asyncio.wait_for(cancel_entered.wait(), timeout=2.0)
    sess.forget_connection("myagent")
    t_cancel.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t_cancel
    assert state_cancel["session_id"] is None
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_sessionless_turn_consults_are_serialized(monkeypatch) -> None:
    from deeptutor.services.subagent import sessions as sess

    waiter_queued = _watch_session_lock(monkeypatch, sess)
    _bind(monkeypatch)
    backend = _ControlledBackend()
    q1_entered, q1_release = backend.gate("Q1")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        session_id="",
        runtime=TurnRuntimeContext(subagent_consult_budget=2),
    )
    task = asyncio.create_task(_dispatch_consults(ctx, _consult_calls("Q1", "Q2")))
    await asyncio.wait_for(q1_entered.wait(), timeout=2.0)
    await _wait_for_contention(waiter_queued, backend.second_entered)
    assert waiter_queued.is_set() and backend.in_flight == 1
    q1_release.set()
    await asyncio.wait_for(task, timeout=2.0)

    assert backend.max_in_flight == 1
    assert backend.calls == [("Q1", None), ("Q2", "sess-1")]
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_cancellation_during_question_event_cleans_staged_images(
    monkeypatch, tmp_path
) -> None:
    from deeptutor.capabilities.subagent import tools as subagent_tools
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    staged_dir = tmp_path / "staged-img-dir"
    staged_dir.mkdir()
    staged_file = staged_dir / "pic.png"
    staged_file.write_bytes(b"png")

    monkeypatch.setattr(
        subagent_tools, "_stage_images", lambda _imgs: (str(staged_dir), [str(staged_file)])
    )
    backend = _ControlledBackend()
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    skey = sess.session_key("chat-cancel-img", "myagent")
    state: dict = {"count": 0, "session_id": None, "name": "myagent"}
    spec = {**_spec(state, budget=2), "session_key": skey, "images": ["img"]}

    async def cancel_on_question(_event_type, _msg, metadata=None):
        if (metadata or {}).get("subagent_channel") == "question":
            raise asyncio.CancelledError

    tool = ConsultSubagentTool()
    with pytest.raises(asyncio.CancelledError):
        await tool.execute(question="Q1", _subagent=spec, event_sink=cancel_on_question)

    assert not staged_dir.exists()
    assert backend.calls == []
    assert getattr(sess, "_session_locks", {}) == {}

    monkeypatch.setattr(subagent_tools, "_stage_images", lambda _imgs: (None, []))
    res = await tool.execute(question="Q2", _subagent=spec)
    assert res.success is True
    assert backend.calls == [("Q2", None)]


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_block_next_consult(monkeypatch, tmp_path) -> None:
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    waiter_queued = _watch_session_lock(monkeypatch, sess)
    backend = _ControlledBackend()
    q1_entered, q1_release = backend.gate("Q1")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    tool = ConsultSubagentTool()
    skey = sess.session_key("chat-waiter-cancel", "myagent")
    state: dict = {"count": 0, "session_id": None, "name": "myagent"}
    spec = {**_spec(state, budget=2), "session_key": skey}

    t1 = asyncio.create_task(tool.execute(question="Q1", _subagent=spec))
    await asyncio.wait_for(q1_entered.wait(), timeout=2.0)

    t2 = asyncio.create_task(tool.execute(question="Q2", _subagent=spec))
    await _wait_for_contention(waiter_queued, backend.second_entered)
    assert waiter_queued.is_set() and backend.in_flight == 1
    t2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t2

    assert state["count"] == 1
    q1_release.set()
    assert (await asyncio.wait_for(t1, timeout=2.0)).success is True

    res3 = await tool.execute(question="Q3", _subagent=spec)
    assert res3.success is True
    assert backend.calls == [("Q1", None), ("Q3", "sess-1")]
    assert state["count"] == 2
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_cancelled_lock_holder_releases_next_consult(monkeypatch, tmp_path) -> None:
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    waiter_queued = _watch_session_lock(monkeypatch, sess)
    backend = _ControlledBackend()
    q1_entered, _q1_release = backend.gate("Q1")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    tool = ConsultSubagentTool()
    skey = sess.session_key("chat-holder-cancel", "myagent")
    state: dict = {"count": 0, "session_id": None, "name": "myagent"}
    spec = {**_spec(state, budget=2), "session_key": skey}

    t1 = asyncio.create_task(tool.execute(question="Q1", _subagent=spec))
    await asyncio.wait_for(q1_entered.wait(), timeout=2.0)
    t2 = asyncio.create_task(tool.execute(question="Q2", _subagent=spec))
    await _wait_for_contention(waiter_queued, backend.second_entered)
    assert waiter_queued.is_set() and backend.in_flight == 1
    assert backend.calls == [("Q1", None)]

    t1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t1

    res2 = await asyncio.wait_for(t2, timeout=2.0)
    assert res2.success is True
    assert backend.max_in_flight == 1
    assert backend.calls == [("Q1", None), ("Q2", None)]
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_different_sessions_and_user_scopes_remain_concurrent(monkeypatch, tmp_path) -> None:
    from contextvars import ContextVar

    from deeptutor.services.subagent import sessions as sess

    scope_path: ContextVar[str] = ContextVar("scope_path", default="user-a")
    monkeypatch.setattr(sess, "_path", lambda: tmp_path / scope_path.get() / "sessions.json")
    backend = _ControlledBackend()
    q1_entered, q1_release = backend.gate("Q1")
    q2_entered, q2_release = backend.gate("Q2")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)
    tool = ConsultSubagentTool()

    # Different chat sessions under the same user scope stay concurrent.
    t1 = asyncio.create_task(
        tool.execute(
            question="Q1",
            _subagent={
                **_spec({"count": 0, "session_id": None, "name": "myagent"}),
                "session_key": sess.session_key("chat-A", "myagent"),
            },
        )
    )
    t2 = asyncio.create_task(
        tool.execute(
            question="Q2",
            _subagent={
                **_spec({"count": 0, "session_id": None, "name": "myagent"}),
                "session_key": sess.session_key("chat-B", "myagent"),
            },
        )
    )
    await asyncio.wait_for(asyncio.gather(q1_entered.wait(), q2_entered.wait()), timeout=2.0)
    assert backend.max_in_flight == 2
    q1_release.set()
    q2_release.set()
    await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2.0)

    # Same session_key under different user scopes also stays concurrent.
    backend2 = _ControlledBackend()
    u1_entered, u1_release = backend2.gate("U1")
    u2_entered, u2_release = backend2.gate("U2")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend2)
    shared_key = sess.session_key("same-chat", "myagent")

    async def run_for(user_dir: str, question: str) -> None:
        scope_path.set(user_dir)
        await tool.execute(
            question=question,
            _subagent={
                **_spec({"count": 0, "session_id": None, "name": "myagent"}),
                "session_key": shared_key,
            },
        )

    ut1 = asyncio.create_task(run_for("user-a", "U1"))
    ut2 = asyncio.create_task(run_for("user-b", "U2"))
    await asyncio.wait_for(asyncio.gather(u1_entered.wait(), u2_entered.wait()), timeout=2.0)
    assert backend2.max_in_flight == 2
    u1_release.set()
    u2_release.set()
    await asyncio.wait_for(asyncio.gather(ut1, ut2), timeout=2.0)
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_unrelated_tools_remain_concurrent(monkeypatch, tmp_path) -> None:
    from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    _bind(monkeypatch)
    backend = _ControlledBackend()
    q1_entered, q1_release = backend.gate("Q1")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)
    search_finished = asyncio.Event()

    class _FastSearchTool(BaseTool):
        def get_definition(self) -> ToolDefinition:
            return ToolDefinition(
                name="web_search",
                description="fast search",
                parameters=[ToolParameter(name="query", type="string", description="q")],
            )

        async def execute(self, **kwargs) -> ToolResult:
            search_finished.set()
            return ToolResult(content=f"found:{kwargs.get('query')}")

    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        session_id="chat-coexist",
        runtime=TurnRuntimeContext(subagent_consult_budget=2),
    )
    calls = [
        *_consult_calls("Q1"),
        {"id": "tc2", "name": "web_search", "arguments": json.dumps({"query": "docs"})},
    ]
    task = asyncio.create_task(_dispatch_consults(ctx, calls, extra_tools=(_FastSearchTool(),)))
    await asyncio.wait_for(q1_entered.wait(), timeout=2.0)
    await asyncio.wait_for(search_finished.wait(), timeout=2.0)
    q1_release.set()
    outcome = await asyncio.wait_for(task, timeout=2.0)
    assert outcome.tool_call_statuses == {"tc1": "ok", "tc2": "ok"}


@pytest.mark.asyncio
async def test_backend_failure_and_persistence_failure_release_session_lock(
    monkeypatch, tmp_path
) -> None:
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    backend = _ControlledBackend(fail_on={"Q1"})
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    tool = ConsultSubagentTool()
    skey = sess.session_key("chat-errors", "myagent")
    spec = {
        **_spec({"count": 0, "session_id": None, "name": "myagent"}, budget=4),
        "session_key": skey,
    }

    assert (await tool.execute(question="Q1", _subagent=spec)).success is False
    assert getattr(sess, "_session_locks", {}) == {}

    orig_remember = sess.remember_session
    monkeypatch.setattr(
        sess, "remember_session", lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk full"))
    )
    with pytest.raises(OSError, match="disk full"):
        await tool.execute(question="Q2", _subagent=spec)
    assert getattr(sess, "_session_locks", {}) == {}

    monkeypatch.setattr(sess, "remember_session", orig_remember)
    assert (await tool.execute(question="Q3", _subagent=spec)).success is True
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_consult_budget_remains_authoritative_under_concurrency(
    monkeypatch, tmp_path
) -> None:
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    _bind(monkeypatch)
    backend = _ControlledBackend()
    q1_entered, q1_release = backend.gate("Q1")
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)

    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["myagent"],
        session_id="chat-budget",
        runtime=TurnRuntimeContext(subagent_consult_budget=2),
    )
    task = asyncio.create_task(_dispatch_consults(ctx, _consult_calls("Q1", "Q2", "Q3")))
    await asyncio.wait_for(q1_entered.wait(), timeout=2.0)
    q1_release.set()
    outcome = await asyncio.wait_for(task, timeout=2.0)

    assert len(backend.calls) == 2
    assert ctx.extension("subagent")["session"]["count"] == 2
    assert outcome.tool_call_statuses == {"tc1": "ok", "tc2": "ok", "tc3": "error"}
    assert "budget" in outcome.tool_messages[2]["content"].lower()


@pytest.mark.asyncio
async def test_partner_consults_reuse_initial_session(monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace

    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "subagent_sessions.json")
    waiter_queued = _watch_session_lock(monkeypatch, sess)
    monkeypatch.setattr(
        "deeptutor.multi_user.partner_access.assert_partner_allowed", lambda _p: None
    )
    monkeypatch.setattr(
        "deeptutor.multi_user.partner_access.visible_partner_cards",
        lambda: [{"partner_id": "panda", "name": "Panda"}],
    )

    seen_keys: list[str] = []
    p1_entered, p1_release, second_entered = asyncio.Event(), asyncio.Event(), asyncio.Event()
    in_flight = max_in_flight = 0

    class _FakeLive:
        def __init__(self, reply: str, *, gate: bool) -> None:
            self.task = None
            self.subscribers: set[asyncio.Queue] = set()
            self._reply, self._gate = reply, gate

        def subscribe(self) -> asyncio.Queue:
            q: asyncio.Queue = asyncio.Queue()
            self.subscribers.add(q)

            async def _produce() -> None:
                nonlocal in_flight, max_in_flight
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
                if in_flight >= 2:
                    second_entered.set()
                try:
                    if self._gate:
                        p1_entered.set()
                        await asyncio.wait_for(p1_release.wait(), timeout=2.0)
                    await q.put({"type": "content", "content": self._reply})
                    await q.put({"type": "done"})
                finally:
                    in_flight -= 1

            self.task = asyncio.create_task(_produce())
            return q

    class _FakePartnerManager:
        partner_exists = staticmethod(lambda pid: pid == "panda")
        get_partner = staticmethod(lambda pid: SimpleNamespace(running=True))
        subscribe_web_turn = staticmethod(lambda pid, key: None)

        def start_web_turn(self, pid: str, key: str, content: str, media=None):
            seen_keys.append(key)
            return _FakeLive(f"reply:{content}", gate=content == "P1")

    monkeypatch.setattr(
        "deeptutor.services.partners.get_partner_manager", lambda: _FakePartnerManager()
    )
    ctx = UnifiedContext(
        user_message="hi",
        session_id="chat-partner",
        runtime=TurnRuntimeContext(consult_partner_id="panda", subagent_consult_budget=2),
    )
    task = asyncio.create_task(_dispatch_consults(ctx, _consult_calls("P1", "P2")))
    await asyncio.wait_for(p1_entered.wait(), timeout=2.0)
    await _wait_for_contention(waiter_queued, second_entered)
    assert waiter_queued.is_set() and in_flight == 1
    p1_release.set()
    outcome = await asyncio.wait_for(task, timeout=2.0)

    assert outcome.tool_call_statuses == {"tc1": "ok", "tc2": "ok"}
    assert max_in_flight == 1
    assert len(seen_keys) == 2 and seen_keys[0] == seen_keys[1]
    assert getattr(sess, "_session_locks", {}) == {}

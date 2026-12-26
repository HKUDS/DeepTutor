"""Interactive Auto research matches must park before Deep Research starts."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.runtime.capability_routing.router import CapabilityRouter
from deeptutor.runtime.capability_routing.signals import collect_routing_signals
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import TurnRuntimeManager
from deeptutor.services.skill.service import SkillService


async def _noop_async(*_args, **_kwargs):
    return None


def _fake_persona_service() -> SimpleNamespace:
    return SimpleNamespace(load_for_context=lambda _name: "")


def _configure_runtime(monkeypatch: pytest.MonkeyPatch, captured: dict, tmp_path: Path) -> None:
    class FakeContextBuilder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def build(self, **_kwargs):
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class FakeOrchestrator:
        async def handle(self, context):
            captured["active_capability"] = context.active_capability
            captured["started"] = True
            captured["tools"] = list(context.enabled_tools or [])
            captured["config"] = dict(context.config_overrides or {})
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                content="ok",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(
                type=StreamEventType.DONE,
                source=context.active_capability,
                metadata={},
            )

    monkeypatch.setattr(
        "deeptutor.services.config.runtime_settings.load_system_settings",
        lambda: {"capability_routing_enabled": captured["global_enabled"]},
    )
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr(
        "deeptutor.services.skill.get_skill_service",
        lambda: SkillService(root=tmp_path / "skills", builtin_root=None),
    )
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)


@pytest.fixture(autouse=True)
def _workspace_root(tmp_path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "workspace"
    root.mkdir()
    from deeptutor.services.path_service import PathService

    paths = PathService(workspace_root=tmp_path / "data")
    monkeypatch.setattr("deeptutor.services.workspace.service.get_path_service", lambda: paths)
    monkeypatch.setenv("DEEPTUTOR_WORKSPACE_ROOT", str(root))
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS", raising=False)


def _research_payload(content: str = "write a deep research report on this topic") -> dict:
    return {
        "type": "start_turn",
        "content": content,
        "session_id": None,
        "capability": "chat",
        "tools": ["web_search", "reason"],
        "knowledge_bases": [],
        "attachments": [],
        "language": "en",
        "config": {},
    }


async def _wait_for_event(runtime: TurnRuntimeManager, turn_id: str, event_type: str) -> dict:
    async def _read() -> dict:
        async for event in runtime.subscribe_turn(turn_id, after_seq=0):
            item = event if isinstance(event, dict) else event.to_dict()
            if item.get("type") == event_type:
                return item
        raise AssertionError(f"turn ended before {event_type}")

    parked = await asyncio.wait_for(_read(), timeout=5)
    if event_type == "wait_for_input":
        for _ in range(50):
            row = await runtime.store.get_turn(turn_id)
            if row and row.get("status") == "waiting_input":
                return parked
            await asyncio.sleep(0.02)
        raise AssertionError("turn never entered waiting_input")
    return parked


def test_interactive_research_request_confirms_instead_of_routing() -> None:
    signals = collect_routing_signals(
        {
            "content": "write a deep research report on this topic",
            "capability": "chat",
            "auto_route": True,
        }
    )
    decision = CapabilityRouter().decide(signals)
    assert decision.outcome == "confirm"
    assert decision.capability == "chat"
    assert decision.suggested_capability == "deep_research"
    assert decision.requires_confirm is True
    assert decision.auto_routed is False
    assert decision.execution_hint is None


@pytest.mark.parametrize("content", ["look up a paper", "search a paper"])
def test_paper_lookup_does_not_request_research_confirmation(content: str) -> None:
    signals = collect_routing_signals(
        {"content": content, "capability": "chat", "auto_route": True}
    )
    decision = CapabilityRouter().decide(signals)
    assert decision.outcome != "confirm"
    assert decision.capability == "chat"
    assert decision.requires_confirm is False


@pytest.mark.asyncio
async def test_interactive_research_parks_before_deep_research_runs(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True, "started": False}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "research-park.db"))
    session, turn = await runtime.start_turn(_research_payload())
    parked = await _wait_for_event(runtime, turn["id"], "wait_for_input")

    row = await runtime.store.get_turn(turn["id"])
    assert row is not None
    assert row["status"] == "waiting_input"
    assert turn["capability"] == "chat"
    assert captured["started"] is False
    confirmation = (parked.get("metadata") or {}).get("research_confirmation") or {}
    assert confirmation.get("status") == "waiting_input"
    assert confirmation.get("choices") == ["background", "foreground", "chat"]
    assert confirmation.get("chat_snapshot", {}).get("tools") == ["web_search", "reason"]
    route = (parked.get("metadata") or {}).get("capability_route") or {}
    assert route.get("outcome") == "confirm"
    assert route.get("auto_routed") is False

    accepted = await runtime.submit_user_reply(turn["id"], text="foreground")
    assert accepted is True
    events = []
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(event if isinstance(event, dict) else event.to_dict())
    route_idx = next(
        idx
        for idx, event in enumerate(events)
        if event["type"] == "progress"
        and event.get("source") == "capability_routing"
        and ((event.get("metadata") or {}).get("capability_route") or {}).get("outcome")
        == "route"
    )
    content_idx = next(idx for idx, event in enumerate(events) if event["type"] == "content")
    done_idx = next(idx for idx, event in enumerate(events) if event["type"] == "done")
    assert route_idx < content_idx < done_idx
    live_route = (events[route_idx].get("metadata") or {}).get("capability_route") or {}
    assert live_route.get("capability") == "deep_research"
    assert live_route.get("auto_routed") is True
    assert live_route.get("execution_hint") == "foreground"
    assert events[route_idx].get("content") == ""
    assert any(event["type"] == "done" for event in events)
    assert captured["started"] is True
    assert captured["active_capability"] == "deep_research"
    assert captured["config"]["mode"] == "report"
    assert captured["config"]["depth"] == "standard"
    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    assert detail["preferences"]["capability"] == "chat"


@pytest.mark.asyncio
async def test_research_chat_choice_runs_chat_with_original_tools(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True, "started": False}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "research-chat.db"))
    _session, turn = await runtime.start_turn(_research_payload())
    await _wait_for_event(runtime, turn["id"], "wait_for_input")
    assert captured["started"] is False

    accepted = await runtime.submit_user_reply(turn["id"], text="chat")
    assert accepted is True
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    assert captured["started"] is True
    assert captured["active_capability"] == "chat"
    assert captured["tools"] == ["web_search", "reason"]


@pytest.mark.asyncio
async def test_parked_research_choice_survives_event_replay(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True, "started": False}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "research-replay.db"))
    session, turn = await runtime.start_turn(_research_payload())
    await _wait_for_event(runtime, turn["id"], "wait_for_input")

    replayed = []
    for _ in range(50):
        replayed = await runtime.store.get_turn_events(turn["id"], after_seq=0)
        if any(event["type"] == "wait_for_input" for event in replayed):
            break
        await asyncio.sleep(0.02)
    parked = next(event for event in replayed if event["type"] == "wait_for_input")
    confirmation = (parked.get("metadata") or {}).get("research_confirmation") or {}
    row = await runtime.store.get_turn(turn["id"])
    detail = await runtime.store.get_session(session["id"])

    assert row is not None and row["status"] == "waiting_input"
    assert confirmation.get("choices") == ["background", "foreground", "chat"]
    assert confirmation.get("turn_id") == turn["id"]
    assert captured["started"] is False
    assert detail is not None
    assert str(detail.get("status") or "") in {"waiting_input", "running"}

    accepted = await runtime.submit_user_reply(turn["id"], text="chat")
    assert accepted is True
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass


@pytest.mark.asyncio
async def test_foreground_research_accepts_execution_hint_without_text(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True, "started": False}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "research-hint.db"))
    _session, turn = await runtime.start_turn(_research_payload())
    await _wait_for_event(runtime, turn["id"], "wait_for_input")
    accepted = await runtime.submit_user_reply(turn["id"], execution_hint="foreground")
    assert accepted is True
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    assert captured["started"] is True
    assert captured["active_capability"] == "deep_research"
    assert captured["config"]["mode"] == "report"

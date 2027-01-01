"""Regression coverage for pre-execution chat quiz routing (#807)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from deeptutor.core.stream import StreamEvent, StreamEventType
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
            captured["metadata"] = context.metadata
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


async def _run_quiz_turn(tmp_path, captured: dict, config: dict | None = None):
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "routing.db"))
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please generate 3 quiz questions",
            "session_id": None,
            "capability": "chat",
            "tools": ["web_search", "brainstorm"],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": config or {},
        }
    )
    events = []
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(_event)
    done = next(event for event in events if event["type"] == "done")
    captured["done_metadata"] = done["metadata"]
    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    return turn, detail


@pytest.mark.asyncio
async def test_quiz_requests_stay_in_chat_by_default(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": False}
    _configure_runtime(monkeypatch, captured, tmp_path)

    turn, session = await _run_quiz_turn(tmp_path, captured)

    assert turn["capability"] == "chat"
    assert captured["active_capability"] == "chat"
    assert captured["metadata"]["capability_route"] is None
    assert "capability_route" not in captured["done_metadata"]
    assert session["preferences"]["capability"] == "chat"


@pytest.mark.asyncio
async def test_enabled_explicit_quiz_routes_for_one_turn(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    turn, session = await _run_quiz_turn(tmp_path, captured)

    assert turn["capability"] == "deep_question"
    assert captured["active_capability"] == "deep_question"
    assert captured["metadata"]["capability_route"]["auto_routed"] is True
    assert captured["metadata"]["capability_route"]["strategy"] == "rule"
    assert captured["done_metadata"]["capability_route"]["capability"] == "deep_question"
    assert session["preferences"]["capability"] == "chat"


@pytest.mark.asyncio
async def test_auto_route_false_overrides_global_setting(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    turn, session = await _run_quiz_turn(tmp_path, captured, {"auto_route": False})

    assert turn["capability"] == "chat"
    assert captured["active_capability"] == "chat"
    assert session["preferences"]["capability"] == "chat"


@pytest.mark.asyncio
async def test_per_turn_flag_opts_in_when_global_default_is_off(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": False}
    _configure_runtime(monkeypatch, captured, tmp_path)

    turn, session = await _run_quiz_turn(tmp_path, captured, {"auto_route": True})

    assert turn["capability"] == "deep_question"
    assert captured["active_capability"] == "deep_question"
    assert session["preferences"]["capability"] == "chat"


async def _run_turn(runtime: TurnRuntimeManager, payload: dict) -> tuple[dict, dict]:
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            **payload,
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    return session, turn


@pytest.mark.asyncio
async def test_a_one_turn_quiz_leaves_the_conversation_in_chat(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reading "Quiz me" runs one turn in the quiz engine. The next message
    is still chat, so the quiz settings card must not open under it."""
    captured: dict = {"global_enabled": False}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "once.db"))

    session, _ = await _run_turn(
        runtime, {"content": "hello", "session_id": None, "capability": "chat", "config": {}}
    )
    _, turn = await _run_turn(
        runtime,
        {
            "content": "Quiz me on this page",
            "session_id": session["id"],
            "capability": "deep_question",
            "capability_once": True,
            "config": {"mode": "custom", "num_questions": 3},
        },
    )

    assert turn["capability"] == "deep_question"
    assert captured["active_capability"] == "deep_question"
    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    assert detail["preferences"]["capability"] == "chat"
    messages = await runtime.store.get_messages(session["id"])
    quiz_request = [row for row in messages if row["role"] == "user"][-1]
    # Recorded, so a regenerate runs as a quiz once again — and only once.
    assert quiz_request["metadata"]["request_snapshot"]["capabilityOnce"] is True

    _, again = await runtime.regenerate_last_turn(session["id"])
    async for _event in runtime.subscribe_turn(again["id"], after_seq=0):
        pass
    assert again["capability"] == "deep_question"
    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    assert detail["preferences"]["capability"] == "chat"


@pytest.mark.asyncio
async def test_choosing_quiz_mode_still_makes_it_the_conversations_mode(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": False}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "mode.db"))

    session, _ = await _run_turn(
        runtime,
        {
            "content": "Quiz me",
            "session_id": None,
            "capability": "deep_question",
            "config": {"mode": "custom", "num_questions": 3},
        },
    )

    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    assert detail["preferences"]["capability"] == "deep_question"


async def _run_auto_turn(tmp_path, captured: dict, content: str, db_name: str):
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / db_name))
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": content,
            "session_id": None,
            "capability": "chat",
            "tools": ["web_search"],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    return session, turn, detail


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "capability", "db_name"),
    [
        ("Please generate 3 quiz questions", "deep_question", "quiz-auto.db"),
        (
            "Please give a complete step-by-step solution for x^2 = 4",
            "deep_solve",
            "solve-auto.db",
        ),
        ("Please draw a diagram of the water cycle", "visualize", "viz-auto.db"),
    ],
)
async def test_auto_switches_explicit_requests_without_rewriting_saved_mode(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    content: str,
    capability: str,
    db_name: str,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    session, turn, detail = await _run_auto_turn(tmp_path, captured, content, db_name)

    assert turn["capability"] == capability
    assert captured["active_capability"] == capability
    assert captured["metadata"]["capability_route"]["auto_routed"] is True
    assert captured["metadata"]["capability_route"]["capability"] == capability
    assert detail["preferences"]["capability"] == "chat"

    follow_runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / db_name))
    _session, follow_turn = await follow_runtime.start_turn(
        {
            "type": "start_turn",
            "content": "What is formative assessment?",
            "session_id": session["id"],
            "capability": "chat",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in follow_runtime.subscribe_turn(follow_turn["id"], after_seq=0):
        pass
    assert follow_turn["capability"] == "chat"
    follow_detail = await follow_runtime.store.get_session(session["id"])
    assert follow_detail is not None
    assert follow_detail["preferences"]["capability"] == "chat"


@pytest.mark.asyncio
async def test_confirm_outcome_preserves_unstripped_chat_snapshot(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.runtime.capability_routing.router import RouteDecision

    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    def _confirm_research(*_args, **_kwargs):
        return RouteDecision(
            requested_capability="chat",
            capability="chat",
            default_capability="chat",
            workspace_mode="",
            strategy="rule",
            outcome="confirm",
            confidence=0.96,
            margin=1.0,
            reason="The user explicitly asked for deep research.",
            requires_confirm=True,
            suggested_capability="deep_research",
            auto_routed=False,
        )

    monkeypatch.setattr(
        "deeptutor.services.session.turns.request_preparer.decide_from_payload",
        _confirm_research,
    )

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "confirm-snapshot.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please write a deep research report on photosynthesis",
            "session_id": None,
            "capability": "chat",
            "tools": ["web_search", "reason"],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    execution = runtime._executions[turn["id"]]
    snapshot = execution.payload["research_confirmation"]["chat_snapshot"]
    assert snapshot["tools"] == ["web_search", "reason"]
    assert snapshot["config"] == {}
    assert turn["capability"] == "chat"
    parked = False
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        item = event if isinstance(event, dict) else event.to_dict()
        if item.get("type") == "wait_for_input":
            parked = True
            break
    assert parked is True
    for _ in range(50):
        row = await runtime.store.get_turn(turn["id"])
        if row and row.get("status") == "waiting_input":
            break
        await asyncio.sleep(0.02)
    assert await runtime.submit_user_reply(turn["id"], text="chat") is True
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass


@pytest.mark.asyncio
async def test_auto_near_miss_records_abstain_decision(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "near-miss.db"))
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Quiz me",
            "session_id": None,
            "capability": "chat",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    events = []
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(event if isinstance(event, dict) else event.to_dict())
    done = next(event for event in events if event["type"] == "done")

    assert turn["capability"] == "chat"
    assert captured["active_capability"] == "chat"
    route = captured["metadata"]["capability_route"]
    assert route["outcome"] == "abstain"
    assert route["capability"] == "chat"
    assert route["auto_routed"] is False
    assert route["strategy"] == "fallback"
    assert done["metadata"]["capability_route"]["outcome"] == "abstain"
    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    assert detail["preferences"]["capability"] == "chat"


@pytest.mark.asyncio
async def test_return_to_chat_only_writes_session_auto_route_false(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.api.routers import sessions as sessions_router

    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "chat-only.db"))
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please generate 3 quiz questions",
            "session_id": None,
            "capability": "chat",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    assert turn["capability"] == "deep_question"

    monkeypatch.setattr(sessions_router, "get_session_store", lambda: runtime.store)
    updated = await sessions_router.update_session_auto_route(
        session["id"],
        sessions_router.SessionAutoRouteRequest(auto_route=False),
    )
    assert updated["session"]["preferences"]["auto_route"] is False

    follow_session, follow_turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please generate 3 quiz questions",
            "session_id": session["id"],
            "capability": "chat",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(follow_turn["id"], after_seq=0):
        pass
    assert follow_turn["capability"] == "chat"
    detail = await runtime.store.get_session(follow_session["id"])
    assert detail is not None
    assert detail["preferences"]["auto_route"] is False
    assert detail["preferences"]["capability"] == "chat"


@pytest.mark.asyncio
async def test_ordinary_send_does_not_write_session_auto_route(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "omit-auto.db"))
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "What is formative assessment?",
            "session_id": None,
            "capability": "chat",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    assert "auto_route" not in detail["preferences"]


@pytest.mark.asyncio
async def test_mastery_workspace_suggests_quiz_without_switching(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "mastery-suggest.db"))
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please generate 3 quiz questions",
            "session_id": None,
            "capability": "chat",
            "workspace_mode": "mastery_path",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    route = runtime._executions[turn["id"]].payload["capability_route"]

    assert turn["capability"] != "deep_question"
    assert route["outcome"] == "suggest"
    assert route["capability"] == "mastery_path"
    assert route["suggested_capability"] == "deep_question"
    assert route["auto_routed"] is False
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    if captured.get("active_capability"):
        assert captured["active_capability"] != "deep_question"


@pytest.mark.asyncio
async def test_reading_workspace_suggests_visualize_without_switching(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "reading-suggest.db"))
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please draw a diagram of the water cycle",
            "session_id": None,
            "capability": "chat",
            "workspace_mode": "immersive_reading",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    events = []
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(event if isinstance(event, dict) else event.to_dict())
    done = next(event for event in events if event["type"] == "done")
    route = done["metadata"]["capability_route"]

    assert turn["capability"] != "visualize"
    assert captured["active_capability"] != "visualize"
    assert route["outcome"] == "suggest"
    assert route["suggested_capability"] == "visualize"
    assert route["auto_routed"] is False
    detail = await runtime.store.get_session(session["id"])
    assert detail is not None
    assert detail["preferences"].get("capability") != "visualize"


@pytest.mark.asyncio
async def test_sdk_omitted_auto_stays_off_even_when_global_is_on(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "sdk-auto-off.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please generate 3 quiz questions",
            "session_id": None,
            "capability": "chat",
            "entry_kind": "sdk",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert turn["capability"] == "chat"
    assert captured["active_capability"] == "chat"


@pytest.mark.asyncio
async def test_cli_research_without_yes_falls_back_to_chat(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "cli-research.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "write a deep research report on transformers",
            "session_id": None,
            "capability": "chat",
            "entry_kind": "cli",
            "auto_route": True,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    events = []
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(event if isinstance(event, dict) else event.to_dict())

    assert turn["capability"] == "chat"
    assert captured["active_capability"] == "chat"
    assert not any(event["type"] == "wait_for_input" for event in events)
    done = next(event for event in events if event["type"] == "done")
    route = done["metadata"]["capability_route"]
    assert route["outcome"] == "abstain"
    assert route["capability"] == "chat"


@pytest.mark.asyncio
async def test_cli_research_with_yes_may_start_deep_research(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "cli-research-yes.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "write a deep research report on transformers",
            "session_id": None,
            "capability": "chat",
            "entry_kind": "cli",
            "auto_route": True,
            "allow_auto_route_confirm": True,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {"mode": "report", "depth": "standard"},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert turn["capability"] == "deep_research"
    assert captured["active_capability"] == "deep_research"


@pytest.mark.asyncio
async def test_partner_turns_keep_auto_off(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "partner-auto-off.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please generate 3 quiz questions",
            "session_id": None,
            "capability": "chat",
            "entry_kind": "partner",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert turn["capability"] == "chat"
    assert captured["active_capability"] == "chat"


@pytest.mark.asyncio
async def test_cli_suggestion_only_outcome_is_ignored(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "cli-suggest.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Please generate 3 quiz questions",
            "session_id": None,
            "capability": "chat",
            "entry_kind": "cli",
            "auto_route": True,
            "workspace_mode": "mastery_path",
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    route = runtime._executions[turn["id"]].payload["capability_route"]
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert turn["capability"] != "deep_question"
    assert route["outcome"] == "abstain"
    assert route["suggested_capability"] is None
    if captured.get("active_capability"):
        assert captured["active_capability"] != "deep_question"


@pytest.mark.asyncio
async def test_followup_reply_accepts_previous_quiz_suggestion(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    store = SQLiteSessionStore(tmp_path / "followup-suggest.db")
    runtime = TurnRuntimeManager(store)
    session = await store.create_session(title="Study session")
    await store.add_message(
        session["id"],
        "user",
        "创建测验测试我对该知识的了解情况",
        capability="mastery_path",
    )
    await store.add_message(
        session["id"],
        "assistant",
        "当前仍在掌握路径回复。",
        capability="mastery_path",
        metadata={
            "capability_route": {
                "requested_capability": "mastery_path",
                "capability": "mastery_path",
                "default_capability": "mastery_path",
                "workspace_mode": "mastery_path",
                "strategy": "rule",
                "outcome": "suggest",
                "suggested_capability": "deep_question",
                "requires_confirm": False,
                "auto_routed": False,
            }
        },
    )

    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "请出题",
            "session_id": session["id"],
            "capability": "mastery_path",
            "workspace_mode": "mastery_path",
            "auto_route": True,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "zh",
            "config": {},
        }
    )
    execution_payload = runtime._executions[turn["id"]].payload
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert execution_payload["capability"] == "deep_question"
    assert execution_payload["content"] == "创建测验测试我对该知识的了解情况"
    assert execution_payload["capability_once"] is True
    assert execution_payload["capability_route"]["strategy"] == "suggestion_accept"
    assert execution_payload["capability_route"]["outcome"] == "route"


@pytest.mark.asyncio
async def test_followup_reply_accepting_research_suggestion_still_confirms(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    store = SQLiteSessionStore(tmp_path / "followup-research.db")
    runtime = TurnRuntimeManager(store)
    session = await store.create_session(title="Study session")
    await store.add_message(
        session["id"],
        "user",
        "写一份关于 Transformer 的深度研究报告",
        capability="chat",
    )
    await store.add_message(
        session["id"],
        "assistant",
        "本轮仍保持聊天。",
        capability="chat",
        metadata={
            "capability_route": {
                "requested_capability": "chat",
                "capability": "chat",
                "default_capability": "chat",
                "workspace_mode": "",
                "strategy": "rule",
                "outcome": "suggest",
                "suggested_capability": "deep_research",
                "requires_confirm": True,
                "auto_routed": False,
            }
        },
    )

    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "好的",
            "session_id": session["id"],
            "capability": "chat",
            "auto_route": True,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "zh",
            "config": {},
        }
    )
    route = runtime._executions[turn["id"]].payload["capability_route"]
    assert route["strategy"] == "suggestion_accept"
    assert route["outcome"] == "confirm"
    assert route["requires_confirm"] is True
    assert route["suggested_capability"] == "deep_research"
    await runtime.cancel_turn(turn["id"])


@pytest.mark.asyncio
async def test_auto_routed_turn_emits_live_route_event_before_content_and_done(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "live-route.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "请出几道测验题",
            "session_id": None,
            "capability": "chat",
            "auto_route": True,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "zh",
            "config": {},
        }
    )
    events = []
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(event if isinstance(event, dict) else event.to_dict())

    route_idx = next(
        idx
        for idx, event in enumerate(events)
        if event["type"] == "progress"
        and event.get("source") == "capability_routing"
        and ((event.get("metadata") or {}).get("capability_route") or {}).get("outcome") == "route"
    )
    done_idx = next(idx for idx, event in enumerate(events) if event["type"] == "done")
    assert route_idx < done_idx
    live_route = (events[route_idx].get("metadata") or {}).get("capability_route") or {}
    assert live_route.get("capability") == "deep_question"
    assert live_route.get("auto_routed") is True
    assert events[route_idx].get("content") == ""
    content_indices = [idx for idx, event in enumerate(events) if event["type"] == "content"]
    if content_indices:
        assert route_idx < content_indices[0]


@pytest.mark.asyncio
async def test_confirm_on_non_background_mode_omits_background_choice(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)
    monkeypatch.setattr(
        "deeptutor.services.config.runtime_settings.load_system_settings",
        lambda: {
            "capability_routing_enabled": True,
            "capability_routing_modes": {
                "deep_solve": {"enabled": True, "require_confirm": True},
            },
        },
    )

    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "solve-confirm.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "请给出这道题的完整解题步骤",
            "session_id": None,
            "capability": "chat",
            "auto_route": True,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "zh",
            "config": {},
        }
    )
    parked = None
    for _ in range(50):
        events = await runtime.store.get_turn_events(turn["id"], after_seq=0)
        parked = next((e for e in events if e["type"] == "wait_for_input"), None)
        if parked is not None:
            break
        await asyncio.sleep(0.02)
    assert parked is not None
    confirmation = (parked.get("metadata") or {}).get("research_confirmation") or {}
    assert confirmation.get("capability") == "deep_solve"
    assert confirmation.get("choices") == ["foreground", "chat"]
    await runtime.cancel_turn(turn["id"])


@pytest.mark.asyncio
async def test_parked_confirm_persists_user_message_and_title_before_resume(
    monkeypatch, tmp_path: Path
) -> None:
    from deeptutor.runtime.capability_routing import mode_preferences

    monkeypatch.setattr(
        mode_preferences,
        "load_runtime_mode_preferences",
        lambda: {"deep_research": {"enabled": True, "require_confirm": True}},
    )
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "parked-persist.db"))
    prompt = "Write a deep research report on quantum computing"
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": prompt,
            "session_id": None,
            "capability": "chat",
            "auto_route": True,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    parked = None
    for _ in range(50):
        events = await runtime.store.get_turn_events(turn["id"], after_seq=0)
        parked = next((e for e in events if e["type"] == "wait_for_input"), None)
        if parked is not None:
            break
        await asyncio.sleep(0.02)
    assert parked is not None

    messages_while_parked = await runtime.store.get_messages(session["id"])
    user_rows = [m for m in messages_while_parked if m.get("role") == "user"]
    assert len(user_rows) == 1
    assert user_rows[0]["content"] == prompt

    reloaded_session = await runtime.store.get_session(session["id"])
    assert reloaded_session is not None
    assert str(reloaded_session.get("title") or "").strip() == prompt

    await runtime.cancel_turn(turn["id"])

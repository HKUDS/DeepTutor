"""Hidden background child sessions stay isolated from the parent chat."""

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
            captured.setdefault("capabilities", []).append(context.active_capability)
            captured["active_capability"] = context.active_capability
            captured["language"] = getattr(context, "language", None)
            captured["tools"] = list(getattr(context, "enabled_tools", None) or [])
            captured.setdefault("sessions", []).append(context.session_id)
            hold = captured.get("hold")
            parent_ids = captured.setdefault("parent_ids", set())
            if captured.get("fail_next") and context.session_id not in parent_ids:
                captured["fail_next"] = False
                raise RuntimeError("background provider unavailable")
            if hold is not None and context.session_id not in parent_ids:
                await hold.wait()
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                content=f"{context.active_capability} result",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(
                type=StreamEventType.DONE,
                source=context.active_capability,
                metadata={},
            )

    monkeypatch.setattr(
        "deeptutor.services.config.runtime_settings.load_system_settings",
        lambda: {"capability_routing_enabled": captured.get("global_enabled", True)},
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


async def _drain(runtime: TurnRuntimeManager, turn_id: str) -> list[dict]:
    events = []
    async for event in runtime.subscribe_turn(turn_id, after_seq=0):
        events.append(event if isinstance(event, dict) else event.to_dict())
    return events


def _chat_payload(content: str, session_id: str | None = None) -> dict:
    return {
        "type": "start_turn",
        "content": content,
        "session_id": session_id,
        "capability": "chat",
        "tools": [],
        "knowledge_bases": ["kb-demo"],
        "attachments": [],
        "language": "en",
        "config": {},
    }


async def _park_research(runtime: TurnRuntimeManager, session_id: str | None = None):
    session, turn = await runtime.start_turn(
        _chat_payload("write a deep research report on transformers", session_id)
    )
    await _wait_for_event(runtime, turn["id"], "wait_for_input")
    return session, turn


@pytest.mark.asyncio
async def test_background_research_hides_child_and_frees_parent(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-research.db"))

    session, turn = await _park_research(runtime)
    captured["parent_ids"].add(session["id"])
    assert await runtime.submit_user_reply(turn["id"], text="background") is True
    parent_events = await _drain(runtime, turn["id"])
    parent_done = next(event for event in parent_events if event["type"] == "done")
    child_session_id = parent_done["metadata"]["background_task"]["session_id"]

    listed = await runtime.store.list_sessions()
    assert session["id"] in {row.get("id") or row.get("session_id") for row in listed}
    assert child_session_id not in {row.get("id") or row.get("session_id") for row in listed}

    child = await runtime.store.get_session(child_session_id)
    assert child is not None
    prefs = child["preferences"]
    assert prefs["parent_session_id"] == session["id"]
    assert prefs["session_kind"] == "background_task"
    assert prefs["capability"] == "deep_research"
    assert prefs["inherited_snapshot"]["knowledge_bases"] == ["kb-demo"]

    parent_session, parent_turn = await runtime.start_turn(
        _chat_payload("keep chatting while research runs", session["id"])
    )
    await _drain(runtime, parent_turn["id"])
    assert parent_session["id"] == session["id"]
    assert captured["active_capability"] == "chat"

    captured["hold"].set()
    child_turns = await runtime.store.list_active_turns(child_session_id)
    if child_turns:
        await _drain(runtime, child_turns[0]["id"])
    else:
        # Child may already have finished after the hold released.
        messages = await runtime.store.get_messages(child_session_id)
        assert messages

    parent_messages = await runtime.store.get_messages(session["id"])
    assert any(
        (message.get("metadata") or {}).get("background_task_result") for message in parent_messages
    )


@pytest.mark.asyncio
async def test_background_child_inherits_recent_parent_turns(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-inherit.db"))

    session, first = await runtime.start_turn(_chat_payload("we just discussed transformers"))
    await _drain(runtime, first["id"])
    _session, turn = await _park_research(runtime, session["id"])
    assert await runtime.submit_user_reply(turn["id"], text="background") is True
    events = await _drain(runtime, turn["id"])
    child_id = next(event for event in events if event["type"] == "done")["metadata"][
        "background_task"
    ]["session_id"]
    child = await runtime.store.get_session(child_id)
    snapshot = child["preferences"]["inherited_snapshot"]
    assert snapshot["recent_turns"]
    assert any(
        "transformers" in str(item.get("content") or "") for item in snapshot["recent_turns"]
    )


def test_extract_requested_question_count_handles_en_and_zh() -> None:
    from deeptutor.services.session.background_tasks import extract_requested_question_count

    assert extract_requested_question_count("Write a 5-question quiz on attention") == 5
    assert extract_requested_question_count("Quiz me with 3 questions") == 3
    assert extract_requested_question_count("帮我出 3 道关于特征值的测验题") == 3
    assert extract_requested_question_count("给我五道练习题") == 5
    assert extract_requested_question_count("出几道题") is None
    assert extract_requested_question_count("Give me 99 questions") is None


@pytest.mark.asyncio
async def test_fourth_background_child_is_refused(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-cap.db"))

    session, first = await runtime.start_turn(_chat_payload("seed parent"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, first["id"])

    for index in range(3):
        _session, turn = await runtime.start_turn(
            {
                **_chat_payload(f"quiz task {index}", session["id"]),
                "capability": "deep_question",
                "background_task": True,
            }
        )
        await _drain(runtime, turn["id"])

    with pytest.raises(RuntimeError, match="3"):
        await runtime.start_turn(
            {
                **_chat_payload("fourth background task", session["id"]),
                "capability": "deep_research",
                "background_task": True,
                "config": {"mode": "report", "depth": "standard"},
            }
        )
    captured["hold"].set()


@pytest.mark.asyncio
async def test_unsolicited_background_start_is_rejected(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-unsolicited.db"))
    session, turn = await runtime.start_turn(_chat_payload("hello"))
    await _drain(runtime, turn["id"])

    with pytest.raises(RuntimeError, match="Background"):
        await runtime.start_turn(
            {
                **_chat_payload("start hidden work", session["id"]),
                "capability": "chat",
                "background_task": True,
            }
        )


@pytest.mark.asyncio
async def test_parent_archive_cancels_running_children(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-archive.db"))
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, seed["id"])

    _session, turn = await runtime.start_turn(
        {
            **_chat_payload("draw a diagram of the water cycle", session["id"]),
            "capability": "visualize",
            "background_task": True,
        }
    )
    events = await _drain(runtime, turn["id"])
    child_id = next(event for event in events if event["type"] == "done")["metadata"][
        "background_task"
    ]["session_id"]

    from deeptutor.services.session.background_tasks import cancel_background_children

    await cancel_background_children(runtime, session["id"])
    child_turns = await runtime.store.list_active_turns(child_id)
    assert child_turns == []
    child = await runtime.store.get_session(child_id)
    assert child["preferences"]["status"] == "cancelled"
    captured["hold"].set()


@pytest.mark.asyncio
async def test_parent_archive_cancels_children_through_application_service(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    store = SQLiteSessionStore(tmp_path / "bg-archive-api.db")
    runtime = TurnRuntimeManager(store)
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, seed["id"])
    child_id = await _start_background(runtime, session["id"], "visualize", "draw archive")

    waited: list[str] = []

    class FakeTurns:
        def __init__(self) -> None:
            self.store = store

        async def cancel_turn_and_wait(self, turn_id: str) -> bool:
            waited.append(turn_id)
            return await runtime.cancel_turn(turn_id)

        async def cancel_turn(self, turn_id: str) -> bool:
            raise AssertionError("archive must await cancel_turn_and_wait")

    from deeptutor.api.routers import sessions as sessions_router

    monkeypatch.setattr(sessions_router, "get_session_store", lambda: store)
    monkeypatch.setattr(sessions_router, "_turn_application_service", lambda: FakeTurns())
    await sessions_router.update_session_organization(
        session["id"],
        sessions_router.SessionOrganizationRequest(archived=True),
    )
    assert waited
    child = await store.get_session(child_id)
    assert child["preferences"]["status"] == "cancelled"
    captured["hold"].set()


@pytest.mark.asyncio
async def test_explicit_visualize_background_launch(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": False}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-visualize.db"))
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    await _drain(runtime, seed["id"])

    _session, turn = await runtime.start_turn(
        {
            **_chat_payload("draw a diagram of the water cycle", session["id"]),
            "capability": "visualize",
            "background_task": True,
        }
    )
    events = await _drain(runtime, turn["id"])
    done = next(event for event in events if event["type"] == "done")
    child_id = done["metadata"]["background_task"]["session_id"]
    child = await runtime.store.get_session(child_id)
    assert child["preferences"]["capability"] == "visualize"
    parent = await runtime.store.get_session(session["id"])
    assert parent["preferences"].get("capability") != "visualize"


async def _start_background(
    runtime: TurnRuntimeManager,
    session_id: str,
    capability: str,
    content: str,
) -> str:
    _session, turn = await runtime.start_turn(
        {
            **_chat_payload(content, session_id),
            "capability": capability,
            "background_task": True,
            "config": {},
        }
    )
    events = await _drain(runtime, turn["id"])
    return next(event for event in events if event["type"] == "done")["metadata"][
        "background_task"
    ]["session_id"]


@pytest.mark.asyncio
async def test_three_distinct_background_modes_can_run_together(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-multi.db"))
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, seed["id"])

    child_ids = [
        await _start_background(runtime, session["id"], "deep_research", "research task"),
        await _start_background(runtime, session["id"], "visualize", "draw a diagram"),
        await _start_background(runtime, session["id"], "deep_question", "quiz task"),
    ]
    from deeptutor.services.session.background_tasks import build_parallel_task_overview

    overview = await build_parallel_task_overview(runtime.store, session["id"])
    assert overview["parent_session_id"] == session["id"]
    assert overview["active_count"] == 3
    assert overview["limit"] == 3
    assert {task["capability"] for task in overview["tasks"]} == {
        "deep_research",
        "visualize",
        "deep_question",
    }
    assert all(task["prompt"] for task in overview["tasks"])
    captured["hold"].set()
    for child_id in child_ids:
        turns = await runtime.store.list_active_turns(child_id)
        if turns:
            await _drain(runtime, turns[0]["id"])


@pytest.mark.asyncio
async def test_cancel_one_child_leaves_parent_and_siblings_running(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-cancel-one.db"))
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, seed["id"])

    first = await _start_background(runtime, session["id"], "visualize", "draw one")
    second = await _start_background(runtime, session["id"], "deep_question", "quiz two")

    from deeptutor.services.session.background_tasks import cancel_background_child

    await cancel_background_child(runtime, session["id"], first)
    cancelled = await runtime.store.get_session(first)
    sibling = await runtime.store.get_session(second)
    assert cancelled["preferences"]["status"] == "cancelled"
    assert sibling["preferences"]["status"] in {"queued", "running", "waiting_input"}
    parent_session, parent_turn = await runtime.start_turn(
        _chat_payload("keep chatting after cancel", session["id"])
    )
    await _drain(runtime, parent_turn["id"])
    assert parent_session["id"] == session["id"]
    captured["hold"].set()


@pytest.mark.asyncio
async def test_failed_child_can_retry_until_the_cap(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {
        "global_enabled": True,
        "hold": asyncio.Event(),
        "parent_ids": set(),
        "fail_next": True,
    }
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-retry.db"))
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, seed["id"])

    child_id = await _start_background(runtime, session["id"], "visualize", "draw retry")
    child_turns = await runtime.store.list_active_turns(child_id)
    if child_turns:
        await _drain(runtime, child_turns[0]["id"])
    child = await runtime.store.get_session(child_id)
    assert child["preferences"]["status"] == "failed"
    assert child["preferences"].get("error")

    from deeptutor.services.session.background_tasks import (
        BackgroundTaskLimitError,
        retry_background_child,
    )

    captured["fail_next"] = False
    await _start_background(runtime, session["id"], "deep_question", "quiz a")
    await _start_background(runtime, session["id"], "deep_research", "research b")
    await _start_background(runtime, session["id"], "visualize", "draw c")
    with pytest.raises(BackgroundTaskLimitError):
        await retry_background_child(runtime, session["id"], child_id)
    captured["hold"].set()
    retried_after_release = None
    # After the hold releases, retry is allowed again once a slot frees.
    for _ in range(50):
        from deeptutor.services.session.background_tasks import running_child_count

        if await running_child_count(runtime.store, session["id"]) < 3:
            retried_after_release = await retry_background_child(runtime, session["id"], child_id)
            break
        await asyncio.sleep(0.02)
    assert retried_after_release is not None
    assert retried_after_release["session_id"] == child_id


@pytest.mark.asyncio
async def test_background_task_http_overview_cancel_and_ownership(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    store = SQLiteSessionStore(tmp_path / "bg-http.db")
    runtime = TurnRuntimeManager(store)
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, seed["id"])
    child_id = await _start_background(runtime, session["id"], "visualize", "draw http")

    from fastapi import HTTPException

    from deeptutor.api.routers import sessions as sessions_router

    monkeypatch.setattr(sessions_router, "get_session_store", lambda: store)
    monkeypatch.setattr(sessions_router, "_turn_application_service", lambda: runtime)
    body = await sessions_router.list_background_tasks(session["id"])
    assert body["active_count"] == 1
    assert body["tasks"][0]["session_id"] == child_id
    with pytest.raises(HTTPException) as mismatch:
        await sessions_router.cancel_background_task(session["id"], "not-a-child")
    assert mismatch.value.status_code == 404
    cancelled = await sessions_router.cancel_background_task(session["id"], child_id)
    assert cancelled["status"] == "cancelled"
    captured["hold"].set()


@pytest.mark.asyncio
async def test_result_card_is_a_system_event(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {"global_enabled": False}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-system.db"))
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    await _drain(runtime, seed["id"])
    child_id = await _start_background(runtime, session["id"], "visualize", "draw done")
    turns = await runtime.store.list_active_turns(child_id)
    if turns:
        await _drain(runtime, turns[0]["id"])
    messages = await runtime.store.get_messages(session["id"])
    card = next(
        message
        for message in messages
        if (message.get("metadata") or {}).get("background_task_result")
    )
    result = card["metadata"]["background_task_result"]
    assert result["system_event"] is True
    assert result["session_id"] == child_id
    assert result.get("artifact_ref")


@pytest.mark.asyncio
async def test_retry_reuses_inherited_language_and_tools(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {
        "global_enabled": True,
        "parent_ids": set(),
        "fail_next": True,
    }
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-retry-inherit.db"))
    session, seed = await runtime.start_turn(_chat_payload("seed"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, seed["id"])

    _session, turn = await runtime.start_turn(
        {
            **_chat_payload("draw retry inherit", session["id"]),
            "capability": "visualize",
            "background_task": True,
            "language": "zh",
            "tools": ["web_search"],
        }
    )
    events = await _drain(runtime, turn["id"])
    child_id = next(event for event in events if event["type"] == "done")["metadata"][
        "background_task"
    ]["session_id"]
    child_turns = await runtime.store.list_active_turns(child_id)
    if child_turns:
        await _drain(runtime, child_turns[0]["id"])
    child = await runtime.store.get_session(child_id)
    snapshot = child["preferences"]["inherited_snapshot"]
    assert snapshot["language"] == "zh"
    assert snapshot["tools"] == ["web_search"]

    from deeptutor.services.session.background_tasks import retry_background_child

    captured["fail_next"] = False
    await retry_background_child(runtime, session["id"], child_id)
    retry_turns = await runtime.store.list_active_turns(child_id)
    if retry_turns:
        await _drain(runtime, retry_turns[0]["id"])
    assert captured["language"] == "zh"
    assert "web_search" in captured["tools"]


@pytest.mark.asyncio
async def test_research_background_choice_at_cap_keeps_parent_usable(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-confirm-cap.db"))

    session, seed = await runtime.start_turn(_chat_payload("seed parent"))
    captured["parent_ids"].add(session["id"])
    await _drain(runtime, seed["id"])

    for index in range(3):
        await _start_background(runtime, session["id"], "visualize", f"draw cap {index}")

    from deeptutor.services.session.background_tasks import (
        list_child_sessions,
        running_child_count,
    )

    assert await running_child_count(runtime.store, session["id"]) == 3
    parent_after_launch = await runtime.store.get_session(session["id"])
    assert (parent_after_launch.get("preferences") or {}).get("auto_route") is not False
    _session, turn = await _park_research(runtime, session["id"])
    assert await runtime.submit_user_reply(turn["id"], text="background") is True
    events = await _drain(runtime, turn["id"])
    assert not any(event.get("type") == "error" for event in events)
    done = next(event for event in events if event.get("type") == "done")
    assert done.get("metadata", {}).get("status") != "failed"
    contents = " ".join(
        str(event.get("content") or "") for event in events if event.get("type") == "content"
    )
    assert "3 background tasks" in contents
    assert captured["active_capability"] == "chat"
    assert await running_child_count(runtime.store, session["id"]) == 3
    assert len(await list_child_sessions(runtime.store, session["id"])) == 3

    parent_session, follow = await runtime.start_turn(
        _chat_payload("keep chatting after the refused background start", session["id"])
    )
    follow_events = await _drain(runtime, follow["id"])
    assert parent_session["id"] == session["id"]
    assert any(event.get("type") == "done" for event in follow_events)
    captured["hold"].set()


@pytest.mark.asyncio
async def test_auto_route_with_background_task_still_parks_for_confirmation(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {"global_enabled": True}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-auto-bypass.db"))
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "write a deep research report",
            "session_id": None,
            "capability": "deep_research",
            "auto_route": True,
            "background_task": True,
            "tools": [],
            "knowledge_bases": ["kb-demo"],
            "attachments": [],
            "language": "en",
            "config": {"mode": "report", "depth": "standard"},
        }
    )
    events = await _drain(runtime, turn["id"])
    assert not any(
        (event.get("metadata") or {}).get("background_task")
        for event in events
        if event.get("type") == "done"
    )
    assert await runtime.store.list_sessions()


@pytest.mark.asyncio
async def test_concurrent_background_launches_respect_limit_and_retry_refreshes_snapshot(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.session.background_tasks import (
        BackgroundTaskLimitError,
        retry_background_child,
        running_child_count,
        start_background_child_turn,
    )

    captured: dict = {"global_enabled": True, "hold": asyncio.Event(), "parent_ids": set()}
    _configure_runtime(monkeypatch, captured, tmp_path)
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "bg-race.db"))
    parent = await runtime.store.create_session(title="Race parent")
    captured["parent_ids"].add(parent["id"])

    results = await asyncio.gather(
        *[
            start_background_child_turn(
                runtime,
                parent=parent,
                capability="visualize",
                payload={"content": f"task {i}", "knowledge_bases": ["kb-old"]},
            )
            for i in range(5)
        ],
        return_exceptions=True,
    )
    successes = [r for r in results if isinstance(r, dict)]
    limit_errors = [r for r in results if isinstance(r, BackgroundTaskLimitError)]
    assert len(successes) == 3
    assert len(limit_errors) == 2
    assert await running_child_count(runtime.store, parent["id"]) == 3

    child_id = successes[0]["session_id"]
    from deeptutor.services.session.background_tasks import cancel_background_child

    await cancel_background_child(runtime, parent["id"], child_id)
    await runtime.store.add_message(parent["id"], "user", "new parent context turn")
    await retry_background_child(runtime, parent["id"], child_id)
    refreshed_child = await runtime.store.get_session(child_id)
    recent = ((refreshed_child.get("preferences") or {}).get("inherited_snapshot") or {}).get(
        "recent_turns"
    ) or []
    assert any("new parent context turn" in str(item.get("content") or "") for item in recent)
    captured["hold"].set()


def test_extract_requested_question_count_supports_spanish() -> None:
    from deeptutor.services.session.background_tasks import extract_requested_question_count

    assert extract_requested_question_count("Genera 3 preguntas sobre fotosíntesis") == 3

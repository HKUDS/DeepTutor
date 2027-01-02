from __future__ import annotations

import asyncio
from threading import Event
from types import SimpleNamespace

import pytest

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import TurnRuntimeManager


async def _noop_async(*_args, **_kwargs):
    return None


def _fake_skill_service() -> SimpleNamespace:
    return SimpleNamespace(
        summary_entries=lambda: [],
        load_always_for_context=lambda: "",
        load_for_context=lambda _skills: "",
        list_skills=lambda: [],
    )


@pytest.fixture(autouse=True)
def _isolate_runtime_services(monkeypatch, tmp_path):
    from deeptutor.services.path_service import PathService
    from deeptutor.services.task_board import TaskBoardStore

    paths = PathService(workspace_root=tmp_path / "data")
    monkeypatch.setattr("deeptutor.services.workspace.service.get_path_service", lambda: paths)

    board = TaskBoardStore(tmp_path / "tasks.sqlite")
    monkeypatch.setattr(
        "deeptutor.services.task_board.get_task_board_store", lambda **_kwargs: board
    )
    # Runtime now resolves multiple skill libraries; these turn tests use an
    # empty catalog and must not inspect the developer's real skill folders.
    monkeypatch.setattr(
        "deeptutor.services.skill.runtime.skill_sources",
        lambda **kwargs: [(_fake_skill_service(), None, "account")],
    )
    # Title generation has its own tests. Fake turn providers must not start
    # an unrelated online LLM call after emitting their final stream event.
    monkeypatch.setattr(TurnRuntimeManager, "_maybe_generate_session_title", _noop_async)


def _fake_persona_service() -> SimpleNamespace:
    # Non-empty render so the resolved persona is recorded in the snapshot.
    from deeptutor.services.persona import PersonaNotFoundError

    def get_detail(name: str) -> SimpleNamespace:
        if name != "socratic":
            raise PersonaNotFoundError(name)
        return SimpleNamespace(name=name, description="", content="body")

    return SimpleNamespace(
        load_for_context=lambda name: (
            f"## Active Persona\n### Persona: {name}\n\nbody" if name else ""
        ),
        get_detail=get_detail,
    )


def _model_catalog() -> dict:
    return {
        "version": 1,
        "services": {
            "llm": {
                "active_profile_id": "p-default",
                "active_model_id": "m-default",
                "profiles": [
                    {
                        "id": "p-default",
                        "name": "Default",
                        "binding": "openai",
                        "base_url": "https://api.openai.com/v1",
                        "api_key": "sk-test",
                        "models": [
                            {
                                "id": "m-default",
                                "name": "Default",
                                "model": "gpt-4o-mini",
                            }
                        ],
                    },
                    {
                        "id": "p-alt",
                        "name": "Alt",
                        "binding": "openrouter",
                        "base_url": "https://openrouter.ai/api/v1",
                        "api_key": "sk-alt",
                        "models": [
                            {
                                "id": "m-alt",
                                "name": "Alt Model",
                                "model": "anthropic/claude-sonnet-4",
                            }
                        ],
                    },
                ],
            }
        },
    }


@pytest.mark.parametrize(
    "consultation",
    [
        {},
        {"config": {"consult_partner_id": None, "partner_discussion_group_id": None}},
        {"consult_partner_id": "partner-1"},
        {"partner_discussion_group_id": "group-1"},
        {"config": {"consult_partner_id": "partner-1", "partner_discussion_group_id": None}},
        {"config": {"consult_partner_id": None, "partner_discussion_group_id": "group-1"}},
    ],
)
@pytest.mark.asyncio
async def test_turn_runtime_replays_events_and_materializes_messages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    consultation,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    from deeptutor.services.task_board import CreateCard, UpdateCard, get_task_board_store

    board = get_task_board_store()
    assigned = board.create(CreateCard(title="Shared workspace task")).cards[-1]
    board.update(assigned.id, UpdateCard(workspace_id=""))
    linked = board.create(CreateCard(title="Conversation task")).cards[-1]
    requested = consultation.get("config", consultation)
    consultation = {
        **consultation,
        "config": {**consultation.get("config", {}), "linked_task_ids": [linked.id]},
    }
    captured: dict[str, object] = {}
    publish_order: list[str] = []
    original_publish = runtime._publish_live_event

    async def publish_with_status_capture(execution, event):
        publish_order.append(event.type.value)
        if event.type == StreamEventType.DONE:
            persisted_turn = await store.get_turn(execution.turn_id)
            captured["turn_status_when_done_published"] = (persisted_turn or {}).get("status")
        return await original_publish(execution, event)

    monkeypatch.setattr(runtime, "_publish_live_event", publish_with_status_capture)

    async def title_after_done(*_args, **_kwargs):
        captured["title_started_after_done"] = "done" in publish_order

    monkeypatch.setattr(runtime, "_maybe_generate_session_title", title_after_done)

    class FakeContextBuilder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def build(self, **kwargs):
            on_event = kwargs.get("on_event")
            if on_event is not None:
                await on_event(
                    StreamEvent(
                        type=StreamEventType.PROGRESS,
                        source="context",
                        stage="summarizing",
                        content="summarize context",
                    )
                )
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class FakeOrchestrator:
        async def handle(self, context):
            captured["consult_partner_id"] = context.runtime.consult_partner_id
            captured["partner_discussion_group_id"] = context.runtime.partner_discussion_group_id
            assert "consult_partner_id" not in context.config_overrides
            assert "partner_discussion_group_id" not in context.config_overrides
            assert "linked_task_ids" not in context.config_overrides
            captured["user_message"] = context.user_message
            captured["metadata"] = context.metadata
            captured["source_manifest"] = context.source_manifest
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="Hello Frank",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    from deeptutor.book.models import Block, BlockStatus, BlockType, Book, Page
    from deeptutor.book.storage import BookStorage
    from deeptutor.services.path_service import PathService

    books = BookStorage(path_service=PathService(workspace_root=tmp_path / "books"))
    books.save_book(Book(id="book-1", title="Signals"))
    content = "A selected page.\n\n---\n\nAfter the rule."
    books.save_page(
        Page(
            id="page-1",
            book_id="book-1",
            title="Signal Basics",
            blocks=[
                Block(type=BlockType.TEXT, status=BlockStatus.READY, payload={"body": content})
            ],
        )
    )
    monkeypatch.setattr("deeptutor.book.context.get_book_storage", lambda: books)
    references = [
        {"book_id": "missing", "page_ids": ["old"]},
        {"book_id": "book-1", "page_ids": ["page-1"]},
    ]
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(
            read_l3_concat=lambda: "",
            emit=_noop_async,
        ),
    )
    monkeypatch.setattr(
        "deeptutor.services.skill.get_skill_service",
        _fake_skill_service,
    )
    monkeypatch.setattr(
        "deeptutor.services.persona.get_persona_service",
        _fake_persona_service,
    )

    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "hello, i'm frank",
            "client_submission_id": "browser-submission-123",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "persona": "socratic",
            "memory_references": ["summary"],
            "book_references": references,
            "mastery_path_id": "path-1",
            "mastery_answer": {"question_id": "question-1", "text": "B"},
            "config": {},
            **consultation,
        }
    )

    events = []
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(event)

    # session_meta may arrive after `done` from the title generator —
    # filter it out so the timing race doesn't flake the assertion.
    assert [e["type"] for e in events if e["type"] != "session_meta"] == [
        "session",
        "content",
        "done",
    ]
    done_event = next(e for e in events if e["type"] == "done")
    assert done_event["metadata"]["status"] == "completed"
    assert captured["consult_partner_id"] == requested.get("consult_partner_id")
    assert captured["partner_discussion_group_id"] == requested.get("partner_discussion_group_id")

    assert captured["turn_status_when_done_published"] == "completed"
    assert captured["title_started_after_done"] is True

    detail = await store.get_session_with_messages(session["id"])
    assert detail is not None
    assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]
    # DONE carries the persisted row ids so the frontend can reconcile its
    # optimistic negative ids in place instead of refetching the session.
    user_row, assistant_row = detail["messages"]
    assert done_event["metadata"]["user_message_id"] == user_row["id"]
    assert done_event["metadata"]["assistant_message_id"] == assistant_row["id"]
    assert user_row["metadata"]["client_submission_id"] == "browser-submission-123"
    assert user_row["metadata"]["turn_id"] == turn["id"]
    assert detail["messages"][0]["metadata"]["request_snapshot"]["persona"] == "socratic"
    assert detail["messages"][0]["metadata"]["request_snapshot"]["memoryReferences"] == ["summary"]
    assert detail["messages"][0]["metadata"]["request_snapshot"]["bookReferences"] == references
    assert detail["messages"][0]["metadata"]["request_snapshot"]["masteryPathId"] == "path-1"
    assert detail["messages"][0]["metadata"]["request_snapshot"]["masteryAnswer"] == {
        "question_id": "question-1",
        "text": "B",
    }
    snapshot = detail["messages"][0]["metadata"]["request_snapshot"]
    assert snapshot.get("consultPartnerId") == requested.get("consult_partner_id")
    assert snapshot.get("partnerDiscussionGroupId") == requested.get("partner_discussion_group_id")

    # Chat capability now routes attached sources through the manifest +
    # ``read_source`` tool instead of inlining ``[Book Context]`` into the
    # user message. The raw user message stays raw; the book payload
    # surfaces in ``context.source_manifest`` and ``metadata.source_index``.
    assert str(captured["user_message"]) == "hello, i'm frank"
    manifest = str(captured.get("source_manifest") or "")
    assert "Shared workspace task" in manifest
    assert "Conversation task" in manifest
    assert board.read().session_links[0].task_ids == [linked.id]
    assert "[Attached Sources]" in manifest
    # A missing selection must not take another book's text, and a Markdown
    # rule inside the page must not split it into two sources.
    assert "bk-book-1" in manifest
    assert "bk-missing" not in manifest
    source_index = (captured.get("metadata") or {}).get("source_index") or {}
    assert "bk-missing" not in source_index
    assert content in source_index["bk-book-1"]
    assert captured["metadata"] and captured["metadata"]["book_references"] == references
    assert captured["metadata"]["book_context_warnings"] == ["book_not_found:missing"]
    assert captured["metadata"]["mastery_path_id"] == "path-1"
    assert detail["messages"][1]["content"] == "Hello Frank"
    assert detail["preferences"] == {
        "capability": "chat",
        "answer_by": "",
        "tools": [],
        "knowledge_bases": [],
        "language": "en",
        # Explicit persona in the payload is persisted as a session-level
        # preference (survives reloads; later turns fall back to it).
        "persona": "socratic",
        "mastery_path_id": "path-1",
        "workspace_id": None,
        # No mode is persisted here: this turn never recorded one, and an
        # unrecorded mode has to stay unrecorded — the tools read its absence
        # as "enforce nothing", which is what keeps every conversation that
        # predates modes working exactly as it did.
    }

    persisted_turn = await store.get_turn(turn["id"])
    assert persisted_turn is not None
    assert persisted_turn["status"] == "completed"
    persisted_events = await store.get_turn_events(turn["id"])
    persisted_done = next(event for event in persisted_events if event["type"] == "done")
    assert persisted_done["seq"] > 0
    assert persisted_done["metadata"]["assistant_message_id"] == assistant_row["id"]

    if requested.get("consult_partner_id") or requested.get("partner_discussion_group_id"):
        captured.pop("consult_partner_id", None)
        captured.pop("partner_discussion_group_id", None)
        _, retried = await runtime.regenerate_last_turn(session["id"])
        retry_events = [event async for event in runtime.subscribe_turn(retried["id"], after_seq=0)]
        assert not [event for event in retry_events if event["type"] == "error"]
        assert captured["consult_partner_id"] == requested.get("consult_partner_id")
        assert captured["partner_discussion_group_id"] == requested.get(
            "partner_discussion_group_id"
        )

    # A fresh runtime (the reconnect/restart shape) replays the committed DONE
    # instead of synthesizing a metadata-poor terminal event.
    replay_runtime = TurnRuntimeManager(store)
    replayed = [event async for event in replay_runtime.subscribe_turn(turn["id"])]
    replayed_done = next(event for event in replayed if event["type"] == "done")
    assert replayed_done["seq"] == persisted_done["seq"]
    assert replayed_done["metadata"]["assistant_message_id"] == assistant_row["id"]


@pytest.mark.asyncio
async def test_turn_runtime_persists_private_provider_response_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}
    state = {"reasoning_content": "private reasoning"}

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
            captured["metadata"] = context.metadata
            context.runtime.provider_response_state = state
            context.runtime.model_turn = {
                "version": 1,
                "messages": [
                    {"role": "user", "content": "prepared input"},
                    {"role": "assistant", "content": "raw model answer"},
                ],
            }
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="A direct answer",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    async def title_after_done(*_args, **_kwargs):
        return None

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(runtime, "_maybe_generate_session_title", title_after_done)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr(
        "deeptutor.services.skill.get_skill_service",
        _fake_skill_service,
    )
    monkeypatch.setattr(
        "deeptutor.services.persona.get_persona_service",
        _fake_persona_service,
    )

    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "hello",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    context_messages = await store.get_messages_for_context(session["id"])
    assistant = context_messages[-1]
    assert assistant["metadata"]["provider_response_state"] == state
    assert assistant["metadata"]["model_turn"]["messages"][0]["content"] == "prepared input"
    detail = await store.get_session_with_messages(session["id"])
    assert detail is not None
    assert "provider_response_state" not in detail["messages"][-1]["metadata"]
    assert "model_turn" not in detail["messages"][-1]["metadata"]
    metadata = captured["metadata"]
    assert isinstance(metadata, dict)
    assert "_provider_response_state" not in metadata


@pytest.mark.asyncio
@pytest.mark.parametrize("locked_read", ["admission", "execution"])
async def test_turn_runtime_persists_llm_selection_in_turn_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    locked_read,
) -> None:
    from deeptutor.services.config.model_catalog import ModelCatalogService
    from deeptutor.services.llm.config import get_llm_config

    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}

    class FakeContextBuilder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def build(self, **kwargs):
            captured["builder_llm_config"] = kwargs["llm_config"]
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class FakeOrchestrator:
        async def handle(self, context):
            captured["metadata"] = context.metadata
            captured["scoped_config"] = get_llm_config()
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="Alt reply",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    path = tmp_path / "model_catalog.json"
    catalog = ModelCatalogService(path)
    catalog.save(_model_catalog())
    reader = ModelCatalogService(path)
    read = reader.load
    loop = asyncio.get_running_loop()
    locked = asyncio.Event()
    reading = asyncio.Event()
    release = Event()
    read_finished = Event()

    def hold_catalog() -> None:
        with catalog._interprocess_lock():
            loop.call_soon_threadsafe(locked.set)
            assert release.wait(timeout=3), "The catalog read blocked the event loop"

    def read_catalog() -> dict:
        loop.call_soon_threadsafe(reading.set)
        result = read()
        read_finished.set()
        return result

    monkeypatch.setattr(reader, "load", read_catalog)
    admission_catalog = (
        reader if locked_read == "admission" else SimpleNamespace(load=_model_catalog)
    )
    execution_catalog = reader if locked_read == "execution" else catalog
    monkeypatch.setattr(
        "deeptutor.services.config.get_model_catalog_service", lambda: admission_catalog
    )
    monkeypatch.setattr(
        "deeptutor.services.config.provider_runtime.get_model_catalog_service",
        lambda: execution_catalog,
    )
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(
            read_l3_concat=lambda: "",
            emit=_noop_async,
        ),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    selection = {"profile_id": "p-alt", "model_id": "m-alt"}
    session = await store.create_session()

    async def run_turn() -> None:
        _, turn = await runtime.start_turn(
            {
                "content": "use the alt model",
                "session_id": session["id"],
                "tools": [],
                "knowledge_bases": [],
                "language": "en",
                "llm_selection": selection,
            }
        )
        execution = runtime._executions[turn["id"]]
        assert execution.task is not None
        await asyncio.wait_for(execution.task, timeout=10)

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(asyncio.to_thread(hold_catalog))
        try:
            await asyncio.wait_for(locked.wait(), timeout=5)
            tasks.create_task(run_turn())
            await asyncio.wait_for(reading.wait(), timeout=5)
            assert not read_finished.is_set()
        finally:
            release.set()

    detail = await store.get_session_with_messages(session["id"])
    assert detail is not None
    assert detail["preferences"]["llm_selection"] == selection
    assert detail["messages"][0]["metadata"]["request_snapshot"]["llmSelection"] == selection
    assert captured["builder_llm_config"].model == "anthropic/claude-sonnet-4"
    assert captured["scoped_config"] is captured["builder_llm_config"]
    assert captured["metadata"]["llm_selection"] == selection
    assert captured["metadata"]["llm_model"] == "anthropic/claude-sonnet-4"
    assert captured["metadata"]["llm_provider"] == "openrouter"


@pytest.mark.asyncio
async def test_turn_runtime_persists_reasoning_effort_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """A per-conversation reasoning-effort override (#641) survives the turn.

    The wire contract accepts the override inside ``llm_selection``, keeps it
    through the normalized execution payload, and persists it as part of the
    conversation's stored selection so later turns reuse it.
    """
    from pydantic import ValidationError

    from deeptutor.api.contracts.turn_protocol import StartTurnCommand

    selection = {
        "profile_id": "p-alt",
        "model_id": "m-alt",
        "reasoning_effort": "high",
    }
    command = {
        "type": "start_turn",
        "protocol_version": "2.0",
        "content": "think harder",
        "llm_selection": selection,
    }
    # The WS gate validates through StartTurnCommand; the override must pass
    # it (and the old two-ID shape must keep passing alongside).
    assert StartTurnCommand.model_validate(command).llm_selection is not None
    StartTurnCommand.model_validate(
        {
            "type": "start_turn",
            "protocol_version": "2.0",
            "content": "think harder",
            "llm_selection": {"profile_id": "p-alt", "model_id": "m-alt"},
        }
    )
    with pytest.raises(ValidationError):
        StartTurnCommand.model_validate(
            {
                "type": "start_turn",
                "protocol_version": "2.0",
                "content": "think harder",
                "llm_selection": {
                    "profile_id": "p-alt",
                    "model_id": "m-alt",
                    "reasoning_effort": "warp-9",
                },
            }
        )

    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}

    class FakeContextBuilder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def build(self, **kwargs):
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class FakeOrchestrator:
        async def handle(self, context):
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="Alt reply",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    def fake_resolve(sel):
        captured["activated_selection"] = sel
        return SimpleNamespace(model="anthropic/claude-sonnet-4", provider_name="openrouter")

    from deeptutor.services.model_selection.runtime import reset_llm_selection

    def capture_reset(token):
        reset_llm_selection(token)
        captured["reset_called"] = True

    monkeypatch.setattr(
        "deeptutor.services.config.get_model_catalog_service",
        lambda: SimpleNamespace(load=_model_catalog),
    )
    monkeypatch.setattr(
        "deeptutor.services.model_selection.runtime.resolve_llm_config_for_selection",
        fake_resolve,
    )
    monkeypatch.setattr(
        "deeptutor.services.model_selection.runtime.reset_llm_selection",
        capture_reset,
    )
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(
            read_l3_concat=lambda: "",
            emit=_noop_async,
        ),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    session, turn = await runtime.start_turn(
        {
            "content": "think harder",
            "llm_selection": selection,
        }
    )

    execution = runtime._executions[turn["id"]]
    assert execution.task is not None
    await asyncio.wait_for(execution.task, timeout=5)

    detail = await store.get_session_with_messages(session["id"])
    assert detail is not None
    assert detail["preferences"]["llm_selection"] == selection
    assert detail["messages"][0]["metadata"]["request_snapshot"]["llmSelection"] == selection
    assert captured["activated_selection"] == selection
    assert captured["reset_called"] is True


@pytest.mark.asyncio
async def test_turn_runtime_session_persona_persists_falls_back_and_clears(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Persona is a session preference: explicit key persists (incl. ""),
    absent key falls back to the stored preference."""
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)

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
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="ok",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    async def run_turn(session_id, extra):
        session, turn = await runtime.start_turn(
            {
                "type": "start_turn",
                "content": "hi",
                "session_id": session_id,
                "capability": None,
                "tools": [],
                "knowledge_bases": [],
                "attachments": [],
                "language": "en",
                "config": {},
                **extra,
            }
        )
        async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
            pass
        return session

    # Turn 1 — explicit persona: applied to the turn AND persisted.
    session = await run_turn(None, {"persona": "socratic"})
    detail = await store.get_session_with_messages(session["id"])
    assert detail["preferences"]["persona"] == "socratic"
    assert detail["messages"][0]["metadata"]["request_snapshot"]["persona"] == "socratic"

    # Turn 2 — persona key ABSENT: falls back to the stored preference, so
    # the persona keeps applying to follow-up questions in the session.
    await run_turn(session["id"], {})
    detail = await store.get_session_with_messages(session["id"])
    assert detail["preferences"]["persona"] == "socratic"
    assert detail["messages"][2]["metadata"]["request_snapshot"]["persona"] == "socratic"

    # Turn 3 — explicit "" (Default): clears the stored preference and the
    # turn runs without a persona.
    await run_turn(session["id"], {"persona": ""})
    detail = await store.get_session_with_messages(session["id"])
    assert detail["preferences"]["persona"] == ""
    cleared_snapshot = detail["messages"][4]["metadata"]["request_snapshot"]
    assert cleared_snapshot["persona"] == ""
    assert cleared_snapshot["config"] == {}
    assert cleared_snapshot["enabledTools"] == []
    assert cleared_snapshot["knowledgeBases"] == []
    assert cleared_snapshot["memoryReferences"] == []


@pytest.mark.asyncio
async def test_turn_runtime_applies_account_default_persona_to_new_chats(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """#3623: a chat with no persona choice of its own starts with the
    account default persona; an explicit choice (including "") and a stored
    preference always win, and a deleted default falls back to Default."""
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)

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
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="ok",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)
    monkeypatch.setattr(
        "deeptutor.services.persona.service.get_persona_service", _fake_persona_service
    )
    monkeypatch.setattr(
        "deeptutor.multi_user.paths.get_admin_path_service",
        lambda: SimpleNamespace(get_workspace_dir=lambda: tmp_path),
    )

    default_persona = {"name": "socratic"}
    monkeypatch.setattr(
        "deeptutor.services.settings.interface_settings.get_default_persona",
        lambda: default_persona["name"],
    )

    async def run_turn(session_id, extra):
        session, turn = await runtime.start_turn(
            {
                "type": "start_turn",
                "content": "hi",
                "session_id": session_id,
                "capability": None,
                "tools": [],
                "knowledge_bases": [],
                "attachments": [],
                "language": "en",
                "config": {},
                **extra,
            }
        )
        async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
            pass
        return session

    def snapshot_persona(detail, index):
        return detail["messages"][index]["metadata"]["request_snapshot"]["persona"]

    # New chat, persona key absent: the account default applies and is
    # persisted as the session preference, so later default changes (or a
    # reload) cannot flip this conversation's voice mid-way.
    session = await run_turn(None, {})
    detail = await store.get_session_with_messages(session["id"])
    assert detail["preferences"]["persona"] == "socratic"
    assert snapshot_persona(detail, 0) == "socratic"

    # Changing the account default afterwards does not move this chat.
    default_persona["name"] = ""
    await run_turn(session["id"], {})
    detail = await store.get_session_with_messages(session["id"])
    assert snapshot_persona(detail, 2) == "socratic"

    # Explicit "" on a new chat is a choice of Default: no default applied.
    default_persona["name"] = "socratic"
    explicit = await run_turn(None, {"persona": ""})
    detail = await store.get_session_with_messages(explicit["id"])
    assert detail["preferences"]["persona"] == ""
    assert snapshot_persona(detail, 0) == ""

    # A stored "" preference likewise keeps later absent-key turns Default.
    await run_turn(explicit["id"], {})
    detail = await store.get_session_with_messages(explicit["id"])
    assert snapshot_persona(detail, 2) == ""

    # Default persona deleted since it was saved: fall back to Default
    # instead of persisting a dangling name.
    default_persona["name"] = "ghost"
    orphaned = await run_turn(None, {})
    detail = await store.get_session_with_messages(orphaned["id"])
    assert detail["preferences"]["persona"] == ""
    assert snapshot_persona(detail, 0) == ""

    # Authoring a persona is not a chat with one: create mode gets no default.
    default_persona["name"] = "socratic"
    creating = await run_turn(None, {"create_target": "persona"})
    detail = await store.get_session_with_messages(creating["id"])
    assert snapshot_persona(detail, 0) == ""


@pytest.mark.asyncio
async def test_turn_runtime_keeps_who_answers_on_the_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """The answerer is restated every turn and the latest is stored, so a
    reloaded conversation stays with whoever it was handed to."""
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    seen: list[str | None] = []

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
            seen.append(context.runtime.answer_by)
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="ok",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    async def run_turn(session_id, extra):
        session, turn = await runtime.start_turn(
            {
                "type": "start_turn",
                "content": "hi",
                "session_id": session_id,
                "capability": None,
                "tools": [],
                "knowledge_bases": [],
                "attachments": [],
                "language": "en",
                "config": {},
                **extra,
            }
        )
        async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
            pass
        return session

    session = await run_turn(None, {"answer_by": "partner:paul"})
    detail = await store.get_session_with_messages(session["id"])
    assert detail["preferences"]["answer_by"] == "partner:paul"
    assert detail["messages"][0]["metadata"]["request_snapshot"]["answerBy"] == "partner:paul"

    # Handed back: a turn without an answerer is DeepTutor's, and says so.
    await run_turn(session["id"], {})
    detail = await store.get_session_with_messages(session["id"])
    assert detail["preferences"]["answer_by"] == ""
    assert seen == ["partner:paul", None]


@pytest.mark.asyncio
async def test_turn_runtime_rejects_invalid_llm_selection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    monkeypatch.setattr(
        "deeptutor.services.config.get_model_catalog_service",
        lambda: SimpleNamespace(load=_model_catalog),
    )

    with pytest.raises(RuntimeError, match="Invalid LLM selection"):
        await runtime.start_turn(
            {
                "type": "start_turn",
                "content": "bad model",
                "session_id": None,
                "capability": None,
                "tools": [],
                "knowledge_bases": [],
                "attachments": [],
                "language": "en",
                "config": {},
                "llm_selection": {"profile_id": "p-alt", "model_id": "m-default"},
            }
        )


@pytest.mark.asyncio
async def test_turn_runtime_allows_model_switching_within_same_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    activated: list[dict] = []
    metadata_seen: list[dict] = []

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
            metadata_seen.append(context.metadata)
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content=f"Reply from {context.metadata['llm_model']}",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    def fake_resolve(selection):
        activated.append(dict(selection or {}))
        is_alt = (selection or {}).get("profile_id") == "p-alt"
        return SimpleNamespace(
            model="anthropic/claude-sonnet-4" if is_alt else "gpt-4o-mini",
            provider_name="openrouter" if is_alt else "openai",
        )

    monkeypatch.setattr(
        "deeptutor.services.config.get_model_catalog_service",
        lambda: SimpleNamespace(load=_model_catalog),
    )
    monkeypatch.setattr(
        "deeptutor.services.model_selection.runtime.resolve_llm_config_for_selection",
        fake_resolve,
    )
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(
            read_l3_concat=lambda: "",
            emit=_noop_async,
        ),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    first_selection = {"profile_id": "p-default", "model_id": "m-default"}
    second_selection = {"profile_id": "p-alt", "model_id": "m-alt"}

    session, first_turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "first model",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
            "llm_selection": first_selection,
        }
    )
    async for _event in runtime.subscribe_turn(first_turn["id"], after_seq=0):
        pass

    same_session, second_turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "second model",
            "session_id": session["id"],
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
            "llm_selection": second_selection,
        }
    )
    async for _event in runtime.subscribe_turn(second_turn["id"], after_seq=0):
        pass

    detail = await store.get_session_with_messages(session["id"])
    assert same_session["id"] == session["id"]
    assert detail is not None
    assert detail["preferences"]["llm_selection"] == second_selection
    assert activated == [first_selection, second_selection]
    assert metadata_seen[0]["llm_model"] == "gpt-4o-mini"
    assert metadata_seen[1]["llm_model"] == "anthropic/claude-sonnet-4"
    user_messages = [message for message in detail["messages"] if message["role"] == "user"]
    assert user_messages[0]["metadata"]["request_snapshot"]["llmSelection"] == first_selection
    assert user_messages[1]["metadata"]["request_snapshot"]["llmSelection"] == second_selection


@pytest.mark.asyncio
async def test_regenerate_reuses_snapshot_or_override_llm_selection(tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    captured_payloads: list[dict] = []

    class CapturingRuntime(TurnRuntimeManager):
        async def start_turn(
            self,
            payload: dict,
            *,
            replace_assistant_message_id: int | str | None = None,
            persist_llm_selection_only: bool = False,
        ):
            captured_payloads.append(payload)
            return {"id": payload["session_id"]}, {"id": "turn-test"}

    runtime = CapturingRuntime(store)
    session = await store.create_session(session_id="session-with-snapshot")
    await store.update_session_preferences(
        session["id"],
        {"llm_selection": {"profile_id": "p-default", "model_id": "m-default"}},
    )
    await store.add_message(
        session_id=session["id"],
        role="user",
        content="again",
        capability="chat",
        metadata={
            "request_snapshot": {
                "content": "again",
                "llmSelection": {"profile_id": "p-alt", "model_id": "m-alt"},
                "masteryAnswer": {"question_id": "question-1", "text": "B"},
            }
        },
    )

    await runtime.regenerate_last_turn(session["id"])
    assert captured_payloads[-1]["llm_selection"] == {
        "profile_id": "p-alt",
        "model_id": "m-alt",
    }

    await runtime.regenerate_last_turn(session["id"], overrides={"replay_snapshot": True})
    assert captured_payloads[-1]["mastery_answer"] == {"question_id": "question-1", "text": "B"}

    await runtime.regenerate_last_turn(
        session["id"],
        overrides={"llm_selection": {"profile_id": "p-default", "model_id": "m-default"}},
    )
    assert captured_payloads[-1]["llm_selection"] == {
        "profile_id": "p-default",
        "model_id": "m-default",
    }


def _pictured_document(kind, body):
    from io import BytesIO

    from PIL import Image

    picture = BytesIO()
    Image.new("RGB", (512, 512), "red").save(picture, format="PNG")
    picture.seek(0)
    output = BytesIO()
    if kind == "docx":
        from docx import Document

        document = Document()
        document.add_paragraph(body)
        document.add_picture(picture)
    else:
        from pptx import Presentation

        document = Presentation()
        slide = document.slides.add_slide(document.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, 100000, 100000).text = body
        slide.shapes.add_picture(picture, 0, 100000)
    document.save(output)
    return output.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("capability", ["chat", "deep_solve"])
@pytest.mark.parametrize("resend", [False, True])
@pytest.mark.parametrize(
    "kind,per_doc,total,tighten",
    [
        ("txt", 200000, 150000, False),
        ("txt", 10, 20, False),
        ("docx", 75, 2000, False),
        ("pptx", 75, 2000, False),
        ("docx", 200000, 150000, False),
        ("pptx", 200000, 150000, False),
        ("txt", 10, 20, True),
        ("zip", 200000, 150000, True),
        ("docx", 75, 2000, True),
        ("pptx", 75, 2000, True),
    ],
)
async def test_replay_keeps_stored_document_text(
    monkeypatch, tmp_path, capability, resend, kind, per_doc, total, tighten
):
    import base64

    from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore
    from deeptutor.utils import document_extractor

    files = LocalDiskAttachmentStore(root=tmp_path / "files")
    monkeypatch.setattr("deeptutor.services.storage.get_attachment_store", lambda: files)
    captured = []

    class Capture:
        async def handle(self, context):
            captured.append((context.user_message, context.metadata["source_index"]))
            if resend and len(captured) == 1:
                yield StreamEvent(type=StreamEventType.ERROR, source=capability, content="Failed")
                return
            yield StreamEvent(type=StreamEventType.CONTENT, source=capability, content="OK")
            yield StreamEvent(type=StreamEventType.DONE, source=capability)

    _patch_turn_services(monkeypatch, Capture)
    db = tmp_path / "history.db"
    runtime = TurnRuntimeManager(SQLiteSessionStore(db_path=db))

    limits = (20_000_000, 25_000_000, per_doc, total)
    monkeypatch.setattr(document_extractor, "_current_limits", lambda: limits)
    duplicates = kind == "txt" and per_doc > 10
    if kind == "zip":
        from io import BytesIO
        from zipfile import ZipFile

        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("notes.txt", b"a" * 12_000)
        uploads = [
            ("one", "notes.zip", data.getvalue()),
            ("two", "book.txt", b"b" * 9_980),
            ("three", "solution.txt", b"Answer is 42."),
        ]
    elif duplicates:
        uploads = [("one", "notes.txt", b"Optics"), ("two", "notes.txt", b"Algebra")]
    elif kind == "txt":
        uploads = [("one", "notes.txt", b"a" * 50)]
    else:
        body = "a" * (149950 if total == 150000 else 20)
        uploads = [("one", f"notes.{kind}", _pictured_document(kind, body))]

    def request():
        return {
            "content": "Compare these.",
            "capability": capability,
            "attachments": [
                {
                    "type": "file",
                    "id": key,
                    "filename": filename,
                    "base64": base64.b64encode(text).decode(),
                }
                for key, filename, text in uploads
            ],
        }

    session, turn = await runtime.start_turn(request())
    async for _ in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    store = SQLiteSessionStore(db_path=db)
    saved = await store.get_last_message(session["id"], role="user")
    docs = [a for a in saved["attachments"] if a["type"] == "file"]
    assert len(docs) == len(uploads)
    assert all(a["extracted_text"] and not a["base64"] for a in docs)
    if kind in {"docx", "pptx"}:
        assert "embedded images from this file" in docs[0]["extracted_text"]
    if tighten:
        limits = (*limits[:2], 10_000, 20_000) if kind == "zip" else (*limits[:2], 7, 12)
    runtime = TurnRuntimeManager(store)
    _, retry = await runtime.regenerate_last_turn(
        session["id"], overrides={"replay_snapshot": True} if resend else None
    )
    async for _ in runtime.subscribe_turn(retry["id"], after_seq=0):
        pass

    first, replay = captured
    if tighten:
        _, fresh = await runtime.start_turn(request())
        async for _ in runtime.subscribe_turn(fresh["id"], after_seq=0):
            pass
        assert replay != first
        if kind == "zip":
            if capability == "chat":
                assert replay[1]["at-three"] == "Answer is 42."
            else:
                assert "[File: solution.txt]\nAnswer is 42." in replay[0]
        assert replay == captured[2]
        return
    assert replay == first
    if not duplicates:
        return
    if capability == "chat":
        assert first[1] == {"at-one": "Optics", "at-two": "Algebra"}
    else:
        assert "[File: notes.txt]\nOptics\n\n[File: notes.txt]\nAlgebra" in first[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("fails_first", [False, True])
async def test_successful_edit_or_resend_saves_its_branch(monkeypatch, tmp_path, fails_first):
    attempts = 0

    class Capture:
        async def handle(self, _context):
            nonlocal attempts
            attempts += 1
            if fails_first and attempts == 1:
                yield StreamEvent(
                    type=StreamEventType.ERROR,
                    source="chat",
                    content="Fixture error",
                    metadata={"turn_terminal": True, "retryable": True},
                )
                return
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="Monday noted")
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    _patch_turn_services(monkeypatch, Capture)
    store = SQLiteSessionStore(db_path=tmp_path / "branches.db")
    runtime = TurnRuntimeManager(store)
    sid = "exam-branches"
    await store.create_session(session_id=sid)
    original_id = await store.add_message(sid, "user", "FRIDAY")
    original_reply = await store.add_message(
        sid, "assistant", "Friday noted", parent_message_id=original_id
    )
    await store.update_session_preferences(
        sid, {"selected_branches": {"null": original_id, str(original_id): original_reply}}
    )

    _, turn = await runtime.start_turn(
        {
            "session_id": sid,
            "content": "MONDAY",
            "capability": "chat",
            "parent_message_id": None,
            "select_branch_on_success": True,
        }
    )
    async for _ in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    edited = await store.get_last_message(sid, role="user")
    assert edited["content"] == "MONDAY"
    if fails_first:
        session = await store.get_session(sid)
        assert session["preferences"]["selected_branches"]["null"] == original_id
        _, retry = await runtime.regenerate_last_turn(sid, overrides={"replay_snapshot": True})
        async for _ in runtime.subscribe_turn(retry["id"], after_seq=0):
            pass

    session = await store.get_session(sid)
    assert session["preferences"]["selected_branches"] == {
        "null": edited["id"],
        str(original_id): original_reply,
    }
    messages = await store.get_messages(sid)
    assert [row["id"] for row in messages if row["role"] == "user"] == [original_id, edited["id"]]
    assert messages[-1]["parent_message_id"] == edited["id"]
    assert messages[-1]["content"] == "Monday noted"


@pytest.mark.asyncio
async def test_turn_runtime_bootstraps_question_followup_context_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}

    class FakeContextBuilder:
        def __init__(self, session_store, *_args, **_kwargs) -> None:
            self.store = session_store

        async def build(self, **kwargs):
            messages = await self.store.get_messages_for_context(kwargs["session_id"])
            captured["history_messages"] = messages
            return SimpleNamespace(
                conversation_history=[
                    {"role": item["role"], "content": item["content"]} for item in messages
                ],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class FakeOrchestrator:
        async def handle(self, context):
            captured["conversation_history"] = context.conversation_history
            captured["config_overrides"] = context.config_overrides
            captured["metadata"] = context.metadata
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="Let's discuss this question.",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(
            read_l3_concat=lambda: "",
            emit=_noop_async,
        ),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Why is my answer wrong?",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {
                "followup_question_context": {
                    "parent_quiz_session_id": "quiz_session_1",
                    "question_id": "q_2",
                    "question_type": "choice",
                    "difficulty": "hard",
                    "concentration": "win-rate comparison",
                    "question": "Which criterion best describes density?",
                    "options": {
                        "A": "Coverage",
                        "B": "Informative value",
                        "C": "Relevant content without redundancy",
                        "D": "Credibility",
                    },
                    "user_answer": "B",
                    "correct_answer": "C",
                    "explanation": "Density focuses on including relevant content without redundancy.",
                    "knowledge_context": "Density measures whether content is relevant and non-redundant.",
                }
            },
        }
    )

    events = []
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(event)

    # session_meta may arrive after `done` from the title generator —
    # filter it out so the timing race doesn't flake the assertion.
    assert [e["type"] for e in events if e["type"] != "session_meta"] == [
        "session",
        "content",
        "done",
    ]
    detail = await store.get_session_with_messages(session["id"])
    assert detail is not None
    assert [message["role"] for message in detail["messages"]] == ["system", "user", "assistant"]
    assert "Question Follow-up Context" in detail["messages"][0]["content"]
    assert "Which criterion best describes density?" in detail["messages"][0]["content"]
    assert "User answer: B" in detail["messages"][0]["content"]
    assert captured["conversation_history"][0]["role"] == "system"
    assert "followup_question_context" not in captured["config_overrides"]
    assert captured["metadata"]["question_followup_context"]["question_id"] == "q_2"


@pytest.mark.asyncio
async def test_turn_runtime_rejects_deep_research_without_explicit_config(
    tmp_path,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)

    with pytest.raises(RuntimeError, match="Invalid deep research config"):
        await runtime.start_turn(
            {
                "type": "start_turn",
                "content": "research transformers",
                "session_id": None,
                "capability": "deep_research",
                "tools": ["rag"],
                "knowledge_bases": ["research-kb"],
                "attachments": [],
                "language": "en",
                "config": {},
            }
        )


@pytest.mark.asyncio
async def test_turn_runtime_persists_deep_research_session_preference(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)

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
        async def handle(self, _context):
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="deep_research",
                stage="reporting",
                content="Research report ready.",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="deep_research")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(
            read_l3_concat=lambda: "",
            emit=_noop_async,
        ),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "research transformers",
            "session_id": None,
            "capability": "deep_research",
            "tools": ["rag", "web_search"],
            "knowledge_bases": ["research-kb"],
            "attachments": [],
            "language": "en",
            "config": {
                "mode": "report",
                "depth": "standard",
            },
        }
    )

    events = []
    async for event in runtime.subscribe_turn(turn["id"], after_seq=0):
        events.append(event)

    # session_meta may arrive after `done` from the title generator —
    # filter it out so the timing race doesn't flake the assertion.
    assert [e["type"] for e in events if e["type"] != "session_meta"] == [
        "session",
        "content",
        "done",
    ]
    detail = await store.get_session_with_messages(session["id"])
    assert detail is not None
    assert detail["preferences"]["capability"] == "deep_research"
    assert detail["preferences"]["tools"] == ["rag", "web_search"]


@pytest.mark.asyncio
async def test_turn_runtime_injects_memory_and_refreshes_after_completion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}

    class FakeContextBuilder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def build(self, **_kwargs):
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="Recent chat summary",
                token_count=0,
                budget=0,
            )

    class FakeOrchestrator:
        async def handle(self, context):
            captured["conversation_history"] = context.conversation_history
            captured["memory_context"] = context.memory_context
            captured["learning_journal_context"] = context.learning_journal_context
            captured["conversation_context_text"] = context.metadata.get(
                "conversation_context_text"
            )
            captured["user_profile_prompt"] = context.metadata.get("user_profile_prompt")
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="Stored reply",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    emit_calls: list[object] = []

    async def fake_emit(event):
        emit_calls.append(event)
        return None

    monkeypatch.setattr(
        "deeptutor.services.settings.user_profile.get_user_profile",
        lambda: {"name": "Frank", "bio": ""},
    )
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(
            read_l3_concat=lambda: "## Memory\n## Preferences\n- Prefer concise answers.",
            emit=fake_emit,
        ),
    )
    monkeypatch.setattr(
        "deeptutor.services.learning_journal.get_learning_journal_store",
        lambda: SimpleNamespace(
            injection_markdown=lambda: "# Learning journal\n## Mission\n- Topic: FFT",
        ),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "hello, i'm frank",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "memory_references": ["preferences"],
            "language": "en",
            "config": {},
        }
    )

    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert captured["memory_context"] == "## Memory\n## Preferences\n- Prefer concise answers."
    assert captured["learning_journal_context"] == ("# Learning journal\n## Mission\n- Topic: FFT")
    assert captured["conversation_history"] == []
    assert captured["conversation_context_text"] == "Recent chat summary"
    assert '{"name": "Frank"}' in str(captured["user_profile_prompt"])


@pytest.mark.asyncio
async def test_a_null_mode_on_the_wire_keeps_the_conversation_in_the_mode_it_was_in(
    tmp_path, monkeypatch
):
    """The client writes ``mastery_session_mode`` on every turn and leaves it
    null whenever it does not happen to hold the mode in memory — a reload, or
    a session loaded from the server before its preference came back.

    Reading that null as "the client said none" threw the mode away, so the
    tutor was told it was studying while the learner watched the outline mode
    highlighted above the transcript — and never switched, because it believed
    it already had.
    """
    from deeptutor.capabilities.mastery.mode import enforced_mode

    # The resolution the preparer performs, isolated: payload first, stored
    # preference when the payload said nothing.
    def resolve(payload_value, stored):
        return enforced_mode(payload_value or stored)

    assert resolve("outline", None) == "outline"
    assert resolve(None, "outline") == "outline"
    assert resolve("", "outline") == "outline"
    # An explicit switch still wins over what was stored.
    assert resolve("review", "outline") == "review"
    # And a conversation that has never had one stays unrecorded.
    assert resolve(None, None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("mime_type", ["image/png", "", None])
async def test_prior_image_attachments_are_reattached_on_the_next_turn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    mime_type: str | None,
) -> None:
    """An image attached in turn 1 must still reach a vision model on turn 2.

    Multimodal blocks exist only on the upload turn and the source manifest
    deliberately excludes images, so without re-attachment the model loses
    the image entirely and asks the learner to resend it (#1438). The
    executor re-attaches the conversation's earlier images (URL-only; the
    multimodal layer resolves the bytes from the attachment store), and the
    new message row must not duplicate them.
    """
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: list[list[SimpleNamespace]] = []
    manifests: list[str] = []

    class FakeContextBuilder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def build(self, **kwargs):
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class FakeOrchestrator:
        async def handle(self, context):
            captured.append(list(context.attachments or []))
            manifests.append(context.source_manifest or "")
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="ok",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.book.context.build_book_context",
        lambda *_args, **_kwargs: SimpleNamespace(text="", references=[], warnings=[], sections={}),
    )
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr(
        "deeptutor.services.skill.get_skill_service",
        _fake_skill_service,
    )
    monkeypatch.setattr(
        "deeptutor.services.persona.get_persona_service",
        _fake_persona_service,
    )

    image_attachment = {
        "type": "image",
        "url": "/files/attachments/s1/img-1/shot.png",
        "filename": "shot.png",
        "base64": "",
    }

    if mime_type is not None:
        image_attachment["mime_type"] = mime_type

    session, turn1 = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "what is in this picture?",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [image_attachment],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn1["id"], after_seq=0):
        pass

    # Read the persisted attachment in a fresh runtime.
    runtime = TurnRuntimeManager(SQLiteSessionStore(tmp_path / "chat_history.db"))
    _session2, turn2 = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "and the top left corner?",
            "session_id": session["id"],
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn2["id"], after_seq=0):
        pass

    assert [att.url for att in captured[0]] == [image_attachment["url"]]
    # Turn 2 carries no payload attachment, yet the conversation's earlier
    # image is re-attached for the model. (The payload contract has no
    # attachment id, so the URL is the stable identity across turns.)
    assert len(captured[1]) == 1
    assert "shot.png" not in manifests[1]
    reattached = captured[1][0]
    assert reattached.base64 == ""
    assert reattached.url == image_attachment["url"]

    # The turn-2 message row must not duplicate the attachment: the image
    # belongs to turn 1's row and the re-attachment is per-turn context only.
    rows = await store.get_messages(session["id"])
    user_rows = [m for m in rows if m.get("role") == "user"]
    assert user_rows[-1].get("attachments") == []


@pytest.mark.asyncio
async def test_reattaching_the_same_image_does_not_duplicate_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: list[list[SimpleNamespace]] = []

    class FakeContextBuilder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def build(self, **kwargs):
            return SimpleNamespace(
                conversation_history=[],
                conversation_summary="",
                context_text="",
                token_count=0,
                budget=0,
            )

    class FakeOrchestrator:
        async def handle(self, context):
            captured.append(list(context.attachments or []))
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.book.context.build_book_context",
        lambda *_args, **_kwargs: SimpleNamespace(text="", references=[], warnings=[], sections={}),
    )
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr(
        "deeptutor.services.skill.get_skill_service",
        _fake_skill_service,
    )
    monkeypatch.setattr(
        "deeptutor.services.persona.get_persona_service",
        _fake_persona_service,
    )

    image_attachment = {
        "type": "image",
        "url": "/files/attachments/s1/img-1/shot.png",
        "filename": "shot.png",
        "mime_type": "image/png",
        "base64": "",
    }
    session, turn1 = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "look",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [image_attachment],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn1["id"], after_seq=0):
        pass

    _session2, turn2 = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "look again",
            "session_id": session["id"],
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [image_attachment],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn2["id"], after_seq=0):
        pass

    # The same file re-attached in turn 2 must not appear twice: the fresh
    # record and the re-attached prior entry share one URL, and the URL is
    # the dedupe key.
    assert [att.url for att in captured[1]] == [image_attachment["url"]]


@pytest.mark.asyncio
async def test_selection_tutoring_never_mounts_the_learning_journal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """A selected-text question must not inherit a carried-over study mission (#740).

    The journal snapshot is a standing part of the system prompt, so a sidebar
    question about one passage would otherwise answer *as if* it knew what the
    learner is studying. Memory avoids this by only reading what the client
    asks for; the journal has no such client input, so it needs its own guard.
    Asserting the store is never consulted pins that guard, rather than a
    snapshot that merely happens to be empty.
    """
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}
    journal_reads: list[str] = []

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
            captured["learning_journal_context"] = context.learning_journal_context
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="It forks the process.",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    class FakeJournalStore:
        def injection_markdown(self) -> str:
            journal_reads.append("consulted")
            return "# Learning journal\n## Mission\n- Topic: FFT"

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "## Preferences\n- Concise.", emit=None),
    )
    monkeypatch.setattr(
        "deeptutor.services.learning_journal.get_learning_journal_store",
        lambda: FakeJournalStore(),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "what does this line mean?",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            # Deliberately still requested: the client opting into memory must
            # not be what keeps the journal out of a selection turn.
            "memory_references": ["preferences"],
            "language": "en",
            "config": {},
            "selection_tutor_context": {
                "selected_text": "fork() returns in two processes.",
                "source_message_text": "In Unix, fork() returns in two processes.",
                "source_message_role": "assistant",
            },
        }
    )

    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert captured["learning_journal_context"] == ""
    assert journal_reads == []


@pytest.mark.asyncio
async def test_side_chats_never_mount_the_learning_journal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """A side-chat question must not inherit a carried-over study mission (#740).

    The journal snapshot is a standing part of the system prompt, so a sidebar
    question about the conversation would otherwise answer *as if* it knew what the
    learner is studying. Memory avoids this by only reading what the client
    asks for; the journal has no such client input, so it needs its own guard.
    Asserting the store is never consulted pins that guard, rather than a
    snapshot that merely happens to be empty.
    """
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}
    journal_reads: list[str] = []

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
            captured["learning_journal_context"] = context.learning_journal_context
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="It forks the process.",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    class FakeJournalStore:
        def injection_markdown(self) -> str:
            journal_reads.append("consulted")
            return "# Learning journal\n## Mission\n- Topic: FFT"

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "## Preferences\n- Concise.", emit=None),
    )
    monkeypatch.setattr(
        "deeptutor.services.learning_journal.get_learning_journal_store",
        lambda: FakeJournalStore(),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    parent = await store.ensure_session(None)
    await store.add_message(parent["id"], "assistant", "In Unix, fork() returns in two processes.")
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "what does this line mean?",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            # Deliberately still requested: the client opting into memory must
            # not be what keeps the journal out of a side chat.
            "memory_references": ["preferences"],
            "language": "en",
            "config": {},
            "selection_tutor_context": {"parent_session_id": parent["id"]},
        }
    )

    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    assert captured["learning_journal_context"] == ""
    assert journal_reads == []


def _patch_turn_services(monkeypatch, orchestrator) -> None:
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

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", orchestrator)
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)


@pytest.mark.asyncio
async def test_a_quote_is_read_back_in_front_of_the_question(monkeypatch, tmp_path) -> None:
    """A selection added to the composer reaches the model as quoted text —
    not as a document to extract — and the stored attachment keeps its words."""
    import base64

    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}

    class FakeOrchestrator:
        async def handle(self, context):
            captured["message"] = context.user_message
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="Because the child gets 0.",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    _patch_turn_services(monkeypatch, FakeOrchestrator)
    quote = "fork() returns twice:\nonce in each process."
    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Why twice?",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [
                {
                    "type": "quote",
                    "filename": "quote.md",
                    "mime_type": "text/markdown",
                    "base64": base64.b64encode(quote.encode()).decode(),
                }
            ],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    message = str(captured["message"])
    assert "> fork() returns twice:\n> once in each process." in message
    assert message.rstrip().endswith("Why twice?")
    assert "[Attached Documents]" not in message
    detail = await store.get_session_with_messages(session["id"])
    user = next(m for m in detail["messages"] if m["role"] == "user")
    assert user["content"] == "Why twice?"
    assert user["attachments"][0]["type"] == "quote"
    assert user["attachments"][0]["extracted_text"] == quote


@pytest.mark.asyncio
async def test_a_message_sent_mid_turn_waits_in_the_turn_inbox(monkeypatch, tmp_path) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    read: list[list[dict]] = []
    started = asyncio.Event()
    release = asyncio.Event()

    class FakeOrchestrator:
        async def handle(self, context):
            started.set()
            await release.wait()
            read.append(context.runtime.drain_user_inputs())
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    _patch_turn_services(monkeypatch, FakeOrchestrator)
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Explain FFT",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {},
        }
    )
    consumer = asyncio.create_task(_drain(runtime.subscribe_turn(turn["id"], after_seq=0)))
    await asyncio.wait_for(started.wait(), 5)
    assert runtime.deliver_user_input(turn["id"], "in-1", "Use an example")
    assert runtime.deliver_user_input(turn["id"], "in-2", "Never mind this one")
    assert runtime.deliver_user_input(turn["id"], "w-1", "", withdraw="in-2")
    release.set()
    await asyncio.wait_for(consumer, 5)

    assert read == [[{"command_id": "in-1", "content": "Use an example"}]]
    # The inbox goes with the turn; a late message is the client's to resend.
    assert not runtime.deliver_user_input(turn["id"], "in-3", "too late")


async def _drain(stream) -> None:
    async for _event in stream:
        pass


@pytest.mark.asyncio
async def test_side_chat_persists_its_structured_source_on_the_assistant_row(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    from deeptutor.services.session.model_history import SOURCE_MESSAGE_METADATA_KEY

    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    parent = await store.create_session("Parent")
    source = await store.add_message(parent["id"], "assistant", "It returns twice.")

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
            yield StreamEvent(
                type=StreamEventType.CONTENT,
                source="chat",
                stage="responding",
                content="Because both processes continue.",
                metadata={"call_kind": "llm_final_response"},
            )
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    async def title_after_done(*_args, **_kwargs):
        return None

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        "deeptutor.services.session.context_builder.ContextBuilder", FakeContextBuilder
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(runtime, "_maybe_generate_session_title", title_after_done)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Why twice?",
            "session_id": None,
            "capability": None,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "language": "en",
            "config": {
                "selection_tutor_context": {
                    "scope": "conversation",
                    "parent_session_id": parent["id"],
                    "quoted_message_id": source,
                }
            },
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    messages = await store.get_messages(session["id"])
    assistant = messages[-1]
    assert assistant["metadata"][SOURCE_MESSAGE_METADATA_KEY] == {
        "message_id": source,
        "role": "assistant",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("capability", ["deep_solve", "visualize"])
async def test_attached_reading_sections_reach_non_chat_capabilities(
    monkeypatch, tmp_path, capability
) -> None:
    """Chat reads attached Reading units through ``read_source``; capabilities
    without that tool get them inline, like attached documents and books."""
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    runtime = TurnRuntimeManager(store)
    captured: dict[str, object] = {}

    class FakeOrchestrator:
        async def handle(self, context):
            captured["message"] = context.user_message
            yield StreamEvent(type=StreamEventType.DONE, source=capability)

    _patch_turn_services(monkeypatch, FakeOrchestrator)
    resolved: list[object] = []

    def fake_resolve(references):
        resolved.append(references)
        return [
            SimpleNamespace(
                name="Lecture 3 — Page 2",
                full_text="Lecture 3, page 2\n\nA sequence converges if ...",
            )
        ]

    monkeypatch.setattr("deeptutor.reading.references.resolve_reading_sources", fake_resolve)
    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "Solve exercise 4",
            "session_id": None,
            "capability": capability,
            "tools": [],
            "knowledge_bases": [],
            "attachments": [],
            "reading_references": [
                {"material_id": "0123456789abcdef", "revision": 1, "locators": [2]}
            ],
            "language": "en",
            "config": {},
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass

    message = str(captured["message"])
    assert "[Reading Sections]\nLecture 3, page 2\n\nA sequence converges if ..." in message
    assert message.rstrip().endswith("[User Question]\nSolve exercise 4")
    assert resolved == [[{"material_id": "0123456789abcdef", "revision": 1, "locators": [2]}]]


def test_reading_sections_context_keeps_attached_units_within_budget(monkeypatch) -> None:
    """24 units of 60k chars each stay within one budget: the unit that crosses
    it is cut with a marker, and the rest are named but not inlined."""
    from deeptutor.services.session import _turn_runtime_shared as shared

    sources = [
        SimpleNamespace(name=f"Lecture — Page {page}", full_text=f"Page {page}\n\n" + "x" * 60_000)
        for page in range(1, 25)
    ]
    monkeypatch.setattr(
        "deeptutor.reading.references.resolve_reading_sources", lambda _references: sources
    )

    context = shared._reading_sections_context([{"material_id": "0123456789abcdef"}])

    assert len(context) < shared.READING_SECTIONS_MAX_CHARS + 2_000
    assert context.startswith("Page 1\n\n")
    assert "[Lecture — Page 1: truncated, 60,000 of 60,008 characters shown]" in context
    assert "Page 2\n" not in context
    assert context.endswith(
        "[23 more attached reading section(s) left out, over the 60,000-character limit: "
        + "; ".join(f"Lecture — Page {page}" for page in range(2, 25))
        + "]"
    )


async def _context_of_an_edit(
    monkeypatch: pytest.MonkeyPatch,
    store: SQLiteSessionStore,
    session_id: str,
):
    """What the model gets when a message without a parent is edited."""
    runtime = TurnRuntimeManager(store)
    contexts = []

    class FakeOrchestrator:
        async def handle(self, context):
            contexts.append(context)
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr(
        "deeptutor.services.llm.config.get_llm_config",
        lambda: LLMConfig(model="test-model", api_key="key", max_tokens=2000),
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)

    _session, turn = await runtime.start_turn(
        {
            "type": "start_turn",
            "content": "My exam is on MONDAY",
            "session_id": session_id,
            "parent_message_id": None,
            "capability": "chat",
            "language": "en",
        }
    )
    async for _event in runtime.subscribe_turn(turn["id"], after_seq=0):
        pass
    [context] = contexts
    return context


@pytest.mark.asyncio
async def test_editing_the_first_message_starts_without_the_old_conversation(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    session = await store.create_session()
    image = {"type": "image", "filename": "plan.png", "url": "/files/plan.png", "id": "plan"}
    await store.add_message(session["id"], "user", "My exam is on FRIDAY", attachments=[image])
    answer = await store.add_message(session["id"], "assistant", "Friday it is")
    await store.update_summary(session["id"], "The exam is on FRIDAY", answer)

    context = await _context_of_an_edit(monkeypatch, store, session["id"])

    assert context.conversation_history == []
    assert context.attachments == []
    assert "FRIDAY" not in str(context)


@pytest.mark.asyncio
async def test_an_edit_in_a_chat_that_recorded_no_parents_keeps_its_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    # Older PocketBase sessions: every message looks like the first one.
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    session = await store.create_session()
    for role, content in [("user", "I study biology"), ("assistant", "Noted")]:
        await store.add_message(session["id"], role, content, parent_message_id=None)

    context = await _context_of_an_edit(monkeypatch, store, session["id"])

    assert [item["content"] for item in context.conversation_history] == [
        "I study biology",
        "Noted",
    ]


@pytest.mark.asyncio
async def test_a_stopped_answer_is_saved_under_its_question(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    store = SQLiteSessionStore(tmp_path / "chat_history.db")
    saved = []
    add_message = store.add_message

    async def record(**kwargs):
        saved.append(kwargs)
        return await add_message(**kwargs)

    monkeypatch.setattr(store, "add_message", record)
    session = await store.create_session()
    started = asyncio.Event()

    class StoppedOrchestrator:
        async def handle(self, _context):
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="Mito")
            started.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(
        "deeptutor.services.llm.config.get_llm_config",
        lambda: LLMConfig(model="test-model", api_key="key", max_tokens=2000),
    )
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", StoppedOrchestrator)
    monkeypatch.setattr(
        "deeptutor.services.memory.get_memory_store",
        lambda: SimpleNamespace(read_l3_concat=lambda: "", emit=_noop_async),
    )
    monkeypatch.setattr("deeptutor.services.skill.get_skill_service", _fake_skill_service)
    monkeypatch.setattr("deeptutor.services.persona.get_persona_service", _fake_persona_service)
    runtime = TurnRuntimeManager(store)
    _session, turn = await runtime.start_turn(
        {"type": "start_turn", "content": "Hi", "session_id": session["id"], "capability": "chat"}
    )
    await asyncio.wait_for(started.wait(), 5)
    await runtime.cancel_turn(turn["id"])

    question, answer = await store.get_messages(session["id"])
    assert saved[-1]["role"] == "assistant"
    assert saved[-1]["parent_message_id"] == question["id"]

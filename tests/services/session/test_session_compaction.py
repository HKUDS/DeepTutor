"""Durable history, scoped manual compaction and private continuation boundaries."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import HTTPException
import pytest

from deeptutor.api.routers import sessions
from deeptutor.runtime.coordination import MemoryCoordinator
from deeptutor.services.session import compaction
from deeptutor.services.session.context_builder import (
    ContextBuilder,
    _ContextSummaryAgent,
    _count_model_context_tokens,
    branch_summary,
)
from deeptutor.services.session.model_history import (
    matches_model_route,
    model_route,
    normalize_model_turn,
    replay_history,
    summary_snapshot,
)
from deeptutor.services.session.protocol import NoLlmAccess
from deeptutor.services.session.scope import coordination_scope
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from tests.services.session.test_model_history import rows, turn_record


@pytest.fixture
def config():
    return SimpleNamespace(
        model="gpt-test",
        binding="openai",
        context_window=8192,
        max_tokens=1024,
        api_key="secret",
        base_url="https://gateway-a.invalid",
    )


@pytest.fixture
def store(monkeypatch, tmp_path, config):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    db = SQLiteSessionStore(tmp_path / "history.db")
    coordinator = MemoryCoordinator(lease_ttl_seconds=5)
    monkeypatch.setattr(sessions, "get_session_store", lambda: db)
    monkeypatch.setattr(
        sessions, "_turn_application_service", lambda: SimpleNamespace(coordinator=coordinator)
    )
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: config)
    return db, coordinator


async def seed(db):
    sid = (await db.create_session())["id"]
    await db.add_message(sid, "user", "First question")
    old = await db.add_message(
        sid, "assistant", "First answer", metadata={"model_turn": turn_record()}
    )
    await db.add_message(sid, "user", "Last question")
    leaf = await db.add_message(sid, "assistant", "Last answer")
    return sid, old, leaf


@pytest.mark.asyncio
async def test_compact_selected_branch_keeps_raw_rows_and_never_folds_latest(store, monkeypatch):
    db, _ = store
    sid, old, leaf = await seed(db)
    sibling = await db.add_message(sid, "user", "Sibling", parent_message_id=None)
    original = await db.get_messages_for_context(sid)
    method = AsyncMock(return_value=("Earlier topic", []))
    monkeypatch.setattr(ContextBuilder, "_summarize", method)
    first = await sessions.get_context_summary(sid, str(leaf))
    assert first.summary == "" and first.retained_messages == 4
    request = sessions.CompactHistoryRequest(leaf_message_id=leaf, language="zh")
    result = await sessions.compact_session_history(sid, request)
    assert result.compacted and result.summary == "Earlier topic"
    assert result.history_tokens < result.previous_history_tokens
    assert result.summarized_messages == 2 and result.retained_messages == 2
    assert result.summary_up_to_msg_id == old
    assert method.call_args.kwargs["language"] == "zh"
    assert (
        method.call_args.kwargs["source_text"] == "User: First question\n\nAssistant: First answer"
    )
    assert (await sessions.get_context_summary(sid, str(leaf))).summary == "Earlier topic"
    assert not (await sessions.get_context_summary(sid, str(sibling))).summary
    assert not (await sessions.compact_session_history(sid, request)).compacted
    assert method.await_count == 1
    assert await db.get_messages_for_context(sid) == original
    with pytest.raises(HTTPException) as exc:
        await sessions.get_context_summary(sid, "not-a-row")
    assert exc.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["busy", "lease", "changed", "denied", "empty", "error"])
async def test_compaction_fails_without_overwriting_session(store, monkeypatch, scenario):
    db, coordinator = store
    sid, old, leaf = await seed(db)
    if scenario == "busy":
        await db.begin_turn(sid)
    if scenario == "lease":
        await coordinator.acquire_turn("other", f"{coordination_scope(db)}:{sid}", "a")
    if scenario == "denied":

        def denied(_selection):
            raise NoLlmAccess

        monkeypatch.setattr(compaction, "resolve_turn_model_selection", denied)

    async def summarize(*a, **kwargs):
        if scenario == "changed":
            await db.update_summary(sid, "Newer summary", old)
            return "Stale summary", []
        if scenario == "empty":
            return "", []
        if scenario == "error":
            raise RuntimeError("provider-specific detail")
        pytest.fail("The summary model must not be called.")

    monkeypatch.setattr(ContextBuilder, "_summarize", summarize)
    with pytest.raises(HTTPException) as exc:
        await sessions.compact_session_history(
            sid, sessions.CompactHistoryRequest(leaf_message_id=leaf)
        )
    assert exc.value.status_code == {"denied": 403, "empty": 502, "error": 502}.get(scenario, 409)
    assert "provider-specific" not in exc.value.detail
    assert (await db.get_session(sid))["compressed_summary"] == (
        "Newer summary" if scenario == "changed" else ""
    )
    if scenario != "lease":
        assert await coordinator.acquire_turn("next", f"{coordination_scope(db)}:{sid}", "b")


@pytest.mark.asyncio
async def test_delete_invalidates_summary_and_replayed_snapshot_without_damaging_tools(
    store, config
):
    db, _ = store
    sid, old, leaf = await seed(db)
    await db.update_summary(sid, "Deleted fact", old)
    await db.add_message(sid, "user", "Another question")
    record = turn_record()
    record["route"] = model_route(config)
    original = deepcopy(record["messages"])
    record["messages"].insert(0, summary_snapshot("Deleted fact"))
    record["messages"].insert(
        1, {"role": "user", "content": "Deleted source", "_context_snapshot": "sources"}
    )
    await db.add_message(sid, "assistant", "Another answer", metadata={"model_turn": record})
    assert (await db.delete_turn_by_message(sid, old))["deleted"]
    session = await db.get_session(sid)
    assert session["summary_up_to_msg_id"] == 0 and not session["compressed_summary"]
    result = await ContextBuilder(db).build(session_id=sid, llm_config=config)
    assert not result.conversation_summary and "Deleted" not in str(result.model_history)
    assert result.model_history[-len(original) :] == original
    assert branch_summary({"compressed_summary": "corrupt", "summary_up_to_msg_id": 0}, []) == (
        "",
        0,
    )


def test_same_model_new_endpoint_or_key_drops_only_private_continuation(config):
    record = turn_record()
    route = model_route(config)
    assert "secret" not in str(route) and "gateway-a" not in str(route)
    record["route"] = route
    record["context_calibration"] = {"counter": "approx", "observed": 47, "estimated": 41}
    record["messages"][1]["_provider_response_state"] = {"reasoning_content": "private plan"}
    record["messages"][1]["tool_calls"][0]["extra_content"] = {"signature": "opaque"}
    assert normalize_model_turn(record)["context_calibration"] == record["context_calibration"]
    assert matches_model_route(route, model_route(config))
    assert replay_history(rows(record), route=route)[1]["reasoning_content"] == "private plan"
    for field, value in (("api_key", "rotated"), ("base_url", "https://b.invalid")):
        changed = deepcopy(config)
        setattr(changed, field, value)
        switched = replay_history(rows(record), route=model_route(changed))
        assert (
            "reasoning_content" not in switched[1] and "_provider_response_state" not in switched[1]
        )
        assert "extra_content" not in switched[1]["tool_calls"][0]
        assert switched[2]["content"] == "tool evidence"
    assert not matches_model_route({"provider": route["provider"], "model": route["model"]}, route)


@pytest.mark.asyncio
async def test_chat_soft_history_target_preserves_whole_exchange(store, config):
    db, _ = store
    sid = (await db.create_session())["id"]
    await db.add_message(sid, "user", "Question")
    record = turn_record("text " * 3400)
    record["route"] = model_route(config)
    await db.add_message(sid, "assistant", "Answer", metadata={"model_turn": record})
    result = await ContextBuilder(db).build(session_id=sid, llm_config=config, request_guard=True)
    assert result.token_count > result.budget
    assert result.model_history == record["messages"]
    assert (await db.get_session(sid))["summary_up_to_msg_id"] == 0


@pytest.mark.asyncio
async def test_soft_target_keeps_legacy_question_with_oversized_answer(store, config, monkeypatch):
    db, _ = store
    sid = (await db.create_session())["id"]
    await db.add_message(sid, "user", "Question")
    await db.add_message(sid, "assistant", "verbose answer " * 1200)
    builder = ContextBuilder(db)
    summarize = AsyncMock(return_value=("Detached question", []))
    monkeypatch.setattr(builder, "_summarize", summarize)
    result = await builder.build(session_id=sid, llm_config=config, request_guard=True)
    assert [m["role"] for m in result.model_history] == ["user", "assistant"]
    summarize.assert_not_awaited()


@pytest.mark.asyncio
async def test_manual_summary_preserves_selection_and_owns_lease(store, monkeypatch, config):
    db, coordinator = store
    sid, _, leaf = await seed(db)
    selected = {"profile_id": "connection", "model_id": "model"}
    checked = []
    monkeypatch.setattr(
        compaction, "resolve_turn_model_selection", lambda raw: checked.append(raw) or raw
    )
    monkeypatch.setattr(
        "deeptutor.services.model_selection.runtime.resolve_llm_config_for_selection",
        lambda raw: checked.append(raw) or config,
    )

    async def summarize(*args, **kwargs):
        key = f"{coordination_scope(db)}:{sid}"
        assert await coordinator.acquire_turn("other", key, "background") is None
        return "Chosen model summary", []

    monkeypatch.setattr(ContextBuilder, "_summarize", summarize)
    request = sessions.CompactHistoryRequest(leaf_message_id=leaf, llm_selection=selected)
    result = await sessions.compact_session_history(sid, request)
    assert result.compacted
    assert [value["profile_id"] for value in checked] == ["connection", "connection"]


@pytest.mark.asyncio
async def test_automatic_summary_after_connection_switch_uses_public_transcript(
    store, config, monkeypatch
):
    db, _ = store
    sid = (await db.create_session())["id"]
    old_config = deepcopy(config)
    old_config.base_url = "https://old.invalid"
    for question, answer, evidence in (
        ("First", "First public answer", "text " * 3500),
        ("Second", "Second public answer", "short"),
    ):
        record = turn_record(evidence)
        record["route"] = model_route(old_config)
        await db.add_message(sid, "user", question)
        await db.add_message(sid, "assistant", answer, metadata={"model_turn": record})
    builder = ContextBuilder(db)
    summarize = AsyncMock(return_value=("Condensed", []))
    monkeypatch.setattr(builder, "_summarize", summarize)
    result = await builder.build(session_id=sid, llm_config=config, request_guard=True)
    assert result.conversation_summary == "Condensed"
    assert "replay_request" not in summarize.call_args.kwargs
    source = summarize.call_args.kwargs["source_text"]
    assert "First public answer" in source and "Second" not in source
    assert "private plan" not in source


@pytest.mark.asyncio
async def test_summary_http_contract_with_fake_stream(store, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    db, _ = store
    sid, old, leaf = await seed(db)
    app = FastAPI()
    app.include_router(sessions.router, prefix="/api/sessions")
    monkeypatch.setattr("deeptutor.agents.base_agent.get_agent_params", lambda module: {})

    async def fake_stream(self, **kwargs):
        assert "First question" in kwargs["user_prompt"]
        assert "Last answer" not in kwargs["user_prompt"]
        yield "<think>scratchpad</think>Historical facts"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", fake_stream)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            f"/api/sessions/{sid}/compact",
            json={"leaf_message_id": leaf, "language": "en"},
        )
        assert response.status_code == 200
        assert response.json()["summary"] == "Historical facts"
        assert response.json()["summary_up_to_msg_id"] == old
        preview = await client.get(f"/api/sessions/{sid}/context-summary?leaf_message_id={leaf}")
        assert preview.status_code == 200
        assert preview.json()["summary"] == response.json()["summary"]
        assert not preview.json()["compacted"]


@pytest.mark.asyncio
async def test_legacy_summary_copies_do_not_survive_an_invalid_cursor_or_rewrite(store, config):
    db, _ = store
    sid, old, _ = await seed(db)
    await db.add_message(sid, "user", "Another question")
    record = turn_record()
    record["route"] = model_route(config)
    record["messages"][:0] = [
        summary_snapshot("Obsolete"),
        summary_snapshot("Current"),
        {"role": "user", "content": "A source", "_context_snapshot": "sources"},
    ]
    await db.add_message(sid, "assistant", "Answer", metadata={"model_turn": record})
    original = await db.get_messages_for_context(sid)
    for cursor in [0, old]:
        await db.update_summary(sid, "Current", cursor)
        result = await ContextBuilder(db).build(session_id=sid, llm_config=config)
        assert "Obsolete" not in str(result.model_history)
        assert ("Current" in str(result.model_history)) == bool(cursor)
        assert "A source" in str(result.model_history)
        assert await db.get_messages_for_context(sid) == original


@pytest.mark.asyncio
async def test_missing_branch_cannot_fall_back_to_an_unrelated_history(store, config):
    db, _ = store
    sid, _, _ = await seed(db)
    foreign = (await db.create_session())["id"]
    invalid = await db.add_message(foreign, "user", "Other question")
    with pytest.raises(ValueError, match="branch"):
        await ContextBuilder(db).build(
            session_id=sid, llm_config=config, leaf_message_id=invalid, request_guard=True
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("delete_during_summary", [False, True])
async def test_automatic_compaction_does_not_restore_a_deleted_turn(
    store, config, monkeypatch, delete_during_summary
):
    db, _ = store
    sid = (await db.create_session())["id"]
    await db.add_message(sid, "user", "old")
    old = await db.add_message(sid, "assistant", "obsolete " * 4000)
    await db.add_message(sid, "user", "Current")
    leaf = await db.add_message(sid, "assistant", "Current answer")
    await db.begin_turn(sid)

    async def summarize(**kwargs):
        if delete_during_summary:
            assert (await db.delete_turn_by_message(sid, old))["deleted"]
        return "old facts", []

    builder = ContextBuilder(db)
    summary = AsyncMock(side_effect=summarize)
    monkeypatch.setattr(builder, "_summarize", summary)
    result = await builder.build(
        session_id=sid, llm_config=config, leaf_message_id=leaf, request_guard=True
    )
    summary.assert_awaited_once()
    expected = "" if delete_during_summary else "old facts"
    assert result.conversation_summary == expected
    assert (await db.get_session(sid))["compressed_summary"] == expected
    assert [m["content"] for m in result.model_history] == ["Current", "Current answer"]


@pytest.mark.asyncio
async def test_summary_conflict_reloads_once_even_when_the_new_history_still_overflows(
    store, config, monkeypatch
):
    db, _ = store
    sid = (await db.create_session())["id"]
    await db.add_message(sid, "user", "First question")
    first = await db.add_message(sid, "assistant", "First answer")
    await db.add_message(sid, "user", "Long question")
    await db.add_message(sid, "assistant", "long answer " * 4000)
    await db.add_message(sid, "user", "Current")
    leaf = await db.add_message(sid, "assistant", "Current answer")

    async def summarize(**kwargs):
        await db.update_summary(sid, "Concurrent summary", first)
        return "Superseded draft", []

    builder = ContextBuilder(db)
    summary = AsyncMock(side_effect=summarize)
    monkeypatch.setattr(builder, "_summarize", summary)
    result = await builder.build(
        session_id=sid, llm_config=config, leaf_message_id=leaf, request_guard=True
    )
    summary.assert_awaited_once()
    assert result.conversation_summary == "Concurrent summary"
    assert (await db.get_session(sid))["summary_up_to_msg_id"] == first
    assert [m["content"] for m in result.model_history] == ["Current", "Current answer"]


@pytest.mark.asyncio
async def test_manual_compaction_bounds_every_fold_including_an_oversize_prior_summary(
    store, config, monkeypatch
):
    db, _ = store
    config.context_window = 1024
    sid, old, leaf = await seed(db)
    await db.update_summary(sid, "prior " * 1400, old)
    await db.add_message(sid, "user", "Keep this question")
    latest = await db.add_message(sid, "assistant", "Do not summarize this")
    monkeypatch.setattr("deeptutor.agents.base_agent.get_agent_params", lambda module: {})
    prompts = []

    async def stream(self, **kwargs):
        prompts.append(kwargs["user_prompt"])
        messages = [
            {"role": "system", "content": kwargs["system_prompt"]},
            {"role": "user", "content": kwargs["user_prompt"]},
        ]
        assert _count_model_context_tokens(messages) + kwargs["max_tokens"] <= 921
        yield "Brief summary"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    result = await sessions.compact_session_history(
        sid, sessions.CompactHistoryRequest(leaf_message_id=latest)
    )
    assert result.compacted and result.summary_up_to_msg_id == leaf
    assert len(prompts) > 1
    assert "prior" in prompts[0] and "Last answer" in prompts[-1]
    assert all("Brief summary" in prompt for prompt in prompts[1:])
    assert "Keep this question" not in str(prompts)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["truncated", "too_small", "no_savings"])
async def test_manual_never_overwrites_history_for_unusable_summary(
    store, config, monkeypatch, failure
):
    db, _ = store
    sid, _, leaf = await seed(db)
    monkeypatch.setattr("deeptutor.agents.base_agent.get_agent_params", lambda module: {})
    if failure == "too_small":
        config.context_window = 128

    async def stream(self, **kwargs):
        if failure == "too_small":
            pytest.fail("Even the summary task itself cannot fit")
        if failure == "truncated":
            kwargs["outcome"].finish_reason = "length"
            yield "Partial"
        else:
            yield "Padding " * 500

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    request = sessions.CompactHistoryRequest(leaf_message_id=leaf)
    if failure == "no_savings":
        result = await sessions.compact_session_history(sid, request)
        assert not result.compacted and result.history_tokens == result.previous_history_tokens
    else:
        with pytest.raises(HTTPException) as exc:
            await sessions.compact_session_history(sid, request)
        assert exc.value.status_code == 502
    assert (await db.get_session(sid))["summary_up_to_msg_id"] == 0


@pytest.mark.asyncio
async def test_oversize_automatic_replay_falls_back_to_bounded_transcript(
    store, config, monkeypatch
):
    db, _ = store
    sid = (await db.create_session())["id"]
    config.context_window = 2048
    for content in ("older", "recent"):
        record = turn_record("evidence " * (650 if content == "older" else 1))
        record["route"] = model_route(config)
        record["tools"][0]["function"]["description"] = "very costly schema " * 900
        await db.add_message(sid, "user", content)
        await db.add_message(sid, "assistant", "Public answer", metadata={"model_turn": record})
    monkeypatch.setattr("deeptutor.agents.base_agent.get_agent_params", lambda module: {})

    async def stream(self, **kwargs):
        assert "older" in kwargs["user_prompt"] and "recent" not in kwargs["user_prompt"]
        assert "messages" not in kwargs and "tools" not in kwargs
        yield "Condensed"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    result = await ContextBuilder(db).build(session_id=sid, llm_config=config, request_guard=True)
    assert result.conversation_summary == "Condensed"

from __future__ import annotations

from copy import deepcopy
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from deeptutor.services.session.context_builder import ContextBuilder, _ContextSummaryAgent
from deeptutor.services.session.model_history import (
    complete_tool_results,
    normalize_model_turn,
    replay_history,
)
from deeptutor.services.session.provider_response_state import redact_private_message_metadata


def turn_record(text="tool evidence"):
    return {
        "version": 1,
        "system": "Standing tutor instructions",
        "tools": [
            {"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}
        ],
        "route": {"provider": "openai", "model": "gpt-test"},
        "messages": [
            {"role": "user", "content": "Question with prepared seed"},
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "private plan",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": '{ "key": "value" }'},
                    },
                ],
            },
            {"role": "tool", "tool_call_id": "call-1", "content": text},
            {"role": "assistant", "content": "Original answer"},
        ],
    }


def rows(record, start=1):
    return [
        {"id": start, "role": "user", "content": "Question"},
        {
            "id": start + 1,
            "role": "assistant",
            "content": "Displayed answer",
            "metadata": {"model_turn": record},
        },
    ]


def test_replay_preserves_exact_protocol_without_duplicating_the_display_rows():
    record = turn_record()
    source = rows(record)
    result = replay_history(source)
    assert result == record["messages"]
    result[-1]["content"] = "mutated by the next turn"
    assert record["messages"][-1]["content"] == "Original answer"
    redact_private_message_metadata(source)
    assert source[-1]["metadata"] == {}


def test_replay_preserves_all_runtime_snapshots_and_dialogue_in_order():
    first = turn_record()
    first["messages"].insert(
        0,
        {
            "role": "user",
            "content": "old runtime state",
            "_context_snapshot": "memory",
        },
    )
    second = turn_record()
    second["messages"].insert(
        0,
        {
            "role": "user",
            "content": "new runtime state",
            "_context_snapshot": "memory",
        },
    )
    original = rows(first) + rows(second, start=3)
    before = deepcopy(original)
    result = replay_history(original)
    assert result == first["messages"] + second["messages"]
    assert sum(m.get("content") == "Original answer" for m in result) == 2
    assert original == before


def test_legacy_mastery_suffix_is_removed_but_literal_user_quote_is_preserved():
    import json

    from deeptutor.services.session.model_history import _MASTERY_SNAPSHOT_NOTICE

    suffix = _MASTERY_SNAPSHOT_NOTICE + json.dumps({"path_id": "p", "map": {"name": "Course"}})
    record = turn_record()
    record["messages"][0]["content"] = "Question\n" + suffix
    source = rows(record)
    assert replay_history(source)[0]["content"] == "Question"
    source[0]["content"] = "Please explain this literal quotation:\n" + suffix
    assert replay_history(source)[0]["content"] == record["messages"][0]["content"]


def test_tagged_mastery_status_snapshot_replays_byte_for_byte():
    """Issue #2922: the legacy suffix cleanup must not blank a separate snapshot."""
    import json

    from deeptutor.services.session.model_history import _MASTERY_SNAPSHOT_NOTICE

    snapshot = {
        "role": "user",
        "content": _MASTERY_SNAPSHOT_NOTICE + json.dumps({"path_id": "p", "map": {}}),
        "_context_snapshot": "mastery_status_snapshot",
    }
    record = turn_record()
    record["messages"].insert(0, dict(snapshot))
    assert replay_history(rows(record))[0] == snapshot


def test_invalid_or_incomplete_protocol_uses_display_history():
    record = turn_record()
    record["messages"].pop(2)
    assert normalize_model_turn(record) is None
    assert replay_history(rows(record)) == [
        {"role": "user", "content": "Question"},
        {"role": "assistant", "content": "Displayed answer"},
    ]
    record["version"] = 99
    assert normalize_model_turn(record) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["Check this.", ""])
async def test_interrupted_turn_replays_inline_answer_from_saved_request(tmp_path, text):
    from deeptutor.services.session.answer_attachments import with_answers
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    card = {
        "type": "answer",
        "extracted_text": '{"question_id":"q1","question":"2 + 2?","answer":"4"}',
    }
    attachments = [card, {**card, "type": "file"}]
    store = SQLiteSessionStore(db_path=tmp_path / "history.db")
    sid = (await store.create_session())["id"]
    user_id = await store.add_message(
        sid,
        "user",
        text,
        attachments=attachments,
        metadata={"request_snapshot": {"attachments": attachments}},
    )
    leaf = await store.add_message(sid, "assistant", "Turn interrupted.", parent_message_id=user_id)

    saved = await store.get_messages_for_context(sid, leaf_message_id=leaf)
    before = deepcopy(saved)
    expected = with_answers(text, [{"question_id": "q1", "question": "2 + 2?", "answer": "4"}])
    assert replay_history(saved) == [
        {"role": "user", "content": expected},
        {"role": "assistant", "content": "Turn interrupted."},
    ]
    assert saved == before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid", [{"role": {}}, {"role": []}, {"tool_calls": {}}, {"tool_calls": ""}]
)
async def test_malformed_model_turn_falls_back_to_display_rows_after_restart(tmp_path, invalid):
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    path = tmp_path / "history.db"
    store = SQLiteSessionStore(db_path=path)
    sid = (await store.create_session())["id"]
    root = await store.add_message(sid, "user", "Question")
    record = turn_record()
    record["messages"][-1].update(invalid)
    leaf = await store.add_message(
        sid,
        "assistant",
        "Displayed answer",
        parent_message_id=root,
        metadata={"model_turn": record},
    )

    built = await ContextBuilder(SQLiteSessionStore(db_path=path)).build(
        session_id=sid,
        leaf_message_id=leaf,
        llm_config=SimpleNamespace(model="gpt-test", context_window=128000, max_tokens=4096),
    )
    assert built.model_history == [
        {"role": "user", "content": "Question"},
        {"role": "assistant", "content": "Displayed answer"},
    ]
    assert built.previous_model_turn is None


def test_interruption_closes_unfinished_calls_without_claiming_success():
    messages = turn_record()["messages"][:2]
    closed = complete_tool_results(messages)
    assert len(messages) == 2
    assert closed[-1]["tool_call_id"] == "call-1"
    assert "interrupted" in closed[-1]["content"]
    assert normalize_model_turn({"version": 1, "messages": closed}) is not None


def test_model_switch_keeps_tool_evidence_but_drops_provider_private_state():
    record = turn_record()
    record["messages"][1]["_provider_response_state"] = {
        "responses_output_items": [{"type": "reasoning", "id": "provider-only"}]
    }
    source = rows(record)
    same = replay_history(source, route=record["route"])
    switched = replay_history(source, route={"provider": "anthropic", "model": "claude-test"})
    assert same[1]["reasoning_content"] == "private plan"
    assert "reasoning_content" not in switched[1]
    assert "_provider_response_state" not in switched[1]
    assert switched[1]["tool_calls"] == same[1]["tool_calls"]
    assert switched[2]["content"] == "tool evidence"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("call_1|provider-item", "call_1"),
        ("call_1|fc_123", "call_1"),
        ("call_1|", "call_1"),
        ("call_1", "call_1"),
        ("", ""),
        (None, None),
        (42, 42),
    ],
)
def test_portable_tool_call_id_removes_only_the_provider_item_id(value, expected):
    from deeptutor.services.session.provider_response_state import portable_tool_call_id

    assert portable_tool_call_id(value) == expected


def test_same_route_replay_preserves_compound_tool_call_ids():
    record = turn_record()
    record["messages"][1]["tool_calls"][0]["id"] = "call_1|provider-item"
    record["messages"][2]["tool_call_id"] = "call_1|provider-item"
    source = rows(record)
    before = deepcopy(source)

    replayed = replay_history(source, route=record["route"])

    assert replayed[1]["tool_calls"][0]["id"] == "call_1|provider-item"
    assert replayed[2]["tool_call_id"] == "call_1|provider-item"
    assert source == before


@pytest.mark.parametrize(
    ("source_route", "target_route"),
    [
        (
            {"provider": "deepseek", "model": "deepseek-test"},
            {"provider": "openai", "model": "gpt-test"},
        ),
        (
            {"provider": "openai", "model": "gpt-test"},
            {"provider": "deepseek", "model": "deepseek-test"},
        ),
        (
            {"provider": "openai", "model": "gpt-test"},
            {"provider": "openai", "model": "gpt-other"},
        ),
        (
            {"provider": "openai", "model": "gpt-test"},
            {"provider": "anthropic", "model": "claude-test"},
        ),
    ],
)
def test_route_switch_replays_portable_paired_tool_call_ids(source_route, target_route):
    from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider
    from deeptutor.services.llm.provider_core.openai_responses.converters import convert_messages

    record = turn_record()
    record["route"] = source_route
    second_round = deepcopy(record["messages"][1:3])
    record["messages"][1]["tool_calls"][0]["id"] = "call_1|provider-item-1"
    record["messages"][2]["tool_call_id"] = "call_1|provider-item-1"
    second_round[0]["tool_calls"][0]["id"] = "call_2|fc_previous_2"
    second_round[1]["tool_call_id"] = "call_2|fc_previous_2"
    record["messages"][3:3] = second_round
    source = rows(record)
    before = deepcopy(source)

    replayed = replay_history(source, route=target_route)

    call_ids = [call["id"] for msg in replayed for call in msg.get("tool_calls", [])]
    result_ids = [msg["tool_call_id"] for msg in replayed if msg["role"] == "tool"]
    assert call_ids == result_ids == ["call_1", "call_2"]
    assert all("|" not in call_id for call_id in call_ids)
    assert normalize_model_turn({"version": 1, "messages": replayed}) is not None
    assert source == before

    _, response_items = convert_messages(replayed)
    response_calls = [item for item in response_items if item.get("type") == "function_call"]
    response_results = [
        item for item in response_items if item.get("type") == "function_call_output"
    ]
    assert [item["id"] for item in response_calls] == ["fc_1", "fc_3"]
    assert [item["call_id"] for item in response_calls] == ["call_1", "call_2"]
    assert [item["call_id"] for item in response_results] == ["call_1", "call_2"]

    provider = object.__new__(AnthropicProvider)
    _, anthropic_messages = provider._convert_messages(replayed)
    blocks = [
        block
        for msg in anthropic_messages
        if isinstance(msg["content"], list)
        for block in msg["content"]
    ]
    tool_uses = [block for block in blocks if block["type"] == "tool_use"]
    tool_results = [block for block in blocks if block["type"] == "tool_result"]
    assert [block["id"] for block in tool_uses] == ["call_1", "call_2"]
    assert [block["tool_use_id"] for block in tool_results] == ["call_1", "call_2"]
    assert all(re.fullmatch(r"[a-zA-Z0-9_-]+", block["id"]) for block in tool_uses)


def test_route_switch_keeps_parallel_responses_tool_call_item_ids_unique():
    from deeptutor.services.llm.provider_core.openai_responses.converters import convert_messages

    record = turn_record()
    first_call = record["messages"][1]["tool_calls"][0]
    first_call["id"] = "call_1|fc_previous_1"
    second_call = deepcopy(first_call)
    second_call["id"] = "call_2|fc_previous_2"
    record["messages"][1]["tool_calls"].append(second_call)
    record["messages"][2]["tool_call_id"] = first_call["id"]
    record["messages"].insert(
        3, {"role": "tool", "tool_call_id": second_call["id"], "content": "second evidence"}
    )

    replayed = replay_history(rows(record), route={"provider": "openai", "model": "gpt-other"})
    _, items = convert_messages(replayed)
    calls = [item for item in items if item.get("type") == "function_call"]
    results = [item for item in items if item.get("type") == "function_call_output"]

    assert [item["id"] for item in calls] == ["fc_1", "fc_1_1"]
    assert [item["call_id"] for item in calls] == ["call_1", "call_2"]
    assert [item["call_id"] for item in results] == ["call_1", "call_2"]


def test_image_and_resolved_user_reply_survive_the_private_history_projection():
    record = turn_record()
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,fixture"}}
    record["messages"][0]["content"] = [{"type": "text", "text": "Explain this"}, image]
    record["messages"][1]["tool_calls"][0]["function"]["name"] = "ask_user"
    record["messages"][2]["content"] = "The user answered: use a geometric proof."
    rebuilt = replay_history(rows(record))
    assert rebuilt[0]["content"][1] == image
    assert rebuilt[2]["tool_call_id"] == "call-1"
    assert "geometric proof" in rebuilt[2]["content"]


@pytest.mark.asyncio
async def test_compaction_preserves_whole_tool_turns_and_reuses_the_old_prefix():
    old = turn_record("evidence " * 1800)
    recent = turn_record("recent evidence")
    records = rows(old) + rows(recent, 3)
    store = MagicMock()
    store.get_session = AsyncMock(
        return_value={"compressed_summary": "", "summary_up_to_msg_id": 0}
    )
    store.get_messages_for_context = AsyncMock(return_value=records)
    store.update_summary = AsyncMock()
    builder = ContextBuilder(store)
    builder._summarize = AsyncMock(return_value=("Summary preserving the evidence", []))
    result = await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(
            model="gpt-test",
            max_tokens=512,
            context_window=4096,
        ),
    )
    request = builder._summarize.call_args.kwargs["replay_request"]
    assert request["messages"] == [
        {"role": "system", "content": recent["system"]},
        *old["messages"],
    ]
    assert request["tools"] == recent["tools"]
    store.update_summary.assert_awaited_once_with("s", "Summary preserving the evidence", 2)
    # The summary no longer occupies model_history[0]: the answer loop delivers
    # it as a trailing runtime snapshot, so the replayed history starts at the
    # oldest retained turn while the summary still reaches the model.
    assert result.model_history == recent["messages"]
    assert result.conversation_summary == "Summary preserving the evidence"
    assert result.conversation_history[-1]["content"] == "Displayed answer"


@pytest.mark.asyncio
async def test_summary_instruction_is_appended_after_original_messages_and_tools(monkeypatch):
    monkeypatch.setattr("deeptutor.agents.base_agent.get_agent_params", lambda _module: {})
    captured = {}

    async def stream(_self, **kwargs):
        captured.update(kwargs)
        yield "Summary"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    record = turn_record()
    request = {
        "messages": [{"role": "system", "content": record["system"]}, *record["messages"]],
        "tools": record["tools"],
    }
    original = deepcopy(request)
    await ContextBuilder(MagicMock())._summarize(
        session_id="s",
        language="en",
        source_text="fallback transcript",
        summary_budget=256,
        replay_request=request,
    )
    assert captured["messages"][:-1] == request["messages"]
    assert captured["messages"][-1]["role"] == "user"
    assert captured["tools"] == request["tools"]
    assert "tool_choice" not in captured
    assert request == original


@pytest.mark.asyncio
async def test_summary_replay_projects_duplicate_images_without_losing_provider_state(monkeypatch):
    captured = {}

    async def stream(_self, **kwargs):
        captured.update(kwargs)
        yield "Summary"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    record = turn_record()
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,YWJj"}}
    record["messages"][0]["content"] = [image]
    record["messages"][-1]["thinking_blocks"] = [
        {"type": "thinking", "thinking": "private thought", "signature": "signed"}
    ]
    request = {
        "messages": [
            {"role": "system", "content": record["system"]},
            *record["messages"],
            {"role": "user", "content": [deepcopy(image)]},
        ],
        "tools": record["tools"],
    }
    original = deepcopy(request)

    await ContextBuilder(MagicMock())._summarize(
        session_id="s",
        language="en",
        source_text="fallback transcript",
        summary_budget=256,
        replay_request=request,
    )

    messages = captured["messages"]
    assert messages[1]["content"][-1] == image
    assert all(part["type"] == "text" for part in messages[-2]["content"])
    assert "Repeated image" in messages[-2]["content"][0]["text"]
    assert messages[2:5] == record["messages"][1:]
    assert captured["tools"] == record["tools"]
    assert messages[-1]["role"] == "user"
    assert request == original


@pytest.mark.asyncio
async def test_budget_uses_the_replayed_route_and_preserves_stored_signed_state():
    record = turn_record()
    record["messages"][-1]["thinking_blocks"] = [
        {"type": "thinking", "thinking": "private thought " * 4000, "signature": "signed"}
    ]
    records = rows(record)
    before = deepcopy(records)
    store = MagicMock()
    store.get_session = AsyncMock(
        return_value={"compressed_summary": "", "summary_up_to_msg_id": 0}
    )
    store.get_messages_for_context = AsyncMock(return_value=records)
    store.update_summary = AsyncMock()
    builder = ContextBuilder(store)
    builder._summarize = AsyncMock(return_value=("Summary", []))

    switched = await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(binding="openai", model="other-model", context_window=16000),
    )

    builder._summarize.assert_not_awaited()
    assert switched.token_count < switched.budget
    assert "thinking_blocks" not in switched.model_history[-1]
    assert switched.model_history[2]["content"] == "tool evidence"

    await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(binding="openai", model="gpt-test", context_window=16000),
    )
    builder._summarize.assert_not_awaited()
    assert records == before


@pytest.mark.asyncio
async def test_branch_replay_and_public_export_are_isolated(tmp_path):
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    store = SQLiteSessionStore(db_path=tmp_path / "history.db")
    session = await store.create_session()
    sid = session["id"]
    root = await store.add_message(sid, "user", "Root")
    first = await store.add_message(
        sid,
        "assistant",
        "Branch A",
        parent_message_id=root,
        metadata={"model_turn": turn_record("A only")},
    )
    await store.add_message(
        sid,
        "assistant",
        "Branch B",
        parent_message_id=root,
        metadata={"model_turn": turn_record("B only")},
    )
    built = await ContextBuilder(store).build(
        session_id=sid,
        leaf_message_id=first,
        llm_config=SimpleNamespace(model="gpt-test", context_window=128000, max_tokens=4096),
    )
    tool_results = [m["content"] for m in built.model_history if m["role"] == "tool"]
    assert tool_results == ["A only"]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("<think>private scratchpad</think>", ""),
        (
            "<thinking>private scratchpad</thinking>\n# Summary\nRetained facts",
            "# Summary\nRetained facts",
        ),
        ("# Summary\nRetained facts", "# Summary\nRetained facts"),
    ],
)
def test_summary_sanitizer_does_not_restore_removed_reasoning(raw, expected):
    from deeptutor.services.session.context_builder import sanitize_summary

    assert sanitize_summary(raw) == expected


@pytest.mark.asyncio
async def test_recompaction_retains_prior_summary_when_history_replay_has_no_summary_row():
    records = (
        rows(turn_record("already condensed"))
        + rows(turn_record("evidence " * 1800), 3)
        + rows(turn_record("recent"), 5)
    )
    store = MagicMock()
    store.get_session = AsyncMock(
        return_value={"compressed_summary": "Earlier stable preference", "summary_up_to_msg_id": 2}
    )
    store.get_messages_for_context = AsyncMock(return_value=records)
    store.update_summary = AsyncMock()
    builder = ContextBuilder(store)
    builder._summarize = AsyncMock(return_value=("Updated summary", []))
    await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(model="gpt-test", max_tokens=512, context_window=4096),
    )
    request = builder._summarize.call_args.kwargs["replay_request"]
    assert request["messages"][-1]["content"] == "[Conversation summary]\nEarlier stable preference"
    assert all("_context_snapshot" not in message for message in request["messages"])
    assert "already condensed" not in str(request["messages"])


@pytest.mark.parametrize("representation", ["direct", "private", "content"])
def test_completed_turn_replay_drops_thinking_before_a_new_question(representation):
    from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider

    record = turn_record()
    # A completed stored turn may end with a tool result. The following user
    # question must not be confused with another tool-loop continuation.
    record["messages"].pop()
    thought = {"type": "thinking", "thinking": "old thought", "signature": "old-signature"}
    assistant = record["messages"][1]
    encrypted = {"type": "reasoning", "id": "r", "encrypted_content": "opaque"}
    assistant["_provider_response_state"] = {"responses_output_items": [encrypted]}
    if representation == "direct":
        assistant["thinking_blocks"] = [thought]
    elif representation == "private":
        assistant["_provider_response_state"]["thinking_blocks"] = [thought]
    else:
        assistant["content"] = [thought, {"type": "redacted_thinking", "data": "opaque"}]
    source = rows(record)
    before = deepcopy(source)
    history = replay_history(source)
    assert history[1]["_provider_response_state"] == {"responses_output_items": [encrypted]}
    provider = object.__new__(AnthropicProvider)
    _, converted = provider._convert_messages([*history, {"role": "user", "content": "next"}])
    assert all(
        block.get("type") not in {"thinking", "redacted_thinking"}
        for message in converted
        for block in message["content"]
        if isinstance(block, dict)
    )
    assert history[2]["content"] == "tool evidence"
    assert source == before

    # A live tool round bypasses durable replay, including internal user nudges.
    _, current = provider._convert_messages(
        [
            {"role": "user", "content": "current question"},
            {"role": "assistant", "content": "working", "thinking_blocks": [thought]},
            {"role": "user", "content": "finish the current turn"},
        ]
    )
    assert current[1]["content"][0] == thought


def test_legacy_display_history_drops_only_completed_thinking():
    thought = {"type": "thinking", "thinking": "old", "signature": "signature"}
    source = [
        {
            "role": "assistant",
            "content": "answer",
            "metadata": {
                "provider_response_state": {
                    "thinking_blocks": [thought],
                    "reasoning_content": "portable",
                }
            },
        }
    ]
    before = deepcopy(source)
    replayed = replay_history(source)
    assert replayed[0]["_provider_response_state"] == {"reasoning_content": "portable"}
    assert source == before


def test_plain_turn_is_copied_without_a_json_round_trip(monkeypatch):
    # Stored turns hold the whole request of a long session and are grouped
    # several times per build; re-encoding them starved the event loop.
    from deeptutor.services.session import model_history

    def fail(*_args, **_kwargs):
        raise AssertionError("plain JSON turns must not be re-encoded")

    monkeypatch.setattr(model_history.json, "dumps", fail)
    record = turn_record("x" * 100_000)
    normalized = normalize_model_turn(record)
    assert normalized is not None
    assert normalized["messages"][2]["content"] == "x" * 100_000
    normalized["messages"][1]["tool_calls"][0]["function"]["name"] = "changed"
    normalized["tools"][0]["function"]["parameters"]["type"] = "changed"
    assert record == turn_record("x" * 100_000)


def test_non_plain_json_turn_keeps_round_trip_semantics():
    nan = turn_record()
    nan["tools"][0]["function"]["parameters"]["default"] = float("nan")
    assert normalize_model_turn(nan) is None
    opaque = turn_record()
    opaque["route"]["extra"] = object()
    assert normalize_model_turn(opaque) is None
    cyclic = turn_record()
    cyclic["tools"][0]["function"]["parameters"]["self"] = cyclic["tools"]
    assert normalize_model_turn(cyclic) is None
    tupled = turn_record()
    tupled["tools"][0]["function"]["parameters"]["required"] = ("key",)
    assert normalize_model_turn(tupled)["tools"][0]["function"]["parameters"]["required"] == ["key"]

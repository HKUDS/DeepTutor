"""Single oversized exchanges degrade in memory; un-fittable ones fail safely."""

from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from deeptutor.core.stream import StreamEventType
from deeptutor.services.session.context_builder import (
    IMAGE_CONTEXT_TOKEN_ESTIMATE,
    MAX_HISTORY_PLAN_TOKENS,
    ContextBuilder,
    HistoryBudgetExceeded,
)
from deeptutor.services.session.model_history import _is_complete_model_turn
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from tests.services.session.test_model_history import turn_record


def _inline_image_block(tag: str = "img") -> dict:
    return {
        "type": "image_url",
        "image_url": {"url": f"data:image/png;base64,iVBORw0KGgo={tag}"},
    }


def _unelidable_recorded_turn(image_count: int = 1) -> dict:
    content = [{"type": "text", "text": "Inspect these attachments"}]
    for idx in range(image_count):
        content.append(_inline_image_block(f"unique-{idx}"))
    return {
        "version": 1,
        "system": "Standing tutor instructions",
        "route": {"provider": "openai", "model": "gpt-test"},
        "messages": [
            {"role": "user", "content": content},
            {"role": "assistant", "content": "Image analysis answer"},
        ],
    }


def _unelidable_provider_state(token_hint: int = 2000) -> dict:
    return {
        "responses_output_items": [
            {
                "type": "reasoning",
                "id": "rs_1",
                "encrypted_content": "sig_" + ("x" * (token_hint * 4)),
            }
        ]
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("summarizes", [False, True])
@pytest.mark.parametrize("recorded", [False, True])
@pytest.mark.parametrize("prior_summary", [False, True])
async def test_unelidable_oversized_last_exchange_is_rejected_without_changing_durable_history(
    tmp_path, monkeypatch, summarizes, recorded, prior_summary
):
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    store = SQLiteSessionStore(tmp_path / "history.db")
    sid = (await store.create_session())["id"]
    for role, content in [
        ("user", "Earlier question"),
        ("assistant", "Earlier answer"),
        ("user", "Latest question"),
    ]:
        await store.add_message(sid, role, content)
    metadata = (
        {"model_turn": _unelidable_recorded_turn(image_count=1)}
        if recorded
        else {"provider_response_state": _unelidable_provider_state(2000)}
    )
    await store.add_message(sid, "assistant", "Display answer", metadata=metadata)
    before = deepcopy(await store.get_messages_for_context(sid))
    watermark = before[1]["id"] if prior_summary else 0
    if prior_summary:
        await store.update_summary(sid, "Previous valid summary", watermark)
    builder = ContextBuilder(store)
    monkeypatch.setattr(builder, "_history_budget", lambda config: 1024)
    summary = (
        AsyncMock(return_value=("Small successful summary", []))
        if summarizes
        else AsyncMock(side_effect=ValueError("synthetic failure"))
    )
    config = SimpleNamespace(
        model="gpt-test", binding="openai", context_window=1048576, max_tokens=4096
    )
    with patch.object(builder, "_summarize", summary):
        with pytest.raises(ValueError, match="history.*budget") as raised:
            await builder.build(session_id=sid, llm_config=config)
    assert raised.value.error_code == "history_budget_exceeded"
    assert raised.value.retryable is False
    assert raised.value.token_count > raised.value.budget == 1024
    assert await store.get_messages_for_context(sid) == before
    state = await store.get_session(sid)
    assert (state.get("summary_up_to_msg_id") or 0) < before[-1]["id"]
    if not summarizes:
        assert (state.get("summary_up_to_msg_id") or 0) == watermark


@pytest.mark.asyncio
async def test_whole_small_tool_exchange_remains_replayable(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    store = SQLiteSessionStore(tmp_path / "history.db")
    sid = (await store.create_session())["id"]
    await store.add_message(sid, "user", "Question")
    record = turn_record("Short evidence")
    await store.add_message(sid, "assistant", "Display answer", metadata={"model_turn": record})
    config = SimpleNamespace(
        model="gpt-test", binding="openai", context_window=1048576, max_tokens=4096
    )
    result = await ContextBuilder(store).build(session_id=sid, llm_config=config)
    assert result.token_count <= result.budget
    assert result.model_history == record["messages"]
    assert result.events == []


@pytest.mark.asyncio
async def test_large_window_does_not_bypass_the_real_history_plan(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    store = SQLiteSessionStore(tmp_path / "history.db")
    sid = (await store.create_session())["id"]
    await store.add_message(sid, "user", "Previous question")
    await store.add_message(sid, "assistant", "alpha " * 150000)
    before = deepcopy(await store.get_messages_for_context(sid))
    builder = ContextBuilder(store)
    config = SimpleNamespace(
        model="gpt-test", binding="openai", context_window=1048576, max_tokens=4096
    )
    with patch.object(builder, "_summarize", AsyncMock(side_effect=ValueError("fixture"))):
        result = await builder.build(session_id=sid, llm_config=config)
    assert result.budget == MAX_HISTORY_PLAN_TOKENS
    assert result.token_count <= MAX_HISTORY_PLAN_TOKENS
    assert "tokens elided from history to fit the context window" in result.context_text
    assert any(
        ev.type == StreamEventType.PROGRESS and ev.stage == "compact_history"
        for ev in result.events
    )
    assert await store.get_messages_for_context(sid) == before


@pytest.mark.asyncio
async def test_large_window_still_rejects_unelidable_plan_overflow(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    store = SQLiteSessionStore(tmp_path / "history.db")
    sid = (await store.create_session())["id"]
    await store.add_message(sid, "user", "Previous question")
    images_needed = (MAX_HISTORY_PLAN_TOKENS // IMAGE_CONTEXT_TOKEN_ESTIMATE) + 2
    record = _unelidable_recorded_turn(image_count=images_needed)
    await store.add_message(sid, "assistant", "Display answer", metadata={"model_turn": record})
    builder = ContextBuilder(store)
    config = SimpleNamespace(
        model="gpt-test", binding="openai", context_window=1048576, max_tokens=4096
    )
    with patch.object(builder, "_summarize", AsyncMock(side_effect=ValueError("fixture"))):
        with pytest.raises(HistoryBudgetExceeded) as raised:
            await builder.build(session_id=sid, llm_config=config)
    assert raised.value.budget == MAX_HISTORY_PLAN_TOKENS
    assert raised.value.token_count > MAX_HISTORY_PLAN_TOKENS
    assert "Inspect these attachments" not in str(raised.value)


@pytest.mark.asyncio
async def test_stage1_drops_reasoning_content_before_touching_tool_args_or_text(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    store = SQLiteSessionStore(tmp_path / "history.db")
    sid = (await store.create_session())["id"]
    await store.add_message(sid, "user", "Explain eigenvalues")
    provider_state = {"responses_output_items": [{"type": "reasoning", "id": "rs_keep"}]}
    record = {
        "version": 1,
        "system": "Standing tutor instructions",
        "route": {"provider": "openai", "model": "gpt-test"},
        "messages": [
            {"role": "user", "content": "Explain eigenvalues"},
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "thought " * 2500,
                "_provider_response_state": provider_state,
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": '{"topic": "eigenvalues"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call-1", "content": "Compact tool result"},
            {"role": "assistant", "content": "Clear lecture on eigenvalues."},
        ],
    }
    await store.add_message(sid, "assistant", "Display answer", metadata={"model_turn": record})
    before = deepcopy(await store.get_messages_for_context(sid))

    builder = ContextBuilder(store)
    monkeypatch.setattr(builder, "_history_budget", lambda config: 1024)
    config = SimpleNamespace(
        model="gpt-test", binding="openai", context_window=65536, max_tokens=4096
    )
    emitted = []

    async def capture(event):
        emitted.append(event)

    with patch.object(builder, "_summarize", AsyncMock(side_effect=ValueError("fixture"))):
        result = await builder.build(session_id=sid, llm_config=config, on_event=capture)

    assert result.token_count <= 1024
    assert _is_complete_model_turn({"version": 1, "messages": result.model_history})
    assistant_tool_msg = result.model_history[1]
    assert "reasoning_content" not in assistant_tool_msg
    assert assistant_tool_msg["_provider_response_state"] == provider_state
    assert (
        assistant_tool_msg["tool_calls"][0]["function"]["arguments"] == '{"topic": "eigenvalues"}'
    )
    assert result.model_history[-1]["content"] == "Clear lecture on eigenvalues."
    progress_events = [
        ev
        for ev in emitted
        if ev.type == StreamEventType.PROGRESS and ev.stage == "compact_history"
    ]
    assert len(progress_events) == 1
    assert progress_events[0].metadata["stages"] == ["drop_reasoning"]
    assert await store.get_messages_for_context(sid) == before


@pytest.mark.asyncio
async def test_stage2_elides_tool_arguments_with_valid_json_and_preserves_lecture(
    tmp_path, monkeypatch
):
    """Reproduce #2909: custom relay model (65536 default window -> 22937 plan) with 9 exec calls."""
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    store = SQLiteSessionStore(tmp_path / "history.db")
    sid = (await store.create_session())["id"]
    await store.add_message(sid, "user", "Build a complete simulation")

    provider_state = {"responses_output_items": [{"type": "reasoning", "id": "rs_sig"}]}
    messages = [{"role": "user", "content": "Build a complete simulation"}]
    for idx in range(9):
        call_id = f"call-{idx}"
        big_script = f"print({idx})\n" + ("x = x + 1  # simulation step\n" * 450)
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "step reasoning " * 300,
                "_provider_response_state": deepcopy(provider_state),
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": "exec",
                            "arguments": json.dumps({"script": big_script}),
                        },
                    }
                ],
            }
        )
        messages.append({"role": "tool", "tool_call_id": call_id, "content": f"ok {idx}"})
    lecture = "Final lecture paragraph. " * 250
    messages.append({"role": "assistant", "content": lecture})

    record = {
        "version": 1,
        "system": "Standing tutor instructions",
        "route": {"provider": "custom", "model": "vendor/deepseek-4.1-flash"},
        "messages": messages,
    }
    await store.add_message(sid, "assistant", lecture, metadata={"model_turn": record})
    before = deepcopy(await store.get_messages_for_context(sid))

    builder = ContextBuilder(store)
    config = SimpleNamespace(
        model="vendor/deepseek-4.1-flash",
        binding="custom",
        context_window=None,
        max_tokens=4096,
    )
    with patch.object(builder, "_summarize", AsyncMock(side_effect=ValueError("fixture"))):
        result = await builder.build(session_id=sid, llm_config=config)

    assert result.budget == 22937
    assert result.token_count <= result.budget
    assert _is_complete_model_turn({"version": 1, "messages": result.model_history})
    assert result.model_history[-1]["content"] == lecture
    tool_calls_seen = 0
    for msg in result.model_history:
        assert "reasoning_content" not in msg
        for call in msg.get("tool_calls") or []:
            tool_calls_seen += 1
            parsed = json.loads(call["function"]["arguments"])
            assert isinstance(parsed, dict)
            assert call["id"].startswith("call-")
            assert call["type"] == "function"
            assert call["function"]["name"] == "exec"
        if msg.get("tool_calls"):
            assert msg["_provider_response_state"] == provider_state
    assert tool_calls_seen == 9
    progress = [
        ev
        for ev in result.events
        if ev.type == StreamEventType.PROGRESS and ev.stage == "compact_history"
    ]
    assert len(progress) == 1
    assert progress[0].metadata["stages"] == ["drop_reasoning", "elide_tool_arguments"]
    assert await store.get_messages_for_context(sid) == before


@pytest.mark.asyncio
async def test_stage3_middle_elides_largest_text_while_preserving_images_and_cjk(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DEEPTUTOR_CHAT_ENGINE", "python")
    store = SQLiteSessionStore(tmp_path / "history.db")
    sid = (await store.create_session())["id"]
    await store.add_message(sid, "user", "Analyze the diagram")

    image_block = _inline_image_block("diagram")
    provider_state = {"responses_output_items": [{"type": "reasoning", "id": "rs_img"}]}
    large_cjk_tool = (
        "开始解析图像内容。" + ("这是一个很长的工具输出段落用于测试中文截断。" * 400) + "结束标记。"
    )
    record = {
        "version": 1,
        "system": "Standing tutor instructions",
        "route": {"provider": "openai", "model": "gpt-test"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Please inspect this diagram"},
                    deepcopy(image_block),
                ],
            },
            {
                "role": "assistant",
                "content": "",
                "_provider_response_state": provider_state,
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "read_source", "arguments": '{"page": 1}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call-1", "content": large_cjk_tool},
            {"role": "assistant", "content": "Summary of the diagram."},
        ],
    }
    await store.add_message(
        sid, "assistant", "Summary of the diagram.", metadata={"model_turn": record}
    )
    before = deepcopy(await store.get_messages_for_context(sid))

    builder = ContextBuilder(store)
    monkeypatch.setattr(builder, "_history_budget", lambda config: 5500)
    config = SimpleNamespace(
        model="gpt-test", binding="openai", context_window=65536, max_tokens=4096
    )
    with patch.object(builder, "_summarize", AsyncMock(side_effect=ValueError("fixture"))):
        result = await builder.build(session_id=sid, llm_config=config)

    assert result.token_count <= 5500
    assert _is_complete_model_turn({"version": 1, "messages": result.model_history})
    # Image block and provider response state are untouched.
    assert result.model_history[0]["content"][1] == image_block
    assert result.model_history[1]["_provider_response_state"] == provider_state
    # Tool output was middle-elided cleanly without U+FFFD replacement chars.
    tool_text = result.model_history[2]["content"]
    assert "tokens elided from history to fit the context window" in tool_text
    assert "\ufffd" not in tool_text
    assert tool_text.startswith("开始解析图像内容")
    assert tool_text.endswith("结束标记。")
    # Shorter final assistant reply was left intact.
    assert result.model_history[3]["content"] == "Summary of the diagram."
    assert await store.get_messages_for_context(sid) == before

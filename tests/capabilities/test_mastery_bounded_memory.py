"""No model/network calls: actual history projection and memory failure seams."""

from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from deeptutor.capabilities.mastery.history import project_mastery_replay
from deeptutor.capabilities.mastery.memory import MasteryContextBuilder
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.session.context_builder import (
    ContextBuilder,
    _ContextSummaryAgent,
    count_tokens,
)
from deeptutor.services.session.model_history import normalize_model_turn
from deeptutor.services.session.scope import StoreScope


@pytest.fixture(autouse=True)
def isolated_agent_settings(monkeypatch):
    # The provider is stubbed below; no installation-local settings are needed.
    monkeypatch.setattr("deeptutor.agents.base_agent.get_agent_params", lambda _module: {})


@pytest.fixture(autouse=True)
def agent_settings_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "deeptutor.services.config.loader.get_runtime_settings_dir", lambda _root: tmp_path
    )
    return tmp_path


def set_response_budget(settings_dir, max_tokens):
    (settings_dir / "agents.yaml").write_text(
        f"capabilities:\n  chat:\n    responding:\n      max_tokens: {max_tokens}\n",
        encoding="utf-8",
    )


@pytest.fixture(autouse=True)
def fresh_memory_backoff():
    from deeptutor.capabilities.mastery import memory as memory_module

    memory_module._truncation_retries.clear()
    memory_module._truncation_backoff.clear()
    memory_module._invalid_response_backoff.clear()
    yield
    memory_module._truncation_retries.clear()
    memory_module._truncation_backoff.clear()
    memory_module._invalid_response_backoff.clear()


def records(n=8, padding=2000):
    result = []
    for i in range(n):
        call_id = f"call-{i}"
        messages = [
            {"role": "user", "content": f"I confuse A with B; example {i} failed."},
            {
                "role": "assistant",
                "content": "We tried a different explanation.",
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": "mastery_grade", "arguments": '{"verdict":"partial"}'},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps({"verdict": "partial", "reason": f"distinct-{i} " * padding}),
            },
            {"role": "assistant", "content": "This remains uncertain."},
        ]
        result.extend(
            [
                {"id": 2 * i + 1, "role": "user", "content": messages[0]["content"]},
                {
                    "id": 2 * i + 2,
                    "role": "assistant",
                    "content": "This remains uncertain.",
                    "metadata": {
                        "model_turn": {
                            "version": 1,
                            "messages": messages,
                            "system": "Huge tutor instructions " * 500,
                            "tools": [{"type": "function", "function": {"name": "mastery_grade"}}],
                        }
                    },
                },
            ]
        )
    return result


def store_for(rows, summary="", watermark=0):
    store = MagicMock()
    store.store_scope = StoreScope("test", "memory-store", "learner")
    store.get_session = AsyncMock(
        return_value={"compressed_summary": summary, "summary_up_to_msg_id": watermark}
    )
    store.get_messages_for_context = AsyncMock(return_value=rows)
    store.update_summary = AsyncMock()
    return store


def memory(ids):
    return json.dumps(
        {
            "version": 1,
            "covered_archive_ids": ids,
            "learner_state": [
                {"note": "A versus B remains uncertain; explanation failed.", "archive_ids": ids}
            ],
            "preferences": [],
            "open_items": [],
            "teaching_history": [],
            "source_anchors": [],
        }
    )


def test_runtime_replacements_do_not_consume_learning_history_or_mutate_archive():
    messages = [
        {"role": "user", "content": "literal snapshot quotation"},
        {
            "role": "user",
            "content": "old runtime " * 1000,
            "_context_snapshot": "mastery_status_snapshot",
        },
        {"role": "assistant", "content": "You struggled with A."},
    ]
    original = deepcopy(messages)
    projected = project_mastery_replay(messages)
    assert projected == [messages[0], messages[2]]
    assert messages == original


@pytest.mark.asyncio
async def test_large_window_does_not_postpone_tutoring_compaction_and_recent_pairs_stay_full():
    rows = records()
    original = deepcopy(rows)
    store = store_for(rows)
    builder = MasteryContextBuilder(store)
    builder._summarize = AsyncMock(return_value=(memory(["hs-tutor-2"]), []))
    config = SimpleNamespace(model="gpt-6.1-sol", context_window=272000, max_tokens=8192)
    assert ContextBuilder(store)._history_budget(config) > 80000
    built = await builder.build(session_id="s", llm_config=config, language="hu")
    builder._summarize.assert_awaited_once()
    store.update_summary.assert_awaited_once()
    assert built.budget <= 20000
    assert rows[-1]["metadata"]["model_turn"]["messages"] == built.model_history[-4:]
    assert rows == original
    assert "I confuse A with B" in built.history_sources["hs-tutor-2"]
    assert "partial" in built.history_sources["hs-tutor-2"]
    assert "Huge tutor instructions" not in built.history_sources["hs-tutor-2"]


@pytest.mark.asyncio
async def test_summary_failure_bounds_inline_history_preserves_exact_recall_and_watermark(caplog):
    rows = records()
    store = store_for(rows)
    builder = MasteryContextBuilder(store)
    builder._summarize = AsyncMock(side_effect=ValueError("invalid memory"))
    built = await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(model="gpt-6.1-sol", context_window=272000, max_tokens=8192),
    )
    store.update_summary.assert_not_awaited()
    assert "invalid memory" not in caplog.text
    assert built.token_count <= built.budget
    assert all(f"example {i} failed" in json.dumps(built.history_sources) for i in range(8))
    assert "example 7 failed" in json.dumps(built.model_history)


@pytest.mark.asyncio
async def test_short_session_needs_no_extra_model_call_and_recall_stays_on_selected_branch():
    rows = records(1, 1)
    store = store_for(rows, summary="other branch", watermark=900)
    builder = MasteryContextBuilder(store)
    builder._summarize = AsyncMock()
    built = await builder.build(
        session_id="s",
        leaf_message_id=2,
        llm_config=SimpleNamespace(model="gpt-6.1-sol", context_window=272000, max_tokens=8192),
    )
    builder._summarize.assert_not_awaited()
    assert "other branch" not in json.dumps(built.model_history)
    assert set(built.history_sources) == {"hs-tutor-2"}
    assert all(
        call.kwargs["leaf_message_id"] == 2
        for call in store.get_messages_for_context.call_args_list
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["not JSON", memory(["hs-tutor-999"]), memory([])])
async def test_invalid_or_incomplete_memory_is_rejected(monkeypatch, invalid):
    async def stream(_self, **kwargs):
        yield invalid

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    builder = MasteryContextBuilder(store_for(records(1, 1)))
    with pytest.raises(ValueError):
        await builder._summarize(
            session_id="s",
            language="hu",
            source_text="original",
            summary_budget=4096,
            replay_request={"rows": records(1, 1), "messages": [], "tools": []},
        )


@pytest.mark.asyncio
async def test_memory_call_is_task_scoped_preserves_language_and_exact_archive_anchors(monkeypatch):
    captured = {}

    async def stream(_self, **kwargs):
        captured.update(kwargs)
        yield memory(["hs-tutor-2"])

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    builder = MasteryContextBuilder(store_for(records(1, 1)))
    text, _ = await builder._summarize(
        session_id="s",
        language="fr",
        source_text="original",
        summary_budget=4096,
        replay_request={"rows": records(1, 1), "messages": [], "tools": []},
    )
    assert json.loads(text)["learner_state"]
    assert "I confuse A with B" in captured["user_prompt"]
    assert "partial" in captured["user_prompt"]
    assert "hs-tutor-2" in captured["user_prompt"]
    assert "Français" in captured["system_prompt"]
    assert "tools" not in captured and "messages" not in captured
    assert "Huge tutor instructions" not in captured["user_prompt"]


@pytest.mark.asyncio
@pytest.mark.parametrize("indent", [None, 2])
async def test_complete_json_near_budget_is_not_cut_as_an_incomplete_sentence(monkeypatch, indent):
    data = json.loads(memory(["hs-tutor-2"]))
    data["learner_state"][0]["note"] = "membrán " * 1300
    response = json.dumps(data, ensure_ascii=False, indent=indent)
    budget = count_tokens(response) + 20
    assert count_tokens(response) >= int(budget * 0.95)

    async def stream(_self, **kwargs):
        if "outcome" in kwargs:
            kwargs["outcome"].finish_reason = "stop"
        yield response

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    builder = MasteryContextBuilder(store_for(records(1, 1)))
    text, _ = await builder._summarize(
        session_id="s",
        language="hu",
        source_text="original",
        summary_budget=budget,
        replay_request={"rows": records(1, 1)},
    )
    assert json.loads(text) == data


@pytest.mark.asyncio
async def test_provider_truncated_memory_never_advances_watermark_even_if_json_parses(monkeypatch):
    from deeptutor.capabilities.mastery.memory import archive_id
    from deeptutor.services.session.model_history import history_groups

    async def stream(_self, **kwargs):
        kwargs["outcome"].finish_reason = "max_tokens"
        yield memory([archive_id(g) for g in history_groups(builder._summary_rows)])

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    store = store_for(records())
    builder = MasteryContextBuilder(store)
    result = await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(model="gpt-6.1-sol", context_window=272000, max_tokens=8192),
    )
    store.update_summary.assert_not_awaited()
    assert result.token_count <= result.budget
    assert "example 0 failed" in json.dumps(result.history_sources)


@pytest.mark.asyncio
async def test_complete_memory_still_has_a_hard_retained_size_limit(monkeypatch):
    data = json.loads(memory(["hs-tutor-2"]))
    data["learner_state"][0]["note"] = "membrán " * 5000

    async def stream(_self, **kwargs):
        kwargs["outcome"].finish_reason = "stop"
        yield json.dumps(data, ensure_ascii=False)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    builder = MasteryContextBuilder(store_for(records(1, 1)))
    with pytest.raises(ValueError, match="exceeded its retained budget"):
        await builder._summarize(
            session_id="s",
            language="hu",
            source_text="original",
            summary_budget=4096,
            replay_request={"rows": records(1, 1)},
        )


def test_native_manifest_is_not_duplicated_but_deferred_discovery_and_kb_note_survive():
    from deeptutor.capabilities.mastery.pipeline import MasteryPromptAssembler
    from deeptutor.core.context import UnifiedContext

    assembler = MasteryPromptAssembler(prompts={}, language="hu")
    kwargs = dict(
        context=UnifiedContext(),
        tool_manifest="duplicate complete tool descriptions",
        deferred_tools_manifest="Deferred catalog retained",
        kb_note="KB scope retained",
    )
    assembler.native_tool_schemas = True
    blocks = assembler.blocks(**kwargs)
    assert not any(b.name == "tools" for b in blocks)
    assert any(b.content == "Deferred catalog retained" for b in blocks)
    assert any(b.content == "KB scope retained" for b in blocks)
    assembler.native_tool_schemas = False
    assert any(b.name == "tools" for b in assembler.blocks(**kwargs))


def test_turn_factory_uses_tutoring_memory_only_for_tutoring():
    from deeptutor.services.session.turns.context_assembler import TurnContextAssembler

    assembler = TurnContextAssembler()
    assembler.store = MagicMock()
    assert type(assembler._create_context_builder()) is ContextBuilder
    assert isinstance(assembler._create_context_builder(tutoring=True), MasteryContextBuilder)


@pytest.mark.asyncio
async def test_actual_store_recall_does_not_expose_sibling_branch(tmp_path):
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore
    from deeptutor.tools.builtin import ReadSourceTool

    store = SQLiteSessionStore(db_path=tmp_path / "history.db")
    session = await store.create_session()
    sid = session["id"]
    root = await store.add_message(sid, "user", "Root")
    first = await store.add_message(sid, "assistant", "Branch A", parent_message_id=root)
    other = await store.add_message(sid, "assistant", "Branch B private", parent_message_id=root)
    result = await MasteryContextBuilder(store).build(
        session_id=sid,
        leaf_message_id=first,
        llm_config=SimpleNamespace(model="gpt-test", context_window=128000, max_tokens=4096),
    )
    tool = ReadSourceTool()
    read = await tool.execute(source_index=result.history_sources, source_id=f"hs-tutor-{first}")
    assert read.success and "Branch A" in read.content and "Branch B private" not in read.content
    forbidden = await tool.execute(
        source_index=result.history_sources, source_id=f"hs-tutor-{other}"
    )
    assert not forbidden.success


@pytest.mark.asyncio
async def test_one_oversized_exchange_uses_exact_recall_without_cutting_tool_pairs():
    rows = records(n=1, padding=40000)
    original = deepcopy(rows)
    store = store_for(rows)
    builder = MasteryContextBuilder(store)
    builder._summarize = AsyncMock(return_value=("", []))
    result = await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(model="gpt-6.1-sol", context_window=272000, max_tokens=8192),
    )
    builder._summarize.assert_not_awaited()
    store.update_summary.assert_not_awaited()
    assert result.token_count <= result.budget
    assert "hs-tutor-2" in json.dumps(result.model_history)
    assert "distinct-0 " * 40000 in result.history_sources["hs-tutor-2"]
    assert not any(
        message.get("tool_calls") or message.get("role") == "tool"
        for message in result.model_history
    )
    assert rows == original


@pytest.mark.asyncio
async def test_trailing_memory_snapshot_counts_toward_tutoring_budget():
    from deeptutor.services.session.context_builder import _count_model_context_tokens
    from deeptutor.services.session.model_history import summary_snapshot

    rows = records(n=2, padding=1)
    summary = memory(["hs-tutor-2"])
    builder = MasteryContextBuilder(store_for(rows, summary=summary, watermark=2))
    result = await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(model="gpt-6.1-sol", context_window=272000, max_tokens=8192),
    )
    assert result.conversation_summary == summary
    assert summary not in json.dumps(result.model_history)
    expected = _count_model_context_tokens(result.model_history) + _count_model_context_tokens(
        summary_snapshot(summary)
    )
    assert result.token_count == expected
    assert builder._model_tokens([], summary) == _count_model_context_tokens(
        []
    ) + _count_model_context_tokens(summary_snapshot(summary))


@pytest.mark.asyncio
@pytest.mark.parametrize("configured_limit, saved", [(8192, True), (3000, False)])
async def test_reasoning_allowance_does_not_replace_the_retained_memory_budget(
    monkeypatch, agent_settings_dir, configured_limit, saved
):
    """A 4k combined reasoning/output cap repeatedly cut off live JSON memory."""
    from deeptutor.capabilities.mastery.memory import archive_id
    from deeptutor.services.session.model_history import history_groups

    async def stream(_self, **kwargs):
        kwargs["outcome"].finish_reason = "stop" if kwargs["max_tokens"] >= 5000 else "max_tokens"
        assert kwargs["max_tokens"] <= configured_limit
        yield memory([archive_id(g) for g in history_groups(builder._summary_rows)])

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    set_response_budget(agent_settings_dir, configured_limit)
    store = store_for(records())
    builder = MasteryContextBuilder(store)
    result = await builder.build(
        session_id="s",
        llm_config=SimpleNamespace(
            model="reasoning-model", context_window=272000, max_tokens=configured_limit
        ),
    )
    assert store.update_summary.await_count == int(saved)
    assert result.token_count <= 20000
    assert "example 0 failed" in json.dumps(result.history_sources)


def _truncating_stream(monkeypatch, calls, *, truncate=lambda kwargs: True):
    from deeptutor.capabilities.mastery.memory import archive_id
    from deeptutor.services.session.model_history import history_groups

    async def stream(_self, **kwargs):
        calls.append(kwargs["max_tokens"])
        kwargs["outcome"].finish_reason = "max_tokens" if truncate(kwargs) else "stop"
        yield memory([archive_id(g) for g in history_groups(builder_rows[0]._summary_rows)])

    builder_rows = []
    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    return builder_rows


async def _build(builder_rows, store, *, model="reasoning-model"):
    builder = MasteryContextBuilder(store)
    builder_rows[:] = [builder]
    return await builder.build(
        session_id="s",
        llm_config=LLMConfig(model=model, api_key="sk-test", context_window=272000),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("configured_limit", "request_limit", "prompt_target"),
    [
        (1, 256, 204),
        (0, 256, 204),
        (-10, 256, 204),
        (384.75, 384, 307),
        ("invalid", 8000, 4915),
        (".inf", 8000, 4915),
        (4000, 4000, 3200),
        (8000, 8000, 4915),
        (16000, 16000, 4915),
        (32000, 16384, 4915),
    ],
)
async def test_memory_request_budget_tracks_the_configured_limit(
    monkeypatch, agent_settings_dir, configured_limit, request_limit, prompt_target
):
    calls = []

    def truncate(request):
        assert f"under {prompt_target} tokens." in request["user_prompt"]
        return False

    holder = _truncating_stream(monkeypatch, calls, truncate=truncate)
    store = store_for(records())

    set_response_budget(agent_settings_dir, configured_limit)
    await _build(holder, store)

    assert calls == [request_limit]
    store.update_summary.assert_awaited_once()


@pytest.mark.asyncio
async def test_truncation_retries_a_smaller_prefix_without_skipping_exchanges(monkeypatch):
    from deeptutor.capabilities.mastery.memory import archive_id
    from deeptutor.services.session.model_history import history_groups

    holder, attempted = [], []

    async def stream(_self, **kwargs):
        ids = [archive_id(g) for g in history_groups(holder[0]._summary_rows)]
        attempted.append(ids)
        kwargs["outcome"].finish_reason = "length" if len(ids) > 1 else "stop"
        yield memory(ids)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    rows = records(n=26)
    prior = memory(["hs-tutor-40"])
    store = store_for(rows, summary=prior, watermark=40)

    await _build(holder, store)
    store.update_summary.assert_not_awaited()
    result = await _build(holder, store)

    assert attempted == [["hs-tutor-42", "hs-tutor-44", "hs-tutor-46"], ["hs-tutor-42"]]
    store.update_summary.assert_awaited_once()
    _, saved, mark = store.update_summary.await_args.args
    assert mark == 42 and json.loads(saved)["covered_archive_ids"] == ["hs-tutor-42"]
    assert "example 21 failed" in result.history_sources["hs-tutor-44"]
    assert result.token_count <= result.budget

    store.get_session.return_value = {"compressed_summary": saved, "summary_up_to_msg_id": mark}
    await _build(holder, store)
    assert attempted[-1] == ["hs-tutor-44"]
    assert store.update_summary.await_args.args[2] == 44


@pytest.mark.asyncio
async def test_invalid_memory_can_cool_down_after_a_truncated_batch_shrinks(monkeypatch):
    from deeptutor.services.session.model_history import history_groups

    holder, batch_sizes = [], []

    async def stream(_self, **kwargs):
        batch_sizes.append(len(history_groups(holder[0]._summary_rows)))
        kwargs["outcome"].finish_reason = "length" if len(batch_sizes) == 2 else "stop"
        yield "not json"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    store = store_for(records(n=26), summary=memory(["hs-tutor-40"]), watermark=40)
    for _ in range(5):
        result = await _build(holder, store)
        assert result.token_count <= result.budget

    # One invalid response to the original batch allows a second call, which
    # truncates. The smaller batch then gets its own two invalid responses.
    assert batch_sizes == [3, 3, 1, 1]
    store.update_summary.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_truncated_memory_is_not_retried_on_every_turn(monkeypatch):
    """A single exchange cannot be reduced further."""
    calls = []
    holder = _truncating_stream(monkeypatch, calls)
    store = store_for(records(padding=4400))

    first = await _build(holder, store)
    second = await _build(holder, store)
    third = await _build(holder, store)

    assert len(calls) == 1
    store.update_summary.assert_not_awaited()
    for result in (first, second, third):
        assert result.token_count <= result.budget
        assert "example 0 failed" in json.dumps(result.history_sources)


@pytest.mark.asyncio
async def test_raising_the_output_limit_retries_without_waiting_out_the_backoff(
    monkeypatch, agent_settings_dir
):
    calls = []
    holder = _truncating_stream(
        monkeypatch, calls, truncate=lambda kwargs: kwargs["max_tokens"] < 5000
    )
    store = store_for(records(n=2, padding=4400))

    set_response_budget(agent_settings_dir, 4096)
    await _build(holder, store)
    await _build(holder, store)
    assert len(calls) == 1
    store.update_summary.assert_not_awaited()

    set_response_budget(agent_settings_dir, 8192)
    await _build(holder, store)
    assert len(calls) == 2
    assert store.update_summary.await_count == 1


@pytest.mark.asyncio
async def test_the_backoff_expires(monkeypatch):
    import deeptutor.capabilities.mastery.memory as memory_module

    calls = []
    holder = _truncating_stream(monkeypatch, calls)
    store = store_for(records(padding=4400))
    now = [1000.0]
    monkeypatch.setattr(memory_module.time, "monotonic", lambda: now[0])

    await _build(holder, store)
    now[0] += memory_module._TRUNCATION_BACKOFF_SECONDS - 1
    await _build(holder, store)
    assert len(calls) == 1

    now[0] += 2
    await _build(holder, store)
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_single_exchange_truncation_cools_down_each_sqlite_branch(monkeypatch, tmp_path):
    from deeptutor.capabilities.mastery import memory as memory_module
    from deeptutor.services.session.model_history import history_groups
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    now = [1000.0]
    monkeypatch.setattr(memory_module.time, "monotonic", lambda: now[0])
    store = SQLiteSessionStore(tmp_path / "branches.db")
    await store.create_session(session_id="s")
    root = await store.add_message("s", "user", "First question")
    mark = await store.add_message("s", "assistant", "First answer", parent_message_id=root)
    prior = "Legacy prose: learner prefers smaller examples."
    await store.update_summary("s", prior, mark)

    archive_ids, leaves = [], []
    for branch in ("A", "B"):
        parent = mark
        for number in range(4):
            question = f"Question {branch}{number}"
            answer = f"Answer {branch}{number}" + " token" * 10_100
            user = await store.add_message("s", "user", question, parent_message_id=parent)
            parent = await store.add_message(
                "s",
                "assistant",
                answer,
                parent_message_id=user,
                metadata={
                    "model_turn": {
                        "version": 1,
                        "messages": [
                            {"role": "user", "content": question},
                            {"role": "assistant", "content": answer},
                        ],
                        "system": "Tutor",
                        "tools": [],
                    }
                },
            )
            if number == 0:
                archive_ids.append(f"hs-tutor-{parent}")
        leaves.append(parent)

    attempts = []
    config = LLMConfig(model="reasoning-model", api_key="sk-test", context_window=272000)

    async def stream(_self, **kwargs):
        ids = [memory_module.archive_id(group) for group in history_groups(builder._summary_rows)]
        attempts.append(ids)
        kwargs["outcome"].finish_reason = "length"
        yield memory(ids)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)

    async def visit(branch):
        nonlocal builder
        builder = MasteryContextBuilder(store)
        result = await builder.build(
            session_id="s", leaf_message_id=leaves[branch], llm_config=config
        )
        session = await store.get_session("s")
        assert session["summary_up_to_msg_id"] == mark
        assert session["compressed_summary"] == prior
        assert result.token_count <= result.budget
        assert archive_ids[branch] in result.history_sources
        assert archive_ids[1 - branch] not in result.history_sources

    builder = None
    for index, branch in enumerate((0, 0, 1, 1, 0, 1)):
        now[0] = 1000.0 + index
        await visit(branch)
    first, second = ([archive] for archive in archive_ids)
    assert attempts == [first, second]

    now[0] = 1000.0 + memory_module._TRUNCATION_BACKOFF_SECONDS
    await visit(0)
    await visit(1)
    assert attempts == [first, second, first]
    now[0] += 2
    await visit(1)
    assert attempts == [first, second, first, second]


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_response", ["not json", memory([])])
async def test_repeated_invalid_memory_backs_off_with_exact_recall(monkeypatch, invalid_response):
    calls = []

    async def stream(_self, **kwargs):
        calls.append(kwargs["max_tokens"])
        kwargs["outcome"].finish_reason = "stop"
        yield invalid_response

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    store = store_for(records())
    for _ in range(3):
        result = await MasteryContextBuilder(store).build(
            session_id="s",
            llm_config=SimpleNamespace(
                model="reasoning-model", context_window=272000, max_tokens=4096
            ),
        )
        assert result.token_count <= result.budget
        assert "example 0 failed" in json.dumps(result.history_sources)
    assert len(calls) == 2
    store.update_summary.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_response_retries_after_cooldown_and_clears_on_success(monkeypatch):
    import deeptutor.capabilities.mastery.memory as memory_module
    from deeptutor.services.session.model_history import history_groups

    now = [1000.0]
    monkeypatch.setattr(memory_module.time, "monotonic", lambda: now[0])
    calls = []
    holder = []
    store = store_for(records())

    async def stream(_self, **kwargs):
        calls.append(kwargs["max_tokens"])
        kwargs["outcome"].finish_reason = "stop"
        if len(calls) == 3:
            yield memory(
                [memory_module.archive_id(g) for g in history_groups(holder[0]._summary_rows)]
            )
        else:
            yield "not json"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    await _build(holder, store)
    await _build(holder, store)
    now[0] += memory_module._INVALID_RESPONSE_BACKOFF_SECONDS - 1
    await _build(holder, store)
    assert len(calls) == 2
    store.update_summary.assert_not_awaited()

    now[0] += 2
    await _build(holder, store)
    assert len(calls) == 3
    store.update_summary.assert_awaited_once()

    # This test store intentionally returns the old watermark again. A valid
    # response cleared the retry state, so both new attempts are permitted.
    await _build(holder, store)
    await _build(holder, store)
    assert len(calls) == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["model", "limit", "history"])
async def test_invalid_response_backoff_only_covers_the_same_request(
    monkeypatch, agent_settings_dir, change
):
    calls = []
    rows = records()
    store = store_for(rows)

    async def stream(_self, **kwargs):
        calls.append(kwargs["max_tokens"])
        kwargs["outcome"].finish_reason = "stop"
        yield "not json"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    holder = []
    await _build(holder, store)
    await _build(holder, store)
    await _build(holder, store)
    assert len(calls) == 2

    build_kwargs = {}
    if change == "model":
        build_kwargs["model"] = "other-model"
    elif change == "limit":
        set_response_budget(agent_settings_dir, 8192)
    else:
        modified = deepcopy(rows)
        modified[1]["metadata"]["model_turn"]["messages"][0]["content"] = "Revised first exchange."
        store.get_messages_for_context.return_value = modified
    await _build(holder, store, **build_kwargs)
    assert len(calls) == 3
    store.update_summary.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_response_backoff_isolated_by_workspace_store(monkeypatch):
    calls = []

    async def stream(_self, **kwargs):
        calls.append(kwargs["user_prompt"])
        kwargs["outcome"].finish_reason = "stop"
        yield "not json"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    first = store_for(records())
    second = store_for(records())
    first.store_scope = StoreScope("sqlite", "/workspace/first/chat_history.db", "learner")
    second.store_scope = StoreScope("sqlite", "/workspace/second/chat_history.db", "learner")
    await _build([], first)  # session ID and archive IDs are the same in each DB
    await _build([], first)
    await _build([], first)
    assert len(calls) == 2
    await _build([], second)
    assert len(calls) == 3
    assert calls[0] == calls[2]
    first.update_summary.assert_not_awaited()
    second.update_summary.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_response_backoff_isolated_between_sqlite_databases(monkeypatch, tmp_path):
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    calls = []

    async def stream(_self, **kwargs):
        calls.append(kwargs["user_prompt"])
        kwargs["outcome"].finish_reason = "stop"
        yield "not json"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    stores = [SQLiteSessionStore(tmp_path / name / "chat_history.db") for name in ("a", "b")]
    for store in stores:
        await store.create_session(session_id="s")
        for row in records():
            await store.add_message("s", row["role"], row["content"], metadata=row.get("metadata"))
    for _ in range(3):
        await _build([], stores[0])
    assert len(calls) == 2
    await _build([], stores[1])
    assert len(calls) == 3
    assert calls[0] == calls[2]
    for store in stores:
        session = await store.get_session("s")
        assert session["summary_up_to_msg_id"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["api_key", "extra_headers"])
async def test_invalid_response_backoff_respects_provider_account_changes(monkeypatch, change):
    from deeptutor.capabilities.mastery import memory as memory_module
    from deeptutor.services.llm.config import (
        LLMConfig,
        get_llm_config,
        reset_scoped_llm_config,
        set_scoped_llm_config,
    )

    calls = []

    async def stream(agent, **kwargs):
        calls.append((agent.api_key, get_llm_config().extra_headers))
        kwargs["outcome"].finish_reason = "stop"
        yield "not json"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    store = store_for(records())
    config = LLMConfig(
        model="reasoning-model",
        api_key=["first-test-key"],
        base_url="https://example.test/v1",
        extra_headers={"X-Account": "first-test-account"},
        context_window=272000,
        max_tokens=4096,
    )

    async def build(current):
        token = set_scoped_llm_config(current)
        try:
            return await MasteryContextBuilder(store).build(session_id="s", llm_config=current)
        finally:
            reset_scoped_llm_config(token)

    for _ in range(3):
        await build(config)
    assert len(calls) == 2
    new_value = ["second-test-key"] if change == "api_key" else {"X-Account": "second-test-account"}
    await build(config.model_copy(update={change: new_value}))
    assert len(calls) == 3
    assert calls[0] != calls[-1]
    cache = repr(memory_module._invalid_response_backoff)
    assert all(
        secret not in cache
        for secret in (
            "first-test-key",
            "second-test-key",
            "first-test-account",
            "second-test-account",
        )
    )
    store.update_summary.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_response_backoff_is_bounded_and_actual_instruction_changes_retry(
    monkeypatch,
):
    from deeptutor.capabilities.mastery import memory as memory_module

    calls = []

    async def invalid(*_args, **kwargs):
        calls.append(kwargs["source_text"])
        return "not json", []

    monkeypatch.setattr(ContextBuilder, "_summarize", invalid)
    monkeypatch.setattr(memory_module, "_INVALID_RESPONSE_BACKOFF_MAX", 2)
    builder = MasteryContextBuilder(store_for([]))

    async def reject(source):
        with pytest.raises(ValueError, match="invalid JSON"):
            await builder._summarize(
                session_id="s", language="en", source_text=source, summary_budget=100
            )

    await reject("first")
    await reject("first")
    assert await builder._summarize(
        session_id="s", language="en", source_text="first", summary_budget=100
    ) == ("", [])
    monkeypatch.setattr(
        builder, "_summary_instruction", lambda _language: "Updated summary instructions"
    )
    await reject("first")
    await reject("second")
    assert len(memory_module._invalid_response_backoff) == 2
    assert calls == ["first", "first", "first", "second"]


@pytest.mark.asyncio
async def test_transient_provider_errors_are_not_cooled_down(monkeypatch):
    calls = []

    async def stream(_self, **kwargs):
        calls.append(kwargs["max_tokens"])
        kwargs["outcome"].finish_reason = "error"
        yield ""

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    store = store_for(records())
    for _ in range(3):
        await _build([], store)
    assert len(calls) == 3
    store.update_summary.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_memory_retries_stay_within_the_history_plan_as_the_session_grows(
    monkeypatch,
):
    """#2496: the watermark stays put, so every retry used to resend the whole backlog."""
    import deeptutor.capabilities.mastery.memory as memory_module

    now = [1000.0]
    monkeypatch.setattr(memory_module.time, "monotonic", lambda: now[0])
    prompts = []

    async def stream(_self, **kwargs):
        prompts.append(kwargs["user_prompt"])
        kwargs["outcome"].finish_reason = "stop"
        yield memory([])

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    rows = records(n=24)
    config = SimpleNamespace(model="deepseek-flash", context_window=1048576, max_tokens=8192)
    for turns in (8, 16, 24):
        store = store_for(rows[: 2 * turns])
        result = await MasteryContextBuilder(store).build(session_id="s", llm_config=config)
        store.update_summary.assert_not_awaited()
        assert result.token_count <= result.budget
        now[0] += memory_module._INVALID_RESPONSE_BACKOFF_SECONDS + 1

    exchanges = [prompt.split("New archived exchanges (data):\n", 1)[1] for prompt in prompts]
    assert len(exchanges) == 3
    assert all(count_tokens(sent) <= result.budget for sent in exchanges)
    # Each retry is the same oldest exchanges, not a call that grows every turn.
    assert len(set(prompts)) == 1


@pytest.mark.asyncio
async def test_a_long_backlog_is_folded_in_bounded_steps(monkeypatch):
    from deeptutor.capabilities.mastery.memory import archive_id
    from deeptutor.services.session.model_history import history_groups

    covered = []

    async def stream(_self, **kwargs):
        ids = [archive_id(g) for g in history_groups(builders[-1]._summary_rows)]
        covered.append(ids)
        kwargs["outcome"].finish_reason = "stop"
        yield memory(ids)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    builders = []
    rows = records(n=12)
    config = SimpleNamespace(model="deepseek-flash", context_window=1048576, max_tokens=8192)
    summary, watermark = "", 0
    # About 6k tokens per exchange: three of them fit the 20k history plan.
    for expected in (
        ["hs-tutor-2", "hs-tutor-4", "hs-tutor-6"],
        ["hs-tutor-8", "hs-tutor-10", "hs-tutor-12"],
    ):
        store = store_for(rows, summary=summary, watermark=watermark)
        builders.append(MasteryContextBuilder(store))
        result = await builders[-1].build(session_id="s", llm_config=config)
        assert covered[-1] == expected
        # The watermark moves only past the exchanges the memory covered; the
        # rest of the backlog is folded in on the next turn.
        store.update_summary.assert_awaited_once()
        _, summary, watermark = store.update_summary.await_args.args
        assert watermark == int(expected[-1].removeprefix("hs-tutor-"))
        assert result.token_count <= result.budget
        assert "example 11 failed" in json.dumps(result.history_sources)


@pytest.mark.asyncio
async def test_an_oldest_exchange_over_the_plan_sends_no_memory_call(monkeypatch):
    """#2510 review: "at least one" exchange sent a single 45k one to a 20k plan.

    #3361: it must still be folded, or it blocks the watermark on every turn.
    """
    calls = []

    async def stream(_self, **kwargs):
        calls.append(kwargs)
        kwargs["outcome"].finish_reason = "stop"
        yield "not json"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    store = store_for(records(n=2, padding=15000))
    config = SimpleNamespace(model="deepseek-flash", context_window=1048576, max_tokens=8192)
    result = await MasteryContextBuilder(store).build(session_id="s", llm_config=config)
    assert result.token_count <= result.budget
    assert "distinct-0 " * 15000 in result.history_sources["hs-tutor-2"]
    assert calls == []
    store.update_summary.assert_awaited_once()
    _, summary, watermark = store.update_summary.await_args.args
    assert watermark == 2
    data = json.loads(summary)
    assert data["covered_archive_ids"] == ["hs-tutor-2"]
    assert [entry["archive_ids"] for entry in data["teaching_history"]] == [["hs-tutor-2"]]


def oversized_at(rows, index, padding=15000):
    """Give one exchange of records() a tool result larger than the history plan."""
    turn = rows[2 * index + 1]["metadata"]["model_turn"]["messages"]
    turn[2]["content"] = json.dumps({"verdict": "partial", "reason": f"huge-{index} " * padding})
    return rows


@pytest.mark.asyncio
async def test_an_oversized_oldest_exchange_no_longer_blocks_the_backlog(monkeypatch):
    """#3361: the same exchange failed condensation on every later turn."""
    from deeptutor.capabilities.mastery.memory import archive_id
    from deeptutor.services.session.model_history import history_groups

    covered = []

    async def stream(_self, **kwargs):
        ids = [archive_id(g) for g in history_groups(builders[-1]._summary_rows)]
        covered.append(ids)
        kwargs["outcome"].finish_reason = "stop"
        yield memory(ids)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    rows = oversized_at(records(n=8), 0)
    config = SimpleNamespace(model="deepseek-flash", context_window=1048576, max_tokens=8192)
    builders = []
    summary, watermark = "", 0
    for _ in range(2):
        store = store_for(rows, summary=summary, watermark=watermark)
        builders.append(MasteryContextBuilder(store))
        result = await builders[-1].build(session_id="s", llm_config=config)
        store.update_summary.assert_awaited_once()
        _, summary, watermark = store.update_summary.await_args.args
        assert result.token_count <= result.budget
        assert "huge-0 " * 15000 in result.history_sources["hs-tutor-2"]
    # The oversized exchange is cited without a model call; the next turn
    # folds the exchanges behind it as usual.
    assert covered == [["hs-tutor-4", "hs-tutor-6", "hs-tutor-8"]]
    assert watermark == 8


@pytest.mark.asyncio
async def test_a_recall_citation_never_displaces_prior_notes_in_a_small_window(monkeypatch):
    """#3394 review: the citation pushed a prior memory over half of a 4k plan."""
    calls = []

    async def stream(_self, **kwargs):
        calls.append(kwargs)
        yield "{}"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    from deeptutor.capabilities.mastery.memory import _recall_only_memory

    def notes(count):
        return json.dumps(
            {
                "version": 1,
                "covered_archive_ids": [],
                "learner_state": [
                    {"note": f"Learner note {i}: A versus B remains uncertain.", "archive_ids": []}
                    for i in range(count)
                ],
                "preferences": [],
                "open_items": [],
                "teaching_history": [],
                "source_anchors": [],
            },
            separators=(",", ":"),
        )

    config = SimpleNamespace(model="small-window", context_window=4096, max_tokens=1024)
    builder = MasteryContextBuilder(store_for([]))
    half = builder._history_budget(config) // 2
    # The largest prior memory that still fits half the plan on its own; with
    # the recall citation added it would not.
    count = 1
    while builder._model_tokens([], notes(count + 1)) <= half:
        count += 1
    prior = notes(count)
    assert builder._model_tokens([], _recall_only_memory(prior, "hs-tutor-2")) > half

    rows = oversized_at(records(n=3, padding=10), 0, padding=2000)
    covered = {"id": "prior", "role": "assistant", "content": "Previously summarized"}
    store = store_for([covered, *rows], summary=prior, watermark="prior")
    result = await MasteryContextBuilder(store).build(session_id="s", llm_config=config)
    assert calls == []
    store.update_summary.assert_awaited_once()
    _, summary, watermark = store.update_summary.await_args.args
    assert watermark == 2
    # The prior learner notes are still sent; the exchange stays in exact recall.
    assert summary == prior
    assert result.conversation_summary == prior
    assert "huge-0 " * 2000 in result.history_sources["hs-tutor-2"]
    assert result.token_count <= result.budget


def test_a_recall_citation_never_pushes_memory_past_the_stored_cap():
    """#3394 review: a citation took a prior memory past the 6,144-token cap."""
    from deeptutor.capabilities.mastery.memory import _recall_only_memory

    def notes(count):
        return json.dumps(
            {
                "version": 1,
                "covered_archive_ids": [],
                "learner_state": [{"note": f"note {i}", "archive_ids": []} for i in range(count)],
                "preferences": [],
                "open_items": [],
                "teaching_history": [],
                "source_anchors": [],
            },
            separators=(",", ":"),
        )

    count = 1
    while count_tokens(notes(count + 1)) <= 6144:
        count += 1
    prior = notes(count)
    assert count_tokens(_recall_only_memory(prior, "hs-tutor-2")) > 6144
    builder = MasteryContextBuilder(store_for([]))
    builder._summary_prior = prior
    assert builder._bounded_recall_memory("hs-tutor-2", 4096) == prior
    # Room to spare: the citation is kept.
    builder._summary_prior = notes(10)
    cited = json.loads(builder._bounded_recall_memory("hs-tutor-2", 4096))
    assert cited["covered_archive_ids"] == ["hs-tutor-2"]


def test_recall_only_memory_keeps_prior_notes_and_shares_one_entry():
    from deeptutor.capabilities.mastery.memory import _recall_only_memory

    first = json.loads(_recall_only_memory(memory(["hs-tutor-2"]), "hs-tutor-4"))
    second = json.loads(_recall_only_memory(json.dumps(first), "hs-tutor-6"))
    assert second["covered_archive_ids"] == ["hs-tutor-6"]
    assert second["learner_state"] == json.loads(memory(["hs-tutor-2"]))["learner_state"]
    assert [entry["archive_ids"] for entry in second["teaching_history"]] == [
        ["hs-tutor-4", "hs-tutor-6"]
    ]

    legacy = json.loads(_recall_only_memory("Learner confuses A and B.", "hs-tutor-4"))
    assert legacy["learner_state"] == [{"note": "Learner confuses A and B.", "archive_ids": []}]
    assert legacy["covered_archive_ids"] == ["hs-tutor-4"]


@pytest.mark.asyncio
@pytest.mark.parametrize("first_reply", ["valid", "missing_note", "over_retained_budget"])
async def test_the_oldest_exchange_can_fit_without_sacrificing_prior_memory(
    monkeypatch, caplog, first_reply
):
    """A complete exchange fits on its own, but not together with the prior memory."""
    from deeptutor.capabilities.mastery.memory import archive_text

    rows = records(n=6, padding=3600)
    head = rows[2:4]
    tool = head[1]["metadata"]["model_turn"]["messages"][2]
    evidence = "the learner fixed a sign error using the diagram"
    # Each padding unit is four ASCII bytes and one cl100k token, so the same
    # exchange crosses the plan only with prior memory, even as the cache warms.
    tool["content"] = " key" * 8900 + " " + evidence + " end" * 8900
    prior = json.loads(memory(["hs-tutor-2"]))
    prior["learner_state"][0]["note"] = " old" * 2900
    prior["source_anchors"] = [{"note": "chapter 2, page 8", "archive_ids": ["hs-tutor-2"]}]
    stored = json.dumps(prior)
    store = store_for(rows, summary=stored, watermark=2)
    archives = json.loads(archive_text(head))["messages"]
    calls = []

    async def stream(_self, **kwargs):
        prompt = kwargs["user_prompt"]
        prefix, material = prompt.split("New archived exchanges (data):\n", 1)
        sent = json.loads(material)
        ids = list(dict.fromkeys(message.pop("_archive_id") for message in sent))
        request_tokens = count_tokens(prompt) + count_tokens(kwargs["system_prompt"])
        calls.append((ids, request_tokens))
        kwargs["outcome"].finish_reason = "stop"
        if len(calls) == 1:
            assert ids == ["hs-tutor-4"]
            assert sent == archives
            assert prior["learner_state"][0]["note"] not in prefix
            store.update_summary.assert_not_awaited()
            reply = json.loads(memory(ids))
            if first_reply == "missing_note":
                reply["learner_state"] = []
            else:
                note = evidence if first_reply == "valid" else evidence + " why" * 3380
                reply["learner_state"][0]["note"] = note
            yield json.dumps(reply)
        else:
            assert store.update_summary.await_count == 1
            first = json.loads(store.update_summary.await_args.args[1])
            assert evidence in prefix
            reply = json.loads(memory(ids))
            reply["learner_state"] = first["learner_state"] + reply["learner_state"]
            reply["source_anchors"] = first["source_anchors"]
            yield json.dumps(reply)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    result = await _build([], store)
    assert result.history_sources["hs-tutor-4"] == archive_text(head)
    assert result.token_count <= result.budget
    assert calls
    assert all(tokens <= result.budget for _, tokens in calls)
    if first_reply == "valid":
        first, second = [call.args for call in store.update_summary.await_args_list]
        assert [first[2], second[2]] == [4, 6]
        first_memory, second_memory = json.loads(first[1]), json.loads(second[1])
        assert first_memory["covered_archive_ids"] == ["hs-tutor-4"]
        assert second_memory["covered_archive_ids"] == ["hs-tutor-6"]
        assert first_memory["learner_state"] == prior["learner_state"] + [
            {"note": evidence, "archive_ids": ["hs-tutor-4"]}
        ]
        assert second_memory["learner_state"][:2] == first_memory["learner_state"]
        assert second_memory["source_anchors"] == prior["source_anchors"]
    else:
        assert len(calls) == 1
        assert result.conversation_summary == stored
        store.update_summary.assert_not_awaited()
        reason = "missing_notes" if first_reply == "missing_note" else "memory_over_budget"
        assert reason in caplog.text


@pytest.mark.asyncio
async def test_the_memory_request_counts_prior_memory_and_instructions(monkeypatch):
    """#2510 review: two exchanges fit the plan, but not with the memory around them."""
    from deeptutor.capabilities.mastery.memory import archive_id
    from deeptutor.services.session.model_history import history_groups

    calls = []

    async def stream(_self, **kwargs):
        calls.append(kwargs)
        kwargs["outcome"].finish_reason = "stop"
        yield "not json"

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    prior = json.loads(memory(["hs-tutor-2"]))
    prior["learner_state"][0]["note"] = "remembered " * 1500
    store = store_for(records(n=4, padding=3100), summary=json.dumps(prior), watermark=2)
    builder = MasteryContextBuilder(store)
    config = SimpleNamespace(model="deepseek-flash", context_window=1048576, max_tokens=8192)
    result = await builder.build(session_id="s", llm_config=config)
    assert len(calls) == 1
    sent = count_tokens(calls[0]["user_prompt"]) + count_tokens(calls[0]["system_prompt"])
    assert sent <= result.budget
    assert [archive_id(g) for g in history_groups(builder._summary_rows)] == ["hs-tutor-4"]
    store.update_summary.assert_not_awaited()


def _fold_with(monkeypatch, covered, *, prior=None):
    """One fold of exchange hs-tutor-4 after hs-tutor-2 was folded and retained."""
    data = json.loads(memory(["hs-tutor-4"]))
    data["covered_archive_ids"] = covered
    data["learner_state"][0]["archive_ids"] = ["hs-tutor-2", "hs-tutor-4"]

    async def stream(_self, **kwargs):
        kwargs["outcome"].finish_reason = "stop"
        yield json.dumps(data)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    rows = records(3, 1)
    builder = MasteryContextBuilder(store_for(rows))
    builder._archive_ids = {"hs-tutor-2", "hs-tutor-4", "hs-tutor-6"}
    builder._summary_prior = memory(["hs-tutor-2"]) if prior is None else prior
    return builder._summarize(
        session_id="s",
        language="en",
        source_text="original",
        summary_budget=4096,
        replay_request={"rows": rows[2:4]},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "covered", [["hs-tutor-2", "hs-tutor-4"], ["hs-tutor-4", "hs-tutor-2", "hs-tutor-4"]]
)
async def test_memory_may_list_previously_retained_exchanges_as_covered(monkeypatch, covered):
    """The prompt lets entries cite retained IDs; echoing them as covered is not invention."""
    text, _ = await _fold_with(monkeypatch, covered)
    # Only the newly folded exchange is recorded as covered by this fold.
    assert json.loads(text)["covered_archive_ids"] == ["hs-tutor-4"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("covered", "prior"),
    [
        # Still omits the newly supplied exchange.
        (["hs-tutor-2"], None),
        # Invented ID next to the real ones.
        (["hs-tutor-2", "hs-tutor-4", "hs-tutor-999"], None),
        # A real exchange on the branch that this fold never saw.
        (["hs-tutor-4", "hs-tutor-6"], None),
        # Not retained: the prior memory never covered or cited it.
        (["hs-tutor-2", "hs-tutor-4"], "plain legacy summary"),
    ],
)
async def test_memory_coverage_still_rejects_omitted_or_unseen_exchanges(
    monkeypatch, covered, prior
):
    with pytest.raises(ValueError, match="omitted or invented"):
        await _fold_with(monkeypatch, covered, prior=prior)


@pytest.mark.asyncio
async def test_a_fold_that_echoes_retained_coverage_advances_the_watermark(monkeypatch):
    from deeptutor.capabilities.mastery.memory import archive_id
    from deeptutor.services.session.model_history import history_groups

    async def stream(_self, **kwargs):
        new = [archive_id(g) for g in history_groups(builder._summary_rows)]
        kwargs["outcome"].finish_reason = "stop"
        yield memory(["hs-tutor-2", *new])

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    store = store_for(records(), summary=memory(["hs-tutor-2"]), watermark=2)
    builder = MasteryContextBuilder(store)
    config = SimpleNamespace(model="deepseek-flash", context_window=1048576, max_tokens=8192)
    result = await builder.build(session_id="s", llm_config=config)
    store.update_summary.assert_awaited_once()
    _, summary, watermark = store.update_summary.await_args.args
    new = [archive_id(g) for g in history_groups(builder._summary_rows)]
    assert new and "hs-tutor-2" not in new
    assert json.loads(summary)["covered_archive_ids"] == new
    assert watermark == int(new[-1].removeprefix("hs-tutor-"))
    assert result.token_count <= result.budget


@pytest.mark.asyncio
async def test_large_exchanges_drain_faster_than_one_new_exchange_per_turn(monkeypatch):
    """#3779: one exchange fits a fold, but two together exceed the plan."""
    prompts = []

    async def stream(_self, **kwargs):
        prompt = kwargs["user_prompt"]
        prompts.append(prompt)
        assert count_tokens(prompt) + count_tokens(kwargs["system_prompt"]) <= 20_000
        archived = json.loads(prompt.split("New archived exchanges (data):\n", 1)[1])
        ids = list(dict.fromkeys(message["_archive_id"] for message in archived))
        kwargs["outcome"].finish_reason = "stop"
        yield memory(ids)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    rows = records(n=8, padding=3600)
    summary, watermark = "", 0
    backlog = []
    for turns in range(5, 9):
        store = store_for(rows[: 2 * turns], summary=summary, watermark=watermark)
        result = await _build([], store)
        _, summary, watermark = store.update_summary.await_args.args
        backlog.append(turns - watermark // 2)
        assert result.conversation_summary == summary
        assert result.token_count <= result.budget
        assert f"example {turns - 1} failed" in json.dumps(result.model_history)
    assert backlog == [3, 2, 1, 1]
    assert len(prompts) == 7
    assert "hs-tutor-2" in prompts[1].split("New archived exchanges", 1)[0]


@pytest.mark.asyncio
async def test_failed_second_fold_keeps_first_watermark_and_private_diagnostics(
    monkeypatch, caplog
):
    replies = iter([memory(["hs-tutor-2"]), "private model output"])

    async def stream(_self, **kwargs):
        kwargs["outcome"].finish_reason = "stop"
        yield next(replies)

    monkeypatch.setattr(_ContextSummaryAgent, "stream_llm", stream)
    store = store_for(records(n=5, padding=3600))
    result = await _build([], store)
    store.update_summary.assert_awaited_once_with("s", result.conversation_summary, 2)
    assert "hs-tutor-4" in result.history_sources
    assert "invalid_json" in caplog.text
    assert "private model output" not in caplog.text

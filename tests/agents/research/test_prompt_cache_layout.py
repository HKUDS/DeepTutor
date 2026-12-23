"""Deep Research prompts keep per-block / per-section state out of the cached prefix.

Every sub-topic block runs its own agentic loop and every report section is
its own call. Providers cache the request prefix, so the system prompt must
be byte-identical across the blocks (and sections) of one run; the block's
topic, sub-topic, mode and the per-turn output folder belong in the user
message.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from deeptutor.agents.research.data_structures import DynamicTopicQueue
from deeptutor.agents.research.pipeline import (
    ReportOutline,
    ReportSectionPlan,
    ResearchPipeline,
)
from deeptutor.core.context import TurnRuntimeContext, UnifiedContext, WorkspaceRuntimeContext
from deeptutor.runtime.stream_bus import StreamBus

pytestmark = pytest.mark.asyncio


class _Captured(Exception):
    pass


class _FakeLLM:
    binding = "openai"
    model = "gpt-x"
    api_key = "k"
    base_url = "u"
    api_version = None
    extra_headers: dict = {}
    reasoning_effort = None


class _FakeRegistry:
    def build_openai_schemas(self, _names):
        return []

    def build_prompt_text(self, _names, **_kwargs):
        return "- none"

    def get(self, _name):
        return None

    def get_enabled(self, _names):
        return []


def _make_pipeline(language: str) -> ResearchPipeline:
    with (
        patch("deeptutor.agents.research.pipeline.get_llm_config", lambda: _FakeLLM()),
        patch("deeptutor.agents.research.pipeline.get_tool_registry", lambda: _FakeRegistry()),
    ):
        return ResearchPipeline(language=language, runtime_config={"queue": {"max_length": 5}})


def _context(turn: str) -> UnifiedContext:
    return UnifiedContext(
        session_id="s1",
        user_message="How do bicycles stay upright?",
        runtime=TurnRuntimeContext(
            workspace=WorkspaceRuntimeContext(
                workspace_id="ws",
                root="/host/root",
                output_dir=f"/host/root/outputs/deep_research/s1/{turn}",
                logical_output_dir=f"outputs/deep_research/s1/{turn}",
            )
        ),
    )


async def _block_messages(
    pipeline: ResearchPipeline, monkeypatch, *, turns: tuple[str, ...]
) -> list[list[dict[str, Any]]]:
    calls: list[list[dict[str, Any]]] = []

    async def fake_loop(*, initial_messages, **_kwargs):
        calls.append([dict(m) for m in initial_messages])
        raise _Captured

    monkeypatch.setattr("deeptutor.agents.research.pipeline.run_agentic_loop", fake_loop)
    for turn in turns:
        queue = DynamicTopicQueue("research_s1")
        blocks = [
            queue.add_block("History of the bicycle", "Origins."),
            queue.add_block("Steering geometry", "Trail and caster."),
        ]
        for block in blocks:
            try:
                await pipeline._research_block(
                    block=block,
                    queue=queue,
                    citations=None,
                    topic="How do bicycles stay upright?",
                    context=_context(turn),
                    stream=StreamBus(),
                    client=None,
                )
            except _Captured:
                pass
    return calls


@pytest.mark.parametrize("language", ["en", "zh"])
async def test_research_block_system_is_identical_across_blocks_and_turns(
    monkeypatch, language
) -> None:
    pipeline = _make_pipeline(language)
    calls = await _block_messages(pipeline, monkeypatch, turns=("t-1", "t-2"))

    assert len(calls) == 4
    systems = {call[0]["content"] for call in calls}
    assert len(systems) == 1, "research_step system prompt must not vary per block or turn"
    system = systems.pop()
    for varying in ("bicycles", "Steering geometry", "History of the bicycle", "deep_research/s1"):
        assert varying not in system

    users = [call[1]["content"] for call in calls]
    assert "Steering geometry" in users[1] and "Trail and caster." in users[1]
    assert "How do bicycles stay upright?" in users[0]
    assert "``report``" in users[0]  # the run's output mode
    assert "outputs/deep_research/s1/t-1/" in users[0].rsplit("\n\n", 1)[-1]
    assert "outputs/deep_research/s1/t-2/" in users[2].rsplit("\n\n", 1)[-1]


@pytest.mark.parametrize("language", ["en", "zh"])
async def test_report_section_system_is_identical_across_sections(monkeypatch, language) -> None:
    pipeline = _make_pipeline(language)
    captured: list[tuple[str, str]] = []

    async def fake_step(*, system_prompt, user_prompt, **_kwargs):
        captured.append((system_prompt, user_prompt))
        return ""

    monkeypatch.setattr(pipeline, "_stream_report_step", fake_step)
    monkeypatch.setattr(pipeline, "_render_section_evidence", lambda **_kw: "EVIDENCE")
    sections = (
        ReportSectionPlan("s1", "History", "origins", ("block_1",)),
        ReportSectionPlan("s2", "Mechanics", "physics", ("block_2",)),
    )
    outline = ReportOutline(title="Bicycles", sections=sections)
    for index, section in enumerate(sections):
        await pipeline._write_section(
            section=section,
            section_index=index,
            section_count=len(sections),
            section_number=index + 2,
            topic="How do bicycles stay upright?",
            outline=outline,
            blocks=[],
            citations=None,
            stream=StreamBus(),
            client=None,
        )

    (sys2, user2), (sys3, user3) = captured
    assert sys2 == sys3
    assert "{" + "section_number" not in sys2
    # The numbered-heading rule still reaches the model, in the user message.
    assert "## 2." in user2 and "### 2.1" in user2
    assert "## 3." in user3 and "### 3.1" in user3


def _delta(content: str | None, tool_calls: list | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content=content, tool_calls=tool_calls),
                finish_reason=None,
            )
        ],
        usage=None,
    )


_TOOL_CALL = SimpleNamespace(
    index=0,
    id="call_1",
    type="function",
    function=SimpleNamespace(name="web_search", arguments='{"query": "x"}'),
)


class _RecordingClient:
    """Answers with ``FINISH`` (after ``tool_rounds`` tool-call replies) and
    keeps the request kwargs."""

    def __init__(self, *, tool_rounds: int = 0) -> None:
        self.calls: list[dict[str, Any]] = []
        parent = self

        class _Completions:
            async def create(self, **kwargs: Any):
                parent.calls.append(dict(kwargs))
                calls_left = len(parent.calls) <= tool_rounds

                async def _stream():
                    if calls_left:
                        yield _delta(None, [_TOOL_CALL])
                    else:
                        yield _delta("``FINISH``\nDone.")

                return _stream()

        self.chat = SimpleNamespace(completions=_Completions())


async def test_a_forced_block_finish_keeps_the_block_tools(monkeypatch) -> None:
    """When a block runs out of rounds, the forced FINISH request must carry
    the same tools as the block's rounds, with ``tool_choice="auto"``;
    dropping them changes the first bytes and loses the cached prefix."""
    pipeline = _make_pipeline("en")
    schemas = [{"type": "function", "function": {"name": "web_search", "parameters": {}}}]
    monkeypatch.setattr(pipeline, "_block_tool_names", lambda: ["web_search"])
    monkeypatch.setattr(pipeline, "_use_native_block_tools", lambda _names: True)
    monkeypatch.setattr(pipeline, "_build_block_tool_schemas", lambda _names: schemas)
    seen: dict[str, Any] = {}

    async def fake_loop(*, host, tool_schemas, **_kwargs):
        seen["host"] = host
        seen["tool_schemas"] = tool_schemas
        raise _Captured

    monkeypatch.setattr("deeptutor.agents.research.pipeline.run_agentic_loop", fake_loop)
    queue = DynamicTopicQueue("research_s1")
    block = queue.add_block("Steering geometry", "Trail and caster.")
    try:
        await pipeline._research_block(
            block=block,
            queue=queue,
            citations=None,
            topic="How do bicycles stay upright?",
            context=_context("t-1"),
            stream=StreamBus(),
            client=None,
        )
    except _Captured:
        pass

    client = _RecordingClient()
    host = seen["host"]
    host._client = client
    text, completed, _calls = await host.force_finalize(
        messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
        start_iteration=4,
    )

    assert completed and text == "Done."
    assert client.calls[0]["tools"] == seen["tool_schemas"] == schemas
    assert client.calls[0]["tool_choice"] == "auto"


async def test_a_tool_call_in_the_forced_finish_is_repaired_not_run(monkeypatch) -> None:
    """The tools are still offered, so the model may call one anyway. That
    attempt is not dispatched; the repair note asks for FINISH again."""
    pipeline = _make_pipeline("en")
    schemas = [{"type": "function", "function": {"name": "web_search", "parameters": {}}}]
    queue = DynamicTopicQueue("research_s1")
    block = queue.add_block("Steering geometry", "Trail and caster.")
    client = _RecordingClient(tool_rounds=1)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]

    text, completed, calls = await pipeline._force_finish_block(
        client=client,
        messages=messages,
        stream=StreamBus(),
        start_iteration=4,
        block=block,
        tool_schemas=schemas,
    )

    assert completed and text == "Done." and calls == 2
    assert [c["tools"] for c in client.calls] == [schemas, schemas]
    assert not any(m.get("role") == "tool" or m.get("tool_calls") for m in messages)
    # Anthropic rejects an empty text block, so the skipped call leaves a
    # short note instead of empty content.
    assert messages[-2] == {
        "role": "assistant",
        "content": pipeline._t("protocol.force_finish_tool_call_skipped"),
    }
    assert messages[-2]["content"].strip()
    assert messages[-1] == {"role": "user", "content": pipeline._t("protocol.force_finish_repair")}

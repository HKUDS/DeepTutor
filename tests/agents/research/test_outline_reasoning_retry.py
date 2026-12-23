"""Structured research retries should respect the turn's reasoning choice."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.agents.research.pipeline import ResearchPipeline
from deeptutor.agents.research.utils.citation_manager import CitationManager
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.stream_bus import StreamBus


async def _outline_stream(payload: str):
    yield SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content=f"``OUTLINE``\n{payload}", tool_calls=None),
                finish_reason="stop",
            )
        ],
        usage=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("binding", "model", "effort"),
    [
        ("dashscope", "qwen-plus", "none"),
        ("dashscope", "qwen-plus", "minimal"),
        ("dashscope", "qwen-plus", "minimum"),
        ("openai", "gpt-5", "high"),
    ],
)
@pytest.mark.parametrize("stage", ["decompose", "report_outline"])
async def test_outline_retry_respects_turn_reasoning_effort(
    monkeypatch, tmp_path, binding, model, effort, stage
):
    config = SimpleNamespace(binding=binding, model=model, reasoning_effort=effort)
    monkeypatch.setattr("deeptutor.agents.research.pipeline.get_llm_config", lambda: config)
    pipeline = ResearchPipeline(language="en", runtime_config={})
    payload = (
        '[{"title": "Recovered outline"}]'
        if stage == "decompose"
        else '{"sections": [{"title": "Recovered outline"}]}'
    )
    create = AsyncMock(side_effect=[_outline_stream("{}"), _outline_stream(payload)])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    stream = StreamBus()

    if stage == "decompose":
        items = await pipeline._decompose(
            topic="Topic",
            context=UnifiedContext(session_id="research-s1", user_message="Topic"),
            stream=stream,
            client=client,
        )
    else:
        outline = await pipeline._gen_report_outline(
            topic="Topic",
            blocks=[],
            citations=CitationManager("research-s1", cache_dir=tmp_path),
            stream=stream,
            client=client,
        )
        items = outline.sections

    assert [item.title for item in items] == ["Recovered outline"]
    requests = [call.kwargs for call in create.await_args_list]
    if binding == "dashscope":
        assert [request["extra_body"]["enable_thinking"] for request in requests] == [False, False]
    else:
        assert [request["reasoning_effort"] for request in requests] == ["high", "low"]

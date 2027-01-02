"""Regression coverage for the live deep-research report stream."""

from __future__ import annotations

import asyncio
import types
from unittest.mock import AsyncMock

import httpx
import pytest

from deeptutor.agents.research.pipeline import (
    _PROTOCOL_REPORT_SECTION,
    LABEL_SECTION,
    IncompleteReportError,
    ReportOutline,
    ReportSectionPlan,
    ResearchPipeline,
)
from deeptutor.agents.research.utils.citation_manager import CitationManager
from deeptutor.runtime.agentic import LABEL_UNKNOWN, LabeledStepResult
import deeptutor.runtime.agentic.labeled_step as labeled_step_module
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm.exceptions import LLMAPIError, LLMOperationPaused

pytestmark = pytest.mark.asyncio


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


def _make_pipeline(monkeypatch: pytest.MonkeyPatch) -> ResearchPipeline:
    monkeypatch.setattr("deeptutor.agents.research.pipeline.get_llm_config", lambda: _FakeLLM())
    monkeypatch.setattr(
        "deeptutor.agents.research.pipeline.get_tool_registry", lambda: _FakeRegistry()
    )
    return ResearchPipeline(language="en", runtime_config={})


async def test_report_title_is_separated_before_the_streamed_introduction(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """A heading needs a blank line *before* the intro begins streaming.

    The old ordering emitted the separator only after ``_write_intro`` had
    already streamed ``## 1. Introduction``. Markdown then treated it as part
    of the H1: ``# Title## 1. Introduction``.
    """

    pipeline = _make_pipeline(monkeypatch)
    stream = StreamBus()

    async def fake_outline(self, **_kwargs):
        return ReportOutline(title="Report title", sections=())

    async def fake_intro(self, *, stream, **_kwargs):
        await stream.content("## 1. Introduction", stage="reporting")
        return "## 1. Introduction"

    async def fake_conclusion(self, *, stream, **_kwargs):
        await stream.content("## 2. Conclusion", stage="reporting")
        return "## 2. Conclusion"

    pipeline._gen_report_outline = types.MethodType(fake_outline, pipeline)
    pipeline._write_intro = types.MethodType(fake_intro, pipeline)
    pipeline._write_conclusion = types.MethodType(fake_conclusion, pipeline)

    await pipeline._write_report(
        topic="topic",
        blocks=[],
        citations=CitationManager("test-report", cache_dir=tmp_path),
        stream=stream,
        client=None,
    )

    live_content = "".join(
        event.content for event in stream._history if event.type.value == "content"
    )
    assert live_content.startswith("# Report title\n\n## 1. Introduction")


async def test_failed_report_section_names_unwritten_parts_without_provider_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    stream = StreamBus()

    async def fake_outline(self, **_kwargs):
        return ReportOutline(
            title="Report title",
            sections=(
                ReportSectionPlan("S1", "First topic", "", ()),
                ReportSectionPlan("S2", "Second topic", "", ()),
            ),
        )

    async def fake_intro(self, *, stream, **_kwargs):
        await stream.content("## 1. Introduction", stage="reporting")
        return "## 1. Introduction"

    async def fake_section(self, *, section_index, stream, **_kwargs):
        if section_index == 2:
            raise RuntimeError("provider secret detail")
        await stream.content("## 2. First topic", stage="reporting")
        return "## 2. First topic"

    pipeline._gen_report_outline = types.MethodType(fake_outline, pipeline)
    pipeline._write_intro = types.MethodType(fake_intro, pipeline)
    pipeline._write_section = types.MethodType(fake_section, pipeline)

    with pytest.raises(IncompleteReportError) as failure:
        await pipeline._write_report(
            topic="topic",
            blocks=[],
            citations=CitationManager("test-report", cache_dir=tmp_path),
            stream=stream,
            client=None,
        )
    await pipeline._emit_visible_failure(stream, failure.value)

    content = "".join(event.content for event in stream._history if event.type.value == "content")
    errors = "".join(event.content for event in stream._history if event.type.value == "error")
    assert "## 1. Introduction" in content
    assert "## 2. First topic" in content
    assert "3. Second topic" in content
    assert "4. Conclusion" in content
    assert "1. Introduction, 2. First topic" not in content
    assert "provider secret detail" not in content
    assert "RuntimeError: provider secret detail" in errors
    assert isinstance(failure.value.__cause__, RuntimeError)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
async def test_report_rejection_stops_at_first_request_and_shows_only_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path, status: int
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    pipeline._gen_report_outline = AsyncMock(return_value=ReportOutline("Title", ()))
    stream = StreamBus()
    detail = "1210: unsupported reasoning_effort; private request data"
    rejection: Exception = LLMAPIError(detail, status_code=status)
    if status == 422:
        # HTTP clients can expose the status on the response only.
        rejection = httpx.HTTPStatusError(
            detail,
            request=httpx.Request("POST", "https://example.org"),
            response=httpx.Response(422),
        )
    client = AsyncMock()
    client.chat.completions.create.side_effect = rejection

    with pytest.raises(IncompleteReportError) as failure:
        await pipeline._write_report(
            topic="topic",
            blocks=[],
            citations=CitationManager("test-report", cache_dir=tmp_path),
            stream=stream,
            client=client,
        )
    await pipeline._emit_visible_failure(stream, failure.value)

    client.chat.completions.create.assert_awaited_once()
    assert failure.value.__cause__ is rejection
    assert not any(event.metadata.get("report_retry") for event in stream._history)
    content = "".join(event.content for event in stream._history if event.type.value == "content")
    assert f"HTTP {status}" in content
    assert "1. Introduction, 2. Conclusion" in content
    assert detail not in content


async def test_report_step_does_not_replace_a_paused_operation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    pipeline._run_labeled_step = AsyncMock(side_effect=LLMOperationPaused("still running"))
    with pytest.raises(LLMOperationPaused):
        await pipeline._write_intro(
            topic="topic", outline=ReportOutline("Title", ()), stream=StreamBus(), client=None
        )
    pipeline._run_labeled_step.assert_awaited_once()


@pytest.mark.parametrize("status", [408, 409, 425, 429, 503, None])
async def test_report_step_still_retries_transient_provider_failures(
    monkeypatch: pytest.MonkeyPatch, status: int | None
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    body = _complete_section_body(2)
    pipeline._run_labeled_step = AsyncMock(
        side_effect=[
            LLMAPIError("temporary failure", status_code=status),
            LabeledStepResult(label=LABEL_SECTION, text=body, finish_reason="stop"),
        ]
    )
    result = await pipeline._stream_report_step(
        system_prompt="system",
        user_prompt="user",
        protocol=_PROTOCOL_REPORT_SECTION,
        stream=StreamBus(),
        client=None,
        label="Write section",
        call_id_root="test-transient-failure",
        max_tokens=1000,
    )
    assert result == body
    assert pipeline._run_labeled_step.await_count == 2


async def test_report_step_retries_an_idle_truncated_response_before_streaming(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An idle provider stream must not leak a partial section or count as success."""

    pipeline = _make_pipeline(monkeypatch)
    stream = StreamBus()
    attempts = 0

    async def fake_run_labeled_step(self, **_kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return LabeledStepResult(
                label=LABEL_SECTION,
                text="## 2. Partial section that stops in the middle",
                stream_idle_timeout=True,
            )
        return LabeledStepResult(
            label=LABEL_SECTION,
            text=(
                "## 2. Complete section\n\n"
                "This replacement is long enough to be a real report section, "
                "and it ends with a complete sentence."
            ),
            finish_reason="stop",
        )

    pipeline._run_labeled_step = types.MethodType(fake_run_labeled_step, pipeline)

    result = await pipeline._stream_report_step(
        system_prompt="system",
        user_prompt="user",
        protocol=_PROTOCOL_REPORT_SECTION,
        stream=stream,
        client=None,
        label="Write section",
        call_id_root="test-report-section",
        max_tokens=1000,
        extra_meta={"report_part": "section"},
    )

    live_content = "".join(
        event.content for event in stream._history if event.type.value == "content"
    )
    assert attempts == 2
    assert result == live_content
    assert "Partial section" not in live_content
    assert "Complete section" in live_content


async def test_report_retry_replays_reasoning_from_incomplete_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    requests: list[list[dict]] = []

    async def fake_run_labeled_step(self, **kwargs):
        requests.append([dict(message) for message in kwargs["messages"]])
        if len(requests) == 1:
            return LabeledStepResult(
                label=LABEL_SECTION,
                text="## 2. Partial section",
                finish_reason="length",
                reasoning_content="Plan the missing evidence.",
            )
        return LabeledStepResult(
            label=LABEL_SECTION,
            text=_complete_section_body(2),
            finish_reason="stop",
        )

    pipeline._run_labeled_step = types.MethodType(fake_run_labeled_step, pipeline)
    await pipeline._stream_report_step(
        system_prompt="system",
        user_prompt="user",
        protocol=_PROTOCOL_REPORT_SECTION,
        stream=StreamBus(),
        client=None,
        label="Write section",
        call_id_root="test-report-reasoning-replay",
        max_tokens=1000,
        expected_section_number=2,
    )

    assistant = next(message for message in requests[1] if message["role"] == "assistant")
    assert assistant["content"] == "``SECTION``\n## 2. Partial section"
    assert assistant["reasoning_content"] == "Plan the missing evidence."
    assert "incomplete or invalid" in requests[1][-1]["content"]


async def test_report_step_rejects_empty_success_after_all_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    stream = StreamBus()

    async def fake_run_labeled_step(self, **_kwargs):
        return LabeledStepResult(label=LABEL_SECTION, text="", finish_reason="stop")

    pipeline._run_labeled_step = types.MethodType(fake_run_labeled_step, pipeline)

    with pytest.raises(RuntimeError, match="incomplete"):
        await pipeline._stream_report_step(
            system_prompt="system",
            user_prompt="user",
            protocol=_PROTOCOL_REPORT_SECTION,
            stream=stream,
            client=None,
            label="Write section",
            call_id_root="test-empty-section",
            max_tokens=1000,
        )

    assert not [event for event in stream._history if event.type.value == "content"]


def _complete_section_body(number: int, title: str = "Complete section") -> str:
    return (
        f"## {number}. {title}\n\n"
        "This replacement is long enough to be a real report section, "
        "and it ends with a complete sentence."
    )


async def test_report_step_accepts_a_delayed_provider_finish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(labeled_step_module, "_FINAL_LABEL_IDLE_TIMEOUT_S", 0.01)
    monkeypatch.setattr(labeled_step_module, "get_stream_idle_timeout_seconds", lambda: 1.0)
    pipeline = _make_pipeline(monkeypatch)
    stream = StreamBus()
    body = _complete_section_body(4)

    async def provider_chunks():
        yield types.SimpleNamespace(
            choices=[
                types.SimpleNamespace(
                    delta=types.SimpleNamespace(content=f"``SECTION``\n{body}"),
                    finish_reason=None,
                )
            ]
        )
        await asyncio.sleep(0.05)
        yield types.SimpleNamespace(
            choices=[types.SimpleNamespace(delta=None, finish_reason="stop")]
        )

    create = AsyncMock(side_effect=lambda **_kwargs: provider_chunks())
    client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
    )
    result = await pipeline._stream_report_step(
        system_prompt="system",
        user_prompt="user",
        protocol=_PROTOCOL_REPORT_SECTION,
        stream=stream,
        client=client,
        label="Write section",
        call_id_root="test-delayed-finish",
        max_tokens=1000,
        expected_section_number=4,
    )

    live_content = "".join(
        event.content for event in stream._history if event.type.value == "content"
    )
    assert result == live_content == body
    assert create.await_count == 1


async def test_report_step_recovers_unclosed_section_fence_on_finished_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    stream = StreamBus()
    body = _complete_section_body(4)

    async def fake_run_labeled_step(self, **_kwargs):
        return LabeledStepResult(
            label=LABEL_UNKNOWN,
            text=f"```SECTION\n{body}",
            finish_reason="stop",
        )

    pipeline._run_labeled_step = types.MethodType(fake_run_labeled_step, pipeline)

    result = await pipeline._stream_report_step(
        system_prompt="system",
        user_prompt="user",
        protocol=_PROTOCOL_REPORT_SECTION,
        stream=stream,
        client=None,
        label="Write section",
        call_id_root="test-unclosed-section",
        max_tokens=1000,
        expected_section_number=4,
    )

    live_content = "".join(
        event.content for event in stream._history if event.type.value == "content"
    )
    assert result == live_content == body
    assert not result.startswith("`")


async def test_report_step_recovers_missing_label_when_heading_number_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    stream = StreamBus()
    body = _complete_section_body(4)

    async def fake_run_labeled_step(self, **_kwargs):
        return LabeledStepResult(label=LABEL_UNKNOWN, text=body, finish_reason="stop")

    pipeline._run_labeled_step = types.MethodType(fake_run_labeled_step, pipeline)

    result = await pipeline._stream_report_step(
        system_prompt="system",
        user_prompt="user",
        protocol=_PROTOCOL_REPORT_SECTION,
        stream=stream,
        client=None,
        label="Write section",
        call_id_root="test-heading-label",
        max_tokens=1000,
        expected_section_number=4,
    )

    assert result == body


async def test_report_step_rejects_missing_label_for_a_different_section_heading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    stream = StreamBus()

    async def fake_run_labeled_step(self, **_kwargs):
        return LabeledStepResult(
            label=LABEL_UNKNOWN,
            text=_complete_section_body(3),
            finish_reason="stop",
        )

    pipeline._run_labeled_step = types.MethodType(fake_run_labeled_step, pipeline)

    with pytest.raises(RuntimeError, match="expected SECTION label, got UNKNOWN"):
        await pipeline._stream_report_step(
            system_prompt="system",
            user_prompt="user",
            protocol=_PROTOCOL_REPORT_SECTION,
            stream=stream,
            client=None,
            label="Write section",
            call_id_root="test-wrong-heading",
            max_tokens=1000,
            expected_section_number=4,
        )

    assert not [event for event in stream._history if event.type.value == "content"]


@pytest.mark.parametrize("effort", ["low", "high", ""])
async def test_report_step_uses_conversation_reasoning_for_prose(
    monkeypatch: pytest.MonkeyPatch,
    effort: str,
) -> None:
    pipeline = _make_pipeline(monkeypatch)
    pipeline.reasoning_effort = effort
    stream = StreamBus()
    seen: dict[str, object] = {}

    async def fake_run_labeled_step(self, **kwargs):
        seen["reasoning_effort"] = kwargs.get("reasoning_effort")
        return LabeledStepResult(
            label=LABEL_SECTION,
            text=_complete_section_body(2),
            finish_reason="stop",
        )

    pipeline._run_labeled_step = types.MethodType(fake_run_labeled_step, pipeline)

    await pipeline._stream_report_step(
        system_prompt="system",
        user_prompt="user",
        protocol=_PROTOCOL_REPORT_SECTION,
        stream=stream,
        client=None,
        label="Write section",
        call_id_root="test-reasoning-off",
        max_tokens=1000,
        expected_section_number=2,
    )

    assert seen["reasoning_effort"] == effort

"""Regression for issue #3305 — trace labels that read as reasoning extraction.

Phase 2 (plan) and Phase 3 (quiz) receive the Phase 1 message buffer as a
markdown blob. Labelling that blob "Phase 1's full reasoning / full thought"
(the zh prompts likewise) reads to an Anthropic-backed provider as a request
for Claude's internal reasoning, so the whole quizzing phase is refused with a
``reasoning_extraction`` safeguard error. The trace *content*, the YAML keys and
the ``THINK`` / ``TOOL`` / ``FINISH`` protocol stay as they are — only the
labels must describe research notes and tool results.
"""

from __future__ import annotations

import pytest

from deeptutor.agents.question.pipeline import QuestionPipeline
from deeptutor.services.llm.config import LLMConfig

#: Labels that present the replayed trace as the model's own internal
#: reasoning. None of them may reach a prompt that embeds the trace.
SELF_REFERENTIAL_LABELS = (
    "full reasoning",
    "full thought",
    "— Thought",
    "完整推理",
    "完整思考",
    "—— 思考",
)

_TRACE_TEMPLATES = (
    "plan.system",
    "plan.user_template",
    "quiz_step.system",
    "quiz_step.user_template",
)

_LOOP_MESSAGES: list[dict[str, object]] = [
    {
        "role": "assistant",
        "content": "``TOOL``\nChecking the primary source.",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "web_search", "arguments": '{"query": "Newton"}'},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "call_1", "content": "SUMMARIZED TOOL RESULT"},
    {"role": "assistant", "content": "``THINK``\nThe remaining gap is friction."},
]


@pytest.fixture(autouse=True)
def _stub_llm_config(monkeypatch) -> None:
    """Prompt-label checks must not depend on a configured model catalog."""
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.get_llm_config",
        lambda: LLMConfig(model="test-model", api_key="test-key"),
    )


@pytest.fixture
def pipeline(request: pytest.FixtureRequest) -> QuestionPipeline:
    return QuestionPipeline(language=request.param)


@pytest.mark.parametrize("pipeline", ["en", "zh"], indirect=True)
def test_rendered_exploration_trace_is_not_labelled_as_reasoning(pipeline) -> None:
    trace = pipeline._render_exploration_trace(
        _LOOP_MESSAGES,
        finish_text="Here is what I found.",
    )

    # The trace still carries its content; only the wording may change.
    assert "SUMMARIZED TOOL RESULT" in trace
    assert "The remaining gap is friction." in trace
    assert "web_search" in trace

    for label in SELF_REFERENTIAL_LABELS:
        assert label not in trace


@pytest.mark.parametrize("pipeline", ["en", "zh"], indirect=True)
def test_iteration_thought_key_survives_with_a_step_number(pipeline) -> None:
    """``trace.iteration_thought`` is read by ``pipeline.py`` — the key, its
    ``{n}`` placeholder and the rendered numbering must stay intact."""
    raw = pipeline._t("trace.iteration_thought")
    assert raw
    assert "{n}" in raw
    assert "7" in pipeline._t("trace.iteration_thought", n=7)


@pytest.mark.parametrize("pipeline", ["en", "zh"], indirect=True)
def test_trace_bearing_templates_avoid_reasoning_labels(pipeline) -> None:
    for key in _TRACE_TEMPLATES:
        text = pipeline._t(key)
        assert text, f"{key} did not load"
        for label in SELF_REFERENTIAL_LABELS:
            assert label not in text, f"{key} still describes the trace as {label!r}"


@pytest.mark.parametrize("pipeline", ["en", "zh"], indirect=True)
def test_trace_sections_are_still_injected_into_plan_and_quiz(pipeline) -> None:
    """Guard against 'fixing' the labels by dropping the trace blocks."""
    for key in ("plan.user_template", "quiz_step.user_template"):
        assert "{exploration_trace}" in pipeline._t(key)
    assert pipeline._t("trace.iteration_tool_call")
    assert pipeline._t("trace.iteration_tool_result")
    assert pipeline._t("trace.finish_note")

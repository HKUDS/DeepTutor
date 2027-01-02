"""Unit tests for the new QuestionPipeline primitives.

These tests cover the pure helpers (plan parsing, payload normalization,
issue collection), structured per-question emission, and pipeline control
flow with stubbed LLM calls and a real StreamBus.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from deeptutor.agents.question.pipeline import (
    CALL_KIND_QUIZ_QUESTION,
    STAGE_QUIZZING,
    QuestionPipeline,
    QuizPair,
    QuizPlan,
    QuizTemplate,
)
from deeptutor.runtime.agentic import LabeledStepResult, LoopOutcome
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.reasoning_params import RETRY_REASONING_EFFORT

# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _stub_llm_config(monkeypatch) -> None:
    """Pipeline unit tests must not depend on a configured model catalog."""
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.get_llm_config",
        lambda: LLMConfig(model="test-model", api_key="test-key"),
    )


def _make_pipeline(language: str = "en") -> QuestionPipeline:
    """Build a pipeline with the stubbed LLM configuration."""
    return QuestionPipeline(language=language)


class _StubStreamBus:
    """Captures every emission for assertion. No event ordering checks
    beyond ``contents`` containing what we expect."""

    def __init__(self) -> None:
        # Instance attributes are kept distinct from the method names so the
        # methods don't get shadowed when ``progress``/``error`` are called.
        # (The original version named both the list and the method
        # ``progress``, which silently dropped every captured event.)
        self.contents: list[dict[str, Any]] = []
        self.progress_events: list[dict[str, Any]] = []
        self.error_events: list[dict[str, Any]] = []

    async def content(
        self,
        text: str,
        source: str = "",
        stage: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.contents.append(
            {"text": text, "source": source, "stage": stage, "metadata": metadata or {}}
        )

    async def progress(
        self,
        message: str,
        current: int = 0,
        total: int = 0,
        source: str = "",
        stage: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.progress_events.append(
            {
                "message": message,
                "source": source,
                "stage": stage,
                "metadata": metadata or {},
            }
        )

    async def error(
        self,
        message: str,
        source: str = "",
        stage: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.error_events.append(
            {"message": message, "source": source, "stage": stage, "metadata": metadata or {}}
        )


# ---------------------------------------------------------------------------
# Plan completeness
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "zh"])
@pytest.mark.parametrize(
    ("raw", "valid_count"),
    [
        pytest.param("", 0, id="empty-response"),
        pytest.param('{"templates": [', 0, id="truncated-json"),
        pytest.param('{"templates": [{"topic": "Algebra"}]}', 1, id="partial-plan"),
        pytest.param(
            '{"templates": [{"topic": "Algebra"}, {"topic": "algebra"}]}',
            1,
            id="duplicate-topics",
        ),
        pytest.param(
            '{"templates": [{"topic": "Algebra"}, {"topic": "Geometry"}]}',
            2,
            id="complete-plan",
        ),
    ],
)
def test_a_plan_with_no_templates_fails_and_a_short_one_proceeds(
    monkeypatch, language: str, raw: str, valid_count: int
) -> None:
    """Two different outcomes, told apart by whether a quiz can exist at all.

    No templates is not a small quiz, it is no quiz: phase 3 iterates the
    templates, so an empty plan used to ship a zero-question result with no
    error anywhere (#1318). Fewer templates than asked is a smaller quiz, and
    three real questions beat a failure — that case warns and continues.
    """
    from deeptutor.core.context import UnifiedContext
    from deeptutor.core.stream import StreamEventType
    from deeptutor.runtime.stream_bus import StreamBus

    pipeline = _make_pipeline(language)
    bus = StreamBus()
    context = UnifiedContext(user_message="quiz me", session_id="plan-test")
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.build_openai_client", lambda config: object()
    )
    monkeypatch.setattr(pipeline, "_prepare_pageindex_tools", AsyncMock())
    monkeypatch.setattr(pipeline, "_explore", AsyncMock(return_value=("", "exploration")))
    monkeypatch.setattr(
        pipeline,
        "_run_labeled_step",
        AsyncMock(return_value=LabeledStepResult(label="PLAN", text=raw)),
    )

    async def quiz_one(*, template: QuizTemplate, **kwargs: Any) -> QuizPair:
        return QuizPair(
            question_id=template.question_id,
            question=template.topic,
            question_type=template.question_type,
            correct_answer="42",
            explanation="A test answer.",
        )

    quiz = AsyncMock(side_effect=quiz_one)
    monkeypatch.setattr(pipeline, "_quiz_one", quiz)

    async def run():
        kwargs = dict(context=context, user_message="quiz me", num_questions=2, stream=bus)
        if valid_count == 0:
            with pytest.raises(RuntimeError) as exc:
                await pipeline.run(**kwargs)
            assert ("retry" if language == "en" else "重试") in str(exc.value)
        else:
            payload = await pipeline.run(**kwargs)
            assert payload["summary"]["success"] is True
        await bus.close()
        return [event async for event in bus.subscribe()]

    events = asyncio.run(run())
    if valid_count == 0:
        quiz.assert_not_awaited()
        assert any(event.type == StreamEventType.ERROR for event in events)
        assert not any(event.type == StreamEventType.RESULT for event in events)
    else:
        assert quiz.await_count == valid_count
        assert any(event.type == StreamEventType.RESULT for event in events)
        # A short plan still says so, so nobody reads the smaller quiz as the
        # one they asked for.
        warned = any(
            event.type == StreamEventType.CONTENT and str(valid_count) in (event.content or "")
            for event in events
        )
        assert warned or valid_count == 2


# ---------------------------------------------------------------------------
# parse_plan
# ---------------------------------------------------------------------------


def test_parse_plan_happy_path() -> None:
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "analysis": "mix of recall + applied",
            "templates": [
                {"topic": "Definition of X", "question_type": "choice", "difficulty": "easy"},
                {"topic": "Apply X to Y", "question_type": "written", "difficulty": "medium"},
            ],
        }
    )
    plan = pipeline._parse_plan(raw, requested=2, allowed_types=[], target_difficulty="")
    assert plan.analysis == "mix of recall + applied"
    assert [t.topic for t in plan.templates] == ["Definition of X", "Apply X to Y"]
    assert [t.question_id for t in plan.templates] == ["q_1", "q_2"]
    assert plan.templates[0].question_type == "choice"
    assert plan.templates[1].difficulty == "medium"


def test_parse_plan_dedupes_topics_case_insensitive() -> None:
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "templates": [
                {"topic": "Matrix Multiplication", "question_type": "written"},
                {"topic": "matrix multiplication", "question_type": "choice"},
                {"topic": "Eigenvalues", "question_type": "written"},
            ]
        }
    )
    plan = pipeline._parse_plan(raw, requested=3, allowed_types=[], target_difficulty="")
    assert len(plan.templates) == 2
    assert plan.templates[0].topic == "Matrix Multiplication"
    assert plan.templates[1].topic == "Eigenvalues"


def test_parse_plan_respects_user_specified_type_and_difficulty() -> None:
    """When ``allowed_types`` restricts the set to a single type, every
    template must use that type. Difficulty override behaves the same way."""
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "templates": [
                {"topic": "T1", "question_type": "choice", "difficulty": "easy"},
                {"topic": "T2", "question_type": "written", "difficulty": "hard"},
            ]
        }
    )
    plan = pipeline._parse_plan(
        raw, requested=2, allowed_types=["coding"], target_difficulty="medium"
    )
    assert all(t.question_type == "coding" for t in plan.templates)
    assert all(t.difficulty == "medium" for t in plan.templates)


def test_parse_plan_invalid_json_returns_empty() -> None:
    pipeline = _make_pipeline()
    plan = pipeline._parse_plan(
        "not even json", requested=3, allowed_types=[], target_difficulty=""
    )
    assert isinstance(plan, QuizPlan)
    assert plan.templates == []


def test_parse_plan_truncates_to_requested() -> None:
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "templates": [
                {"topic": f"T{i}", "question_type": "written", "difficulty": "easy"}
                for i in range(5)
            ]
        }
    )
    plan = pipeline._parse_plan(raw, requested=2, allowed_types=[], target_difficulty="")
    assert len(plan.templates) == 2


def test_parse_plan_enforces_per_type_counts() -> None:
    """A planner that ignores the per-type targets must not decide the quiz mix."""
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "templates": [
                {"topic": f"T{i}", "question_type": "choice", "difficulty": "easy"}
                for i in range(5)
            ]
        }
    )
    plan = pipeline._parse_plan(
        raw,
        requested=5,
        allowed_types=["choice", "fill_in_blank"],
        target_difficulty="",
        per_type_counts={"choice": 3, "fill_in_blank": 2},
    )
    assert [t.question_type for t in plan.templates] == [
        "choice",
        "choice",
        "choice",
        "fill_in_blank",
        "fill_in_blank",
    ]
    assert [t.topic for t in plan.templates] == [f"T{i}" for i in range(5)]
    assert all(t.difficulty == "easy" for t in plan.templates)


def test_parse_plan_keeps_types_that_already_match_counts() -> None:
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "templates": [
                {"topic": "A", "question_type": "coding"},
                {"topic": "B", "question_type": "choice"},
                {"topic": "C", "question_type": "choice"},
            ]
        }
    )
    plan = pipeline._parse_plan(
        raw,
        requested=3,
        allowed_types=["choice", "coding"],
        target_difficulty="",
        per_type_counts={"choice": 2, "coding": 1},
    )
    assert [t.question_type for t in plan.templates] == ["coding", "choice", "choice"]


# ---------------------------------------------------------------------------
# Payload normalization + issue collection
# ---------------------------------------------------------------------------


def test_normalize_choice_resolves_answer_text_to_key() -> None:
    template = QuizTemplate(question_id="q_1", topic="t", question_type="choice", difficulty="easy")
    payload = {
        "question": "What?",
        "options": {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta"},
        "correct_answer": "beta",
        "explanation": "because",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert normalized["correct_answer"] == "B"
    assert set(normalized["options"].keys()) == {"A", "B", "C", "D"}


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("B)", "B"),
        ("(B) Paris", "B"),
        ("B. Paris", "B"),
        ("B: Paris", "B"),
        ("B - Paris", "B"),
        ("B) Madrid", "B) Madrid"),
        ("Capital of France", "Capital of France"),
    ],
)
def test_normalize_choice_explicit_labels(answer: str, expected: str) -> None:
    template = QuizTemplate(question_id="q_1", topic="t", question_type="choice", difficulty="easy")
    payload = {
        "options": {"A": "Berlin", "B": "Paris", "C": "Madrid", "D": "Rome"},
        "correct_answer": answer,
    }
    result = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert result["correct_answer"] == expected


def test_normalize_choice_ambiguous_label_text_is_not_resolved() -> None:
    template = QuizTemplate(question_id="q_1", topic="t", question_type="choice", difficulty="easy")
    payload = {
        "options": {"A": "B) Madrid", "B": "Paris", "C": "Madrid", "D": "Rome"},
        "correct_answer": "B) Madrid",
    }
    result = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert result["correct_answer"] == "B) Madrid"
    assert "choice_correct_answer_must_be_option_key" in QuestionPipeline._collect_quiz_issues(
        template, result
    )


def test_collect_issues_choice_missing_keys() -> None:
    template = QuizTemplate(question_id="q_1", topic="t", question_type="choice", difficulty="easy")
    payload = {
        "question": "What?",
        "options": {"A": "x", "B": "y", "C": "z"},
        "correct_answer": "A",
        "explanation": "ok",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    issues = QuestionPipeline._collect_quiz_issues(template, normalized)
    assert "choice_options_must_be_a_to_d" in issues


def _choice_template() -> QuizTemplate:
    return QuizTemplate(
        question_id="q_1", topic="primes below 20", question_type="choice", difficulty="easy"
    )


def _multiple_select_template() -> QuizTemplate:
    return QuizTemplate(
        question_id="q_1", topic="t", question_type="multiple_select", difficulty="easy"
    )


def test_normalize_multiple_select_key_list_to_canonical() -> None:
    payload = {
        "question": "Which apply?",
        "options": {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta"},
        "correct_answer": ["C", "A"],
        "explanation": "because",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_multiple_select_template(), payload)
    assert normalized["correct_answer"] == "A,C"
    assert QuestionPipeline._collect_quiz_issues(_multiple_select_template(), normalized) == []


def test_normalize_multiple_select_compact_string() -> None:
    payload = {
        "question": "Which apply?",
        "options": {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta"},
        "correct_answer": "CA",
        "explanation": "because",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_multiple_select_template(), payload)
    assert normalized["correct_answer"] == "A,C"


@pytest.mark.parametrize(
    "options,correct_answer",
    [
        ({"A": "alpha", "B": "beta", "C": "gamma", "D": "delta"}, "A,C,E"),
        ({"A": "alpha", "B": "beta", "C": "gamma", "D": "delta"}, ["A", "C", "E"]),
        (
            {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta", "E": "epsilon"},
            "A,C,E",
        ),
    ],
)
def test_multiple_select_out_of_range_key_rejected(options, correct_answer) -> None:
    payload = {
        "question": "Which apply?",
        "options": options,
        "correct_answer": correct_answer,
        "explanation": "because",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_multiple_select_template(), payload)
    assert normalized["correct_answer"] == ""
    issues = QuestionPipeline._collect_quiz_issues(_multiple_select_template(), normalized)
    assert "multiple_select_correct_answer_must_be_option_keys" in issues


@pytest.mark.parametrize("correct_answer", ["A、C", "A，C", "A；C"])
def test_normalize_multiple_select_chinese_separators(correct_answer) -> None:
    payload = {
        "question": "Which apply?",
        "options": {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta"},
        "correct_answer": correct_answer,
        "explanation": "because",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_multiple_select_template(), payload)
    assert normalized["correct_answer"] == "A,C"
    assert QuestionPipeline._collect_quiz_issues(_multiple_select_template(), normalized) == []


@pytest.mark.parametrize(
    ("template_factory", "correct_answer", "issue"),
    [
        (_choice_template, "B", "choice_options_must_be_a_to_d"),
        (_multiple_select_template, "A,C", "multiple_select_options_must_be_a_to_d"),
    ],
)
@pytest.mark.parametrize(
    "options",
    [
        pytest.param(
            {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta", "E": "epsilon"},
            id="extra-e-key",
        ),
        pytest.param(
            {"A": "alpha", "A-extra": "replaced", "B": "beta", "C": "gamma", "D": "delta"},
            id="a-extra-overwrite",
        ),
        pytest.param(
            {"A": "alpha", "a": "replaced", "B": "beta", "C": "gamma", "D": "delta"},
            id="duplicate-normalized-key",
        ),
    ],
)
def test_normalize_rejects_unexpected_or_ambiguous_option_keys(
    options, template_factory, correct_answer, issue
) -> None:
    """Extra/ambiguous dict keys must fail validation (repair), never be
    silently discarded or overwrite an option's text."""
    payload = {
        "question": "Which apply?",
        "options": options,
        "correct_answer": correct_answer,
        "explanation": "because",
    }
    template = template_factory()
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert normalized["options"] is None
    assert issue in QuestionPipeline._collect_quiz_issues(template, normalized)


def test_collect_issues_multiple_select_single_key_rejected() -> None:
    payload = {
        "question": "Which apply?",
        "options": {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta"},
        "correct_answer": "A",
        "explanation": "because",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_multiple_select_template(), payload)
    issues = QuestionPipeline._collect_quiz_issues(_multiple_select_template(), normalized)
    assert "multiple_select_correct_answer_must_be_option_keys" in issues


def test_collect_issues_multiple_select_missing_option_keys() -> None:
    payload = {
        "question": "Which apply?",
        "options": {"A": "alpha", "B": "beta", "C": "gamma"},
        "correct_answer": "A,C",
        "explanation": "because",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_multiple_select_template(), payload)
    issues = QuestionPipeline._collect_quiz_issues(_multiple_select_template(), normalized)
    assert "multiple_select_options_must_be_a_to_d" in issues


@pytest.mark.parametrize(
    ("template_factory", "correct_answer"),
    [(_choice_template, "B"), (_multiple_select_template, "B,D")],
)
def test_normalize_labeled_option_list_to_a_to_d_object(template_factory, correct_answer) -> None:
    """Repair may carry ``["A: 14", ...]`` instead of the A–D object (#3810,
    adapted from #3813); complete uniquely labeled lists map for both
    ``choice`` and ``multiple_select``."""
    payload = {
        "question": "Which numbers are prime?",
        "options": ["A: 14", "B: 17", "C: 18", "D: 19"],
        "correct_answer": correct_answer,
        "explanation": "17 and 19 are prime.",
    }
    template = template_factory()
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert normalized["options"] == {"A": "14", "B": "17", "C": "18", "D": "19"}
    assert QuestionPipeline._collect_quiz_issues(template, normalized) == []


@pytest.mark.parametrize(
    ("template_factory", "correct_answer"),
    [(_choice_template, "B"), (_multiple_select_template, "B,D")],
)
@pytest.mark.parametrize(
    "options",
    [
        pytest.param(["A-14", "B-17", "C-18", "D-20"], id="hyphen-numeric"),
        pytest.param(["A-14", "B: 17", "C. 18", "D - 20"], id="mixed-separators"),
    ],
)
def test_normalize_labeled_option_list_hyphen_numeric(
    options, template_factory, correct_answer
) -> None:
    """``["A-14", ...]`` recovers on dev and must keep recovering here,
    alongside the colon-separated form."""
    payload = {
        "question": "Which numbers are prime?",
        "options": options,
        "correct_answer": correct_answer,
        "explanation": "17 is prime.",
    }
    template = template_factory()
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert normalized["options"] == {"A": "14", "B": "17", "C": "18", "D": "20"}
    assert QuestionPipeline._collect_quiz_issues(template, normalized) == []


@pytest.mark.parametrize(
    ("template_factory", "correct_answer"),
    [(_choice_template, "A"), (_multiple_select_template, "A,C")],
)
def test_normalize_labeled_text_option_list_hyphen_space(template_factory, correct_answer) -> None:
    """``["A- Paris", ...]`` is accepted on dev and must stay accepted for
    both option types, not just the numeric ``A-14`` form."""
    payload = {
        "question": "Which are capitals?",
        "options": ["A- Paris", "B- London", "C- Rome", "D- Berlin"],
        "correct_answer": correct_answer,
        "explanation": "Paris and Rome are capitals.",
    }
    template = template_factory()
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert normalized["options"] == {
        "A": "Paris",
        "B": "London",
        "C": "Rome",
        "D": "Berlin",
    }
    assert QuestionPipeline._collect_quiz_issues(template, normalized) == []


@pytest.mark.parametrize(
    ("template_factory", "correct_answer"),
    [(_choice_template, "A"), (_multiple_select_template, "A,C")],
)
@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(
            '{"question": "Which apply?", "options": {"A": "original", '
            '"B": "beta", "C": "gamma", "D": "delta", "A": "replacement"}, '
            '"correct_answer": "ANSWER", "explanation": "because"}',
            id="bare-json",
        ),
        pytest.param(
            '```json\n{"question": "Which apply?", "options": {"A": "original", '
            '"B": "beta", "C": "gamma", "D": "delta", "A": "replacement"}, '
            '"correct_answer": "ANSWER", "explanation": "because"}\n```',
            id="fenced-json",
        ),
        pytest.param(
            'Here is the question: {"question": "Which apply?", "options": '
            '{"A": "original", "B": "beta", "C": "gamma", "D": "delta", '
            '"A": "replacement"}, "correct_answer": "ANSWER", '
            '"explanation": "because"} hope that helps',
            id="trailing-prose",
        ),
    ],
)
def test_parse_duplicate_json_key_triggers_repair(raw, template_factory, correct_answer) -> None:
    """An exact duplicate key in the raw reply must not silently overwrite
    an option: the item is flagged so validation sends it to repair."""
    template = template_factory()
    payload = QuestionPipeline._parse_quiz_payload(raw.replace("ANSWER", correct_answer))
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert "duplicate_json_keys" in QuestionPipeline._collect_quiz_issues(template, normalized)


def test_parse_clean_json_has_no_duplicate_flag() -> None:
    raw = (
        '{"question": "Which apply?", "options": {"A": "alpha", "B": "beta", '
        '"C": "gamma", "D": "delta"}, "correct_answer": "A,C", '
        '"explanation": "because"}'
    )
    template = _multiple_select_template()
    normalized = QuestionPipeline._normalize_quiz_payload(
        template, QuestionPipeline._parse_quiz_payload(raw)
    )
    assert QuestionPipeline._collect_quiz_issues(template, normalized) == []


def test_echoed_duplicate_marker_does_not_invalidate_clean_payload() -> None:
    """The internal duplicate-key marker is diagnostics, not model payload:
    a reply that merely echoes the field name (no actual duplicate keys)
    must not be flagged."""
    raw = (
        '{"question": "Which apply?", "options": {"A": "2", "B": "4", '
        '"C": "5", "D": "6"}, "correct_answer": "A,C", '
        '"explanation": "2 and 5 are prime.", '
        '"__duplicate_json_keys__": ["A"]}'
    )
    template = _multiple_select_template()
    payload = QuestionPipeline._parse_quiz_payload(raw)
    assert "__duplicate_json_keys__" not in payload
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert QuestionPipeline._collect_quiz_issues(template, normalized) == []


@pytest.mark.parametrize(
    "options",
    [
        pytest.param(["14", "17", "18", "20"], id="unlabeled"),
        pytest.param(["A-extra", "B: 17", "C: 18", "D: 20"], id="a-extra-ambiguous"),
        pytest.param(["A: 14", "B: 17", "C: 18"], id="missing-d"),
        pytest.param(["A: 14", "A: 17", "B: 18", "C: 20"], id="duplicate-key"),
        pytest.param(["A: 14", "B: 17", "C: 18", "D: 20", "E: 21"], id="extra-option"),
        pytest.param(["A: 14", "B: 17", "C: 18", "D: "], id="empty-value"),
        pytest.param(["A: 14", "B: 17", "C: 18", 20], id="non-string-entry"),
        pytest.param(["A- Paris", "A- Lyon", "B- London", "C- Rome"], id="duplicate-text-label"),
        pytest.param(["A- Paris", "B- London", "C- Rome"], id="incomplete-text-list"),
        pytest.param(
            ["A- Paris", "B- London", "C- Rome", "D- Berlin", "E- Madrid"],
            id="extra-text-option",
        ),
    ],
)
@pytest.mark.parametrize(
    ("template_factory", "correct_answer", "issue"),
    [
        (_choice_template, "B", "choice_options_must_be_a_to_d"),
        (_multiple_select_template, "B,D", "multiple_select_options_must_be_a_to_d"),
    ],
)
def test_normalize_rejects_non_canonical_option_lists(
    options, template_factory, correct_answer, issue
) -> None:
    """Only a complete, uniquely labeled A–D list maps; arbitrary arrays
    stay invalid for both option types."""
    payload = {
        "question": "Which numbers are prime?",
        "options": options,
        "correct_answer": correct_answer,
        "explanation": "17 is prime.",
    }
    template = template_factory()
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert normalized["options"] is None
    assert issue in QuestionPipeline._collect_quiz_issues(template, normalized)


@pytest.mark.parametrize(
    ("language", "array_rule"),
    [
        ("en", "Never write ``options`` as an array/list"),
        ("zh", "**不要**把 ``options`` 写成数组/列表"),
    ],
)
def test_repair_prompt_spells_out_options_object(language, array_rule) -> None:
    """Repair prompt shows A–D object shape and keeps multiple_select."""
    pipeline = _make_pipeline(language)
    prompt = pipeline._prompts["repair"]["system"]
    assert '"options": {"A": "...", "B": "...", "C": "...", "D": "..."}' in prompt
    assert array_rule in prompt
    assert "multiple_select" in prompt


def test_collect_issues_written_must_not_have_options() -> None:
    template = QuizTemplate(
        question_id="q_1", topic="t", question_type="written", difficulty="medium"
    )
    payload = {
        "question": "Explain X.",
        "options": {"A": "x", "B": "y", "C": "z", "D": "w"},
        "correct_answer": "Because…",
        "explanation": "ok",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    # Normalization strips options for non-choice types — so the issue surfaces
    # only when the LLM emits a choice-looking shape (single A-D answer key)
    # AND options got stripped during normalization. Here options are stripped
    # so the structural issue disappears; what remains is the answer-key smell.
    assert normalized["options"] is None
    issues = QuestionPipeline._collect_quiz_issues(template, normalized)
    assert issues == []  # answer text "Because…" is not a single A-D key


def test_collect_issues_written_answer_looks_like_key() -> None:
    template = QuizTemplate(
        question_id="q_1", topic="t", question_type="written", difficulty="medium"
    )
    payload = {
        "question": "Which is right?",
        "correct_answer": "B",
        "explanation": "ok",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    issues = QuestionPipeline._collect_quiz_issues(template, normalized)
    assert "non_choice_correct_answer_looks_like_option_key" in issues


def test_collect_issues_missing_fields() -> None:
    template = QuizTemplate(
        question_id="q_1", topic="t", question_type="written", difficulty="medium"
    )
    payload: dict[str, Any] = {"question": "  ", "correct_answer": "", "explanation": ""}
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    issues = QuestionPipeline._collect_quiz_issues(template, normalized)
    assert {"missing_question", "missing_correct_answer", "missing_explanation"} <= set(issues)


def _fill_in_blank_template() -> QuizTemplate:
    return QuizTemplate(
        question_id="q_1", topic="t", question_type="fill_in_blank", difficulty="medium"
    )


def test_collect_issues_fill_in_blank_single_blank_passes() -> None:
    payload = {
        "question": "2 + 3 = ____",
        "correct_answer": "5",
        "explanation": "2 + 3 = 5.",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_fill_in_blank_template(), payload)
    assert QuestionPipeline._collect_quiz_issues(_fill_in_blank_template(), normalized) == []


def test_collect_issues_fill_in_blank_multiple_blanks_flagged() -> None:
    """One answer key can never match several blanks, so the payload is
    reported for repair instead of passing as valid (#4167)."""
    payload = {
        "question": "2 + 3 = ____ and 2 * 3 = ____",
        "correct_answer": "5",
        "explanation": "2 + 3 = 5 and 2 * 3 = 6.",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_fill_in_blank_template(), payload)
    issues = QuestionPipeline._collect_quiz_issues(_fill_in_blank_template(), normalized)
    assert "fill_in_blank_question_must_contain_single_blank" in issues


def test_collect_issues_fill_in_blank_missing_blank_token_unchanged() -> None:
    payload = {
        "question": "2 + 3 = ?",
        "correct_answer": "5",
        "explanation": "2 + 3 = 5.",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(_fill_in_blank_template(), payload)
    issues = QuestionPipeline._collect_quiz_issues(_fill_in_blank_template(), normalized)
    assert "fill_in_blank_question_must_contain_blank_token" in issues
    assert "fill_in_blank_question_must_contain_single_blank" not in issues


# ---------------------------------------------------------------------------
# _emit_quiz_question — structured event shape
# ---------------------------------------------------------------------------


def test_emit_quiz_question_structures_metadata() -> None:
    pipeline = _make_pipeline()
    bus = _StubStreamBus()
    qa_pair = QuizPair(
        question_id="q_2",
        question="Solve x.",
        question_type="written",
        correct_answer="42",
        explanation="because",
        topic="algebra",
        difficulty="easy",
    )
    asyncio.run(pipeline._emit_quiz_question(stream=bus, qa_pair=qa_pair, index=1, total=3))
    assert len(bus.contents) == 1
    event = bus.contents[0]
    assert event["source"] == "deep_question"
    assert event["stage"] == STAGE_QUIZZING
    meta = event["metadata"]
    assert meta["call_kind"] == CALL_KIND_QUIZ_QUESTION
    assert meta["trace_role"] == "quiz_question"
    assert meta["question_index"] == 1
    assert meta["total_questions"] == 3
    # qa_pair is the structured payload the frontend reads to render the card
    assert meta["qa_pair"]["question_id"] == "q_2"
    assert meta["qa_pair"]["question_type"] == "written"


# ---------------------------------------------------------------------------
# Quiz history loader integration with the sqlite store
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_sqlite_store(tmp_path: Path):
    """Spin up an isolated SQLite session store + force the global getter
    to return it for the duration of the test."""
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    store = SQLiteSessionStore(db_path=tmp_path / "session.db")
    with patch(
        "deeptutor.services.session.sqlite_store.get_sqlite_session_store",
        return_value=store,
    ):
        yield store


def test_history_loader_returns_session_scoped_entries(tmp_sqlite_store) -> None:
    """Insert two sessions' worth of quiz answers; loader returns only the
    target session's entries, oldest first, with is_correct=None when the
    learner never answered."""
    from deeptutor.agents.question.history import load_session_quiz_history

    store = tmp_sqlite_store

    async def setup() -> None:
        await store.create_session(session_id="s1", title="quiz session")
        await store.create_session(session_id="s2", title="other session")
        await store.upsert_notebook_entries(
            "s1",
            [
                {
                    "turn_id": "t1",
                    "question_id": "q_1",
                    "question": "What is 2+2?",
                    "question_type": "written",
                    "options": {},
                    "correct_answer": "4",
                    "explanation": "addition",
                    "difficulty": "easy",
                    "user_answer": "4",
                    "is_correct": True,
                },
                {
                    "turn_id": "t1",
                    "question_id": "q_2",
                    "question": "What is 3*3?",
                    "question_type": "written",
                    "options": {},
                    "correct_answer": "9",
                    "explanation": "multiplication",
                    "difficulty": "easy",
                    "user_answer": "8",
                    "is_correct": False,
                },
                {
                    "turn_id": "t2",
                    "question_id": "q_3",
                    "question": "What is e^0?",
                    "question_type": "written",
                    "options": {},
                    "correct_answer": "1",
                    "explanation": "exp",
                    "difficulty": "medium",
                    # Unanswered: empty user_answer + is_correct=False (default)
                    "user_answer": "",
                    "is_correct": False,
                },
            ],
        )
        await store.upsert_notebook_entries(
            "s2",
            [
                {
                    "turn_id": "t99",
                    "question_id": "q_1",
                    "question": "OTHER SESSION should not leak",
                    "question_type": "written",
                    "correct_answer": "x",
                    "explanation": "x",
                    "user_answer": "x",
                    "is_correct": True,
                }
            ],
        )

    asyncio.run(setup())

    entries = asyncio.run(load_session_quiz_history("s1"))
    questions = [e.question for e in entries]
    assert "OTHER SESSION should not leak" not in questions
    assert questions == ["What is 2+2?", "What is 3*3?", "What is e^0?"]  # chronological
    assert entries[0].is_correct is True
    assert entries[1].is_correct is False
    # Unanswered entry: user_answer was empty, so loader surfaces None
    # (so the prompt renders "unknown" instead of misleadingly "incorrect").
    assert entries[2].is_correct is None
    assert entries[2].user_answer == ""


def test_history_loader_returns_empty_for_unknown_session(tmp_sqlite_store) -> None:
    from deeptutor.agents.question.history import load_session_quiz_history

    entries = asyncio.run(load_session_quiz_history(""))
    assert entries == []
    entries = asyncio.run(load_session_quiz_history("does-not-exist"))
    assert entries == []


# ---------------------------------------------------------------------------
# Tool wiring — regression for the bug where _current_context was None
# at schema-build time, leaving the model with no native tool schemas and
# causing it to improvise fake ``tool_calls`` JSON inside the THINK body.
# ---------------------------------------------------------------------------


def test_tool_schemas_populated_when_kb_attached() -> None:
    """With a KB attached, ``rag`` must be auto-mounted and the tool
    schemas the LLM receives must include it with the right ``kb_name``
    enum. A regression here means the explore loop runs schema-less and
    the model fakes tool calls in text."""
    from deeptutor.core.context import UnifiedContext

    pipeline = QuestionPipeline(
        language="en",
        kb_name="demo-kb",
        enabled_tools=["web_search"],
    )
    ctx = UnifiedContext(
        user_message="test",
        session_id="s1",
        metadata={},
        enabled_tools=["web_search"],
        knowledge_bases=["demo-kb"],
    )

    resolved = pipeline._resolved_tools(ctx)
    assert "rag" in resolved
    assert "web_search" in resolved
    assert pipeline._use_native_tools(ctx) is True

    schemas = pipeline._build_llm_tool_schemas(ctx)
    names = [s["function"]["name"] for s in schemas if isinstance(s, dict)]
    assert "rag" in names
    assert "web_search" in names

    rag = next(s for s in schemas if s.get("function", {}).get("name") == "rag")
    kb_schema = rag["function"]["parameters"]["properties"].get("kb_name", {})
    assert kb_schema.get("enum") == ["demo-kb"], (
        "kb_name enum must be populated so the model can't hallucinate"
    )


def test_use_native_tools_false_when_no_tools_resolved() -> None:
    """If the registry returns no tools for this turn (rare — e.g. user
    has every tool disabled), ``_use_native_tools`` must return False so
    we don't pass an empty tools array while the prompt still mentions
    tools. Otherwise the model invents calls in text."""
    from deeptutor.core.context import UnifiedContext

    pipeline = _make_pipeline()
    pipeline.kb_name = None
    ctx = UnifiedContext(
        user_message="test",
        session_id="s1",
        metadata={},
        enabled_tools=[],
        knowledge_bases=[],
    )

    # web_fetch / github / ask_user are always auto-mounted, so we still
    # expect _use_native_tools True under the default registry. The point
    # of this regression is the *guard*: the function inspects resolved
    # tools at all, not just binding/model — so an empty tool list won't
    # silently pass through.
    if pipeline._resolved_tools(ctx):
        assert pipeline._use_native_tools(ctx) is True
    else:  # pragma: no cover — only reachable in stripped registries
        assert pipeline._use_native_tools(ctx) is False


def test_unconfigured_generation_tools_are_not_exposed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Question mode must not advertise media tools that cannot run."""
    from deeptutor.agents.question import pipeline as pipeline_module
    from deeptutor.core.context import UnifiedContext

    class _CatalogService:
        @staticmethod
        def load() -> dict[str, Any]:
            return {}

        @staticmethod
        def get_active_model(_catalog: dict[str, Any], _service: str) -> dict[str, Any]:
            return {}

    monkeypatch.setattr(
        pipeline_module,
        "compose_enabled_tools",
        lambda **_kwargs: ["imagegen", "videogen", "workspace_list"],
    )
    monkeypatch.setattr(QuestionPipeline, "_pageindex_tool_names", lambda _self: [])
    monkeypatch.setattr(
        "deeptutor.services.config.model_catalog.get_model_catalog_service",
        lambda: _CatalogService(),
    )

    pipeline = _make_pipeline()
    resolved = pipeline._resolved_tools(UnifiedContext(user_message="test"))

    assert resolved == ["workspace_list"]


# ---------------------------------------------------------------------------
# Mimic mode — templates_override path
# ---------------------------------------------------------------------------


def test_reference_block_renders_for_mimic_templates() -> None:
    """mimic templates expose their original exam-paper question + answer
    so the quiz step can shadow / paraphrase the source. custom templates
    get the no-reference placeholder instead, so the model knows to
    invent the stem."""
    pipeline = _make_pipeline()

    custom = QuizTemplate(
        question_id="q_1", topic="t", question_type="written", difficulty="medium"
    )
    block_custom = pipeline._render_reference_block(custom)
    assert "no reference" in block_custom.lower() or block_custom.startswith("(")

    mimic = QuizTemplate(
        question_id="q_1",
        topic="t",
        question_type="written",
        difficulty="medium",
        source="mimic",
        reference_question="Prove that the eigenvalues of a Hermitian matrix are real.",
        reference_answer="Use ⟨Ax, x⟩ = ⟨x, Ax⟩ …",
    )
    block_mimic = pipeline._render_reference_block(mimic)
    assert "Reference question" in block_mimic
    assert "Hermitian" in block_mimic
    assert "Reference answer" in block_mimic


def test_build_result_payload_mode_mimic() -> None:
    """``is_mimic=True`` flips the envelope's ``mode`` + ``summary.source``
    so the frontend / notebook layer can distinguish topic-driven from
    exam-driven quizzes. Without this, mimic results were indistinguishable
    from custom and the analytics rolled them together."""
    pipeline = _make_pipeline()
    plan = QuizPlan(
        analysis="from-exam",
        templates=[
            QuizTemplate(
                question_id="q_1",
                topic="Hermitian eigenvalues",
                question_type="written",
                difficulty="medium",
                source="mimic",
                reference_question="ref Q",
                reference_answer="ref A",
            )
        ],
    )
    qa = QuizPair(
        question_id="q_1",
        question="Prove …",
        question_type="written",
        correct_answer="…",
        explanation="…",
        topic="Hermitian eigenvalues",
        difficulty="medium",
    )

    payload_mimic = pipeline._build_result_payload(plan, [qa], is_mimic=True)
    assert payload_mimic["mode"] == "mimic"
    assert payload_mimic["summary"]["source"] == "exam"
    # source / reference fields ride along on the template snapshot for
    # downstream consumers that want to render "from exam paper" badges.
    assert payload_mimic["summary"]["templates"][0]["source"] == "mimic"
    assert payload_mimic["summary"]["templates"][0]["reference_question"] == "ref Q"

    payload_custom = pipeline._build_result_payload(plan, [qa], is_mimic=False)
    assert payload_custom["mode"] == "custom"
    assert payload_custom["summary"]["source"] == "topic"


def test_run_with_templates_override_skips_explore_and_plan(monkeypatch) -> None:
    """``templates_override`` is the mimic-mode hook: when provided, the
    pipeline must jump straight to the quiz phase. This guards against a
    refactor accidentally re-enabling the explore / plan calls for mimic
    (which would burn extra LLM rounds and clobber the planner-fixed
    template list with one the LLM invented).

    We patch out ``_explore``, ``_plan``, ``_quiz_one``, and ``stream.result``
    so we can inspect *which* phases ran without the LLM client touching
    the network.
    """
    from deeptutor.core.context import UnifiedContext

    pipeline = QuestionPipeline(language="en")
    ctx = UnifiedContext(
        user_message="please quiz me",
        session_id="s1",
        metadata={},
        enabled_tools=[],
        knowledge_bases=[],
    )

    explore_calls: list[None] = []
    plan_calls: list[None] = []
    quiz_calls: list[QuizTemplate] = []

    async def _fake_explore(**kwargs: Any) -> str:
        explore_calls.append(None)
        return "should not run"

    async def _fake_plan(**kwargs: Any) -> QuizPlan:
        plan_calls.append(None)
        return QuizPlan(analysis="", templates=[])

    async def _fake_quiz_one(*, template: QuizTemplate, **kwargs: Any) -> QuizPair:
        quiz_calls.append(template)
        return QuizPair(
            question_id=template.question_id,
            question=template.reference_question or template.topic,
            question_type=template.question_type,
            correct_answer="A",
            explanation="…",
            topic=template.topic,
            difficulty=template.difficulty,
        )

    async def _fake_emit(**kwargs: Any) -> None:
        return None

    from contextlib import asynccontextmanager

    bus = _StubStreamBus()

    @asynccontextmanager
    async def _fake_stage(*args: Any, **kwargs: Any):
        yield None

    async def _fake_result(payload: dict[str, Any], **kwargs: Any) -> None:
        bus.contents.append({"text": "result", "metadata": payload})

    bus.stage = _fake_stage  # type: ignore[attr-defined]
    bus.result = _fake_result  # type: ignore[attr-defined]

    monkeypatch.setattr(pipeline, "_explore", _fake_explore)
    monkeypatch.setattr(pipeline, "_plan", _fake_plan)
    monkeypatch.setattr(pipeline, "_quiz_one", _fake_quiz_one)
    monkeypatch.setattr(pipeline, "_emit_quiz_question", _fake_emit)
    # build_openai_client tries to materialise a real client; stub it.
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.build_openai_client",
        lambda config: object(),
    )

    templates = [
        QuizTemplate(
            question_id="q_1",
            topic="ref topic 1",
            question_type="written",
            difficulty="medium",
            source="mimic",
            reference_question="Q1?",
            reference_answer="A1",
        ),
        QuizTemplate(
            question_id="q_2",
            topic="ref topic 2",
            question_type="written",
            difficulty="medium",
            source="mimic",
            reference_question="Q2?",
            reference_answer="A2",
        ),
    ]

    payload = asyncio.run(
        pipeline.run(
            context=ctx,
            user_message="please quiz me",
            num_questions=2,
            templates_override=templates,
            stream=bus,
        )
    )

    assert explore_calls == [], "explore must NOT run when templates_override is set"
    assert plan_calls == [], "plan must NOT run when templates_override is set"
    assert [t.question_id for t in quiz_calls] == ["q_1", "q_2"]
    assert payload["mode"] == "mimic"
    assert payload["summary"]["source"] == "exam"
    assert payload["summary"]["template_count"] == 2


# ---------------------------------------------------------------------------
# Exploration trace rendering + protocol-label stripping
# ---------------------------------------------------------------------------


def test_strip_protocol_label_removes_only_leading_label() -> None:
    """The trace renderer feeds each assistant message through this helper.
    Only the leading protocol label should be stripped; later occurrences
    (e.g., the model referencing ``THINK`` inside its own prose) must stay
    so the rendered trace remains faithful."""
    assert (
        QuestionPipeline._strip_protocol_label(
            "``THINK``\nfirst I need to check ``TOOL`` mounting."
        )
        == "first I need to check ``TOOL`` mounting."
    )
    assert QuestionPipeline._strip_protocol_label("``FINISH``\nDone.") == "Done."
    assert QuestionPipeline._strip_protocol_label("no label here") == "no label here"


def test_render_exploration_trace_walks_messages_in_order() -> None:
    """Walks a synthetic post-initial message buffer and asserts the
    rendered markdown contains an iteration block per assistant THINK,
    one per tool_call, and one per role=tool result. The final FINISH
    block must appear last so downstream phases read the closing
    synthesis after the tool history."""
    pipeline = _make_pipeline()

    messages = [
        {"role": "assistant", "content": "``THINK``\nI should retrieve the topic."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_abc",
                    "type": "function",
                    "function": {
                        "name": "rag",
                        "arguments": json.dumps({"query": "eigenvalues", "kb_name": "demo"}),
                    },
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_abc",
            "content": "Eigenvalues are scalars λ where Av = λv. [source-1]",
        },
        {"role": "user", "content": "(protocol nudge — should be filtered)"},
        {"role": "assistant", "content": "``THINK``\nGood, I have grounding now."},
    ]

    rendered = pipeline._render_exploration_trace(
        messages, finish_text="I researched X; now let me generate 3 questions."
    )

    # Order: thought, tool call, tool result, thought, finish note. Find
    # each header's index and assert ascending order.
    indices = []
    for marker in [
        "Step 1 — Research note",
        "Iteration 2 — Tool call: rag",
        "Iteration 2 — Tool result (summarized): rag",
        "Step 3 — Research note",
        "Final exploration preface",
    ]:
        idx = rendered.find(marker)
        assert idx != -1, f"missing trace section: {marker!r}\n--- rendered ---\n{rendered}"
        indices.append(idx)
    assert indices == sorted(indices)

    # The protocol nudge (role=user) must NOT bleed into the trace.
    assert "protocol nudge" not in rendered
    # Tool call args block must include the query verbatim.
    assert "eigenvalues" in rendered
    # The leading ``THINK`` label must be stripped from rendered thoughts.
    assert "``THINK``" not in rendered
    # FINISH text is at the bottom.
    assert rendered.rstrip().endswith("I researched X; now let me generate 3 questions.")


def test_render_exploration_trace_empty_inputs_uses_marker() -> None:
    pipeline = _make_pipeline()
    rendered = pipeline._render_exploration_trace([], finish_text="")
    # The YAML's empty marker should surface so the planner prompt isn't
    # left with a dangling section header.
    assert rendered.strip().startswith("(")


# ---------------------------------------------------------------------------
# Runtime config wiring
# ---------------------------------------------------------------------------


def test_runtime_config_overrides_max_iterations_and_summarizer_tokens() -> None:
    """``QuestionPipeline.__init__`` must honor the runtime_config payload
    that ``DeepQuestionCapability`` builds via
    ``build_question_runtime_config``. A regression here means the
    capability's config-driven knobs silently do nothing."""
    pipeline = QuestionPipeline(
        language="en",
        runtime_config={
            "exploring": {
                "max_iterations": 12,
                "tool_summarizer": {"enabled": False, "max_tokens": 1234},
            }
        },
    )
    assert pipeline.max_explore_iterations == 12
    assert pipeline.tool_summarizer_enabled is False
    assert pipeline.tool_summarizer_max_tokens == 1234


def test_runtime_config_falls_back_to_defaults_when_missing() -> None:
    """A missing / empty ``exploring`` block must not crash __init__; the
    module-level defaults take over."""
    from deeptutor.agents.question.pipeline import DEFAULT_MAX_EXPLORE_ITERATIONS
    from deeptutor.services.config.loader import DEFAULT_QUESTION_PARAMS

    pipeline = QuestionPipeline(language="en", runtime_config={})
    assert pipeline.max_explore_iterations == DEFAULT_MAX_EXPLORE_ITERATIONS
    assert pipeline.tool_summarizer_enabled is True
    assert (
        pipeline.tool_summarizer_max_tokens
        == DEFAULT_QUESTION_PARAMS["tool_summarizer"]["max_tokens"]
    )


def test_build_question_runtime_config_reads_capabilities_section() -> None:
    from deeptutor.agents.question.request_config import (
        build_question_runtime_config,
    )

    rc = build_question_runtime_config(
        base_config={
            "capabilities": {
                "deep_question": {
                    "exploring": {
                        "max_iterations": 10,
                        "tool_summarizer": {"enabled": False, "max_tokens": 500},
                    }
                }
            }
        }
    )
    assert rc["exploring"]["max_iterations"] == 10
    assert rc["exploring"]["tool_summarizer"]["enabled"] is False
    assert rc["exploring"]["tool_summarizer"]["max_tokens"] == 500


def test_build_question_runtime_config_defaults_when_unconfigured() -> None:
    from deeptutor.agents.question.request_config import (
        build_question_runtime_config,
    )

    rc = build_question_runtime_config(base_config=None)
    assert rc["exploring"]["max_iterations"] == 8
    assert rc["exploring"]["tool_summarizer"]["enabled"] is True
    assert rc["exploring"]["tool_summarizer"]["max_tokens"] == 800


# ---------------------------------------------------------------------------
# Tool Summarizer — substitution + streaming
# ---------------------------------------------------------------------------


def test_summarize_tool_result_streams_chunks_and_returns_assembled_text() -> None:
    """The summarizer must:

    * Open a "Reflecting..." sub-trace node before streaming.
    * Emit each model chunk to ``stream.thinking`` (so the trace panel
      shows the compression happening live).
    * Return the assembled summary text for the host to substitute into
      the tool message buffer.

    Regression target: if the streaming loop ever broke (e.g., chunks
    weren't being appended), the host would silently swap the raw
    tool_result with an empty string downstream.
    """
    pipeline = _make_pipeline()
    bus = _StubStreamBus()
    # Capture thinking events too — the base stub only logs ``content`` /
    # ``progress`` / ``error``. Add ``thinking`` here.
    bus.thinking_events: list[dict[str, Any]] = []  # type: ignore[attr-defined]

    async def _thinking(text, source="", stage="", metadata=None):
        bus.thinking_events.append(  # type: ignore[attr-defined]
            {"text": text, "source": source, "stage": stage, "metadata": metadata or {}}
        )

    bus.thinking = _thinking  # type: ignore[assignment]

    # Build a minimal fake OpenAI client whose .chat.completions.create
    # returns an async iterator of fake chunks (each with a single content
    # delta), plus a trailing usage frame the summarizer ignores.
    class _Delta:
        def __init__(self, content: str | None) -> None:
            self.content = content

    class _Choice:
        def __init__(self, content: str | None) -> None:
            self.delta = _Delta(content)

    class _Chunk:
        def __init__(self, content: str | None, usage: Any = None) -> None:
            self.choices = [_Choice(content)] if content is not None else []
            self.usage = usage

    async def _stream_chunks():
        for piece in ["Eigenvalues are ", "scalars λ ", "where Av = λv."]:
            yield _Chunk(piece)
        # Trailing usage frame with no choices.
        yield _Chunk(None, usage=None)

    class _Completions:
        async def create(self, **kwargs):
            assert kwargs["stream"] is True
            return _stream_chunks()

    class _Chat:
        def __init__(self) -> None:
            self.completions = _Completions()

    class _FakeClient:
        def __init__(self) -> None:
            self.chat = _Chat()

    summary = asyncio.run(
        pipeline._summarize_tool_result(
            tool_name="rag",
            tool_result="<long raw rag result here>",
            iteration=1,
            stream=bus,
            client=_FakeClient(),
        )
    )

    assert summary == "Eigenvalues are scalars λ where Av = λv."
    # ``Reflecting...`` sub-trace opened (running) and closed (complete).
    states = [ev["metadata"].get("call_state") for ev in bus.progress_events]
    assert "running" in states
    assert "complete" in states
    # Each chunk became a ``thinking`` event with the reflecting trace_role.
    assert bus.thinking_events  # type: ignore[attr-defined]
    roles = {ev["metadata"].get("trace_role") for ev in bus.thinking_events}  # type: ignore[attr-defined]
    assert roles == {"reflection"}
    # Concatenated thinking text matches the returned summary.
    joined = "".join(ev["text"] for ev in bus.thinking_events)  # type: ignore[attr-defined]
    assert joined == summary


def test_summarize_tool_result_retries_without_stream_options_when_rejected() -> None:
    """Providers that reject ``stream_options`` must not lose the summary.

    Mirrors the retry in ``agent_loop`` / ``labeled_step``: the first call
    raises an "unknown parameter: stream_options" error, the summarizer
    retries once without it and still returns the summary.
    """
    pipeline = _make_pipeline()
    bus = _StubStreamBus()

    async def _thinking(text, source="", stage="", metadata=None):
        return None

    bus.thinking = _thinking  # type: ignore[assignment]

    class _Delta:
        content = "compressed"

    class _Choice:
        delta = _Delta()

    class _Chunk:
        choices = [_Choice()]
        usage = None

    async def _stream_chunks():
        yield _Chunk()

    calls: list[dict[str, Any]] = []

    class _Completions:
        async def create(self, **kwargs):
            calls.append(dict(kwargs))
            if "stream_options" in kwargs:
                raise ValueError("unknown parameter: stream_options")
            return _stream_chunks()

    class _Chat:
        completions = _Completions()

    class _FakeClient:
        chat = _Chat()

    summary = asyncio.run(
        pipeline._summarize_tool_result(
            tool_name="rag",
            tool_result="<long raw rag result here>",
            iteration=1,
            stream=bus,
            client=_FakeClient(),
        )
    )

    assert summary == "compressed"
    assert len(calls) == 2
    assert "stream_options" in calls[0]
    assert "stream_options" not in calls[1]


def test_summarize_tool_result_empty_input_returns_none() -> None:
    """No LLM call should fire for an empty/whitespace result — and the
    method must return None so the host keeps the original (empty) tool
    message instead of substituting nothing."""
    pipeline = _make_pipeline()
    bus = _StubStreamBus()

    class _DummyClient:
        pass

    result = asyncio.run(
        pipeline._summarize_tool_result(
            tool_name="rag",
            tool_result="   ",
            iteration=0,
            stream=bus,
            client=_DummyClient(),
        )
    )
    assert result is None
    # No streaming events at all — short-circuit before the model call.
    assert bus.progress_events == []


def test_explore_dispatch_skips_summarizer_for_non_ok_statuses_and_preserves_outcome_fields() -> (
    None
):
    """``_ExploreLoopHost.dispatch_tools`` must only summarize ``ok`` tool
    results and must preserve all ``DispatchOutcome`` fields including
    ``model_messages``, ``tool_metadata_by_id``, and ``tool_call_statuses``."""
    from deeptutor.agents.question.pipeline import _ExploreLoopHost
    from deeptutor.core.context import UnifiedContext
    from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
    from deeptutor.runtime.agentic.messages import with_transient_model_messages
    from deeptutor.runtime.registry.tool_registry import ToolRegistry
    from deeptutor.runtime.stream_bus import StreamBus

    class _StubTool(BaseTool):
        def __init__(self, name: str, result: ToolResult) -> None:
            self._name = name
            self._result = result

        @property
        def name(self) -> str:
            return self._name

        def get_definition(self) -> ToolDefinition:
            return ToolDefinition(
                name=self._name,
                description=f"stub {self._name}",
                parameters=[ToolParameter(name="query", type="string", description="q")],
            )

        async def execute(self, **kwargs: Any) -> ToolResult:
            return self._result

    image_part = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}
    registry = ToolRegistry()
    registry.register(
        _StubTool(
            "ok_tool",
            ToolResult(
                content="raw eigenvalue notes",
                metadata={"origin": "kb-1"},
                model_message={"role": "user", "content": [image_part]},
            ),
        )
    )
    registry.register(
        _StubTool("error_tool", ToolResult(content="KB timeout diagnostic", success=False))
    )
    registry.register(_StubTool("empty_str_tool", ToolResult(content="", success=True)))
    registry.register(_StubTool("whitespace_tool", ToolResult(content="   ", success=True)))

    pipeline = _make_pipeline()
    pipeline.registry = registry
    summarize_mock = AsyncMock(return_value="summarized ok")
    pipeline._summarize_tool_result = summarize_mock  # type: ignore[method-assign]

    stream = StreamBus()
    client = object()
    host = _ExploreLoopHost(
        pipeline=pipeline,
        stream=stream,
        context=UnifiedContext(user_message="quiz me on linear algebra"),
        client=client,
    )

    tool_calls = [
        {"id": " tc-ok ", "name": "ok_tool", "arguments": json.dumps({"query": "eigenvalues"})},
        {"id": "tc-dup", "name": "ok_tool", "arguments": json.dumps({"query": "eigenvalues"})},
        {"id": "tc-err", "name": "error_tool", "arguments": json.dumps({"query": "x"})},
        {"id": "tc-empty", "name": "empty_str_tool", "arguments": json.dumps({"query": "y"})},
        {"id": "tc-ws", "name": "whitespace_tool", "arguments": json.dumps({"query": "z"})},
    ]

    outcome = asyncio.run(host.dispatch_tools(iteration=1, tool_calls=tool_calls))

    summarize_mock.assert_awaited_once_with(
        tool_name="ok_tool",
        tool_result="raw eigenvalue notes",
        iteration=1,
        stream=stream,
        client=client,
    )

    msg_by_id = {m["tool_call_id"]: m for m in outcome.tool_messages}
    assert msg_by_id["tc-ok"]["content"] == "summarized ok"
    assert msg_by_id["tc-err"]["content"] == "KB timeout diagnostic"
    assert "duplicate" in msg_by_id["tc-dup"]["content"].lower()
    assert msg_by_id["tc-dup"]["content"] != "summarized ok"
    assert msg_by_id["tc-empty"]["content"] == pipeline._t("notices.empty_tool_result")
    assert msg_by_id["tc-ws"]["content"] == "   "

    assert outcome.tool_call_statuses == {
        "tc-ok": "ok",
        "tc-dup": "duplicate",
        "tc-err": "error",
        "tc-empty": "empty_content",
        "tc-ws": "empty_content",
    }
    assert outcome.tool_metadata_by_id == {"tc-ok": {"origin": "kb-1"}}
    assert len(outcome.model_messages) == 1
    assert outcome.model_messages[0]["_after_tool_call_id"] == "tc-ok"

    base_messages: list[dict[str, Any]] = [
        {"role": "assistant", "content": "", "tool_calls": [{"id": "tc-ok"}]},
        *outcome.tool_messages,
    ]
    base_snapshot = list(base_messages)
    merged = with_transient_model_messages(base_messages, outcome.model_messages)
    assert base_messages == base_snapshot
    assert len(merged) == len(base_messages) + 1
    assert merged[-1] == {"role": "user", "content": [image_part]}


def test_explore_dispatch_skips_summarizer_for_skipped_and_ambiguous_calls() -> None:
    """Calls exceeding ``MAX_PARALLEL_TOOL_CALLS`` (``skipped``) and calls
    with blank or colliding IDs (``ambiguous``) must bypass the summarizer."""
    from deeptutor.agents.question.pipeline import _ExploreLoopHost
    from deeptutor.core.context import UnifiedContext
    from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
    from deeptutor.runtime.agentic.tool_dispatch import MAX_PARALLEL_TOOL_CALLS
    from deeptutor.runtime.registry.tool_registry import ToolRegistry
    from deeptutor.runtime.stream_bus import StreamBus

    class _EchoTool(BaseTool):
        @property
        def name(self) -> str:
            return "echo_tool"

        def get_definition(self) -> ToolDefinition:
            return ToolDefinition(
                name="echo_tool",
                description="echo",
                parameters=[ToolParameter(name="query", type="string", description="q")],
            )

        async def execute(self, query: str = "", **kwargs: Any) -> ToolResult:
            return ToolResult(content=f"result:{query}", success=True)

    registry = ToolRegistry()
    registry.register(_EchoTool())

    pipeline = _make_pipeline()
    pipeline.registry = registry
    summarize_mock = AsyncMock(return_value="compressed")
    pipeline._summarize_tool_result = summarize_mock  # type: ignore[method-assign]

    host = _ExploreLoopHost(
        pipeline=pipeline,
        stream=StreamBus(),
        context=UnifiedContext(user_message="quiz"),
        client=object(),
    )

    # Part A: MAX_PARALLEL_TOOL_CALLS + 1 unique calls → last call is "skipped".
    overflow_calls = [
        {"id": f"tc-{i}", "name": "echo_tool", "arguments": json.dumps({"query": f"q{i}"})}
        for i in range(MAX_PARALLEL_TOOL_CALLS + 1)
    ]
    overflow_outcome = asyncio.run(host.dispatch_tools(iteration=1, tool_calls=overflow_calls))

    assert summarize_mock.await_count == MAX_PARALLEL_TOOL_CALLS
    skipped_id = f"tc-{MAX_PARALLEL_TOOL_CALLS}"
    assert overflow_outcome.tool_call_statuses[skipped_id] == "skipped"
    skipped_msg = next(m for m in overflow_outcome.tool_messages if m["tool_call_id"] == skipped_id)
    assert skipped_msg["content"] != "compressed"
    assert str(MAX_PARALLEL_TOOL_CALLS) in skipped_msg["content"]

    # Part B: colliding and blank IDs → all marked "ambiguous" and skipped.
    summarize_mock.reset_mock()
    ambiguous_calls = [
        {"id": "tc-clash", "name": "echo_tool", "arguments": json.dumps({"query": "a"})},
        {"id": " tc-clash ", "name": "echo_tool", "arguments": json.dumps({"query": "b"})},
        {"id": "", "name": "echo_tool", "arguments": json.dumps({"query": "c"})},
    ]
    ambiguous_outcome = asyncio.run(host.dispatch_tools(iteration=2, tool_calls=ambiguous_calls))

    summarize_mock.assert_not_awaited()
    assert set(ambiguous_outcome.tool_call_statuses.values()) == {"ambiguous"}
    assert [m["content"] for m in ambiguous_outcome.tool_messages] == [
        "result:a",
        "result:b",
        "result:c",
    ]


def test_explore_dispatch_preserves_fields_on_none_summary_and_backward_compat_statuses() -> None:
    """Verify three edge contracts:
    1. When the summarizer returns ``None``, raw content and all extra
       ``DispatchOutcome`` fields are preserved.
    2. When ``tool_call_statuses`` is omitted (empty), summarization still
       runs for backward compatibility with lightweight test doubles.
    3. Status lookup falls back to stripped ``tool_call_id`` when the
       status map stores stripped keys.
    """
    from deeptutor.agents.question.pipeline import _BaseLoopHost, _ExploreLoopHost
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.agentic.tool_dispatch import DispatchOutcome
    from deeptutor.runtime.stream_bus import StreamBus

    pipeline = _make_pipeline()
    host = _ExploreLoopHost(
        pipeline=pipeline,
        stream=StreamBus(),
        context=UnifiedContext(user_message="quiz"),
        client=object(),
    )

    # 1. Summarizer returns None → keep raw content & all DispatchOutcome fields.
    base_outcome_none = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "tc-1", "name": "rag", "content": "raw text"}
        ],
        model_messages=[{"role": "user", "content": [], "_after_tool_call_id": "tc-1"}],
        tool_metadata_by_id={"tc-1": {"k": "v"}},
        tool_call_statuses={"tc-1": "ok"},
    )
    none_mock = AsyncMock(return_value=None)
    pipeline._summarize_tool_result = none_mock  # type: ignore[method-assign]
    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome_none)):
        res_none = asyncio.run(
            host.dispatch_tools(
                iteration=1,
                tool_calls=[{"id": "tc-1", "name": "rag", "arguments": {}}],
            )
        )
    none_mock.assert_awaited_once()
    assert res_none.tool_messages[0]["content"] == "raw text"
    assert res_none.model_messages == base_outcome_none.model_messages
    assert res_none.tool_metadata_by_id == {"tc-1": {"k": "v"}}
    assert res_none.tool_call_statuses == {"tc-1": "ok"}

    # 2. Missing tool_call_statuses → backward-compatible summarization still runs.
    base_outcome_compat = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "tc-2", "name": "rag", "content": "compat text"}
        ],
    )
    compat_mock = AsyncMock(return_value="compat summary")
    pipeline._summarize_tool_result = compat_mock  # type: ignore[method-assign]
    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome_compat)):
        res_compat = asyncio.run(
            host.dispatch_tools(
                iteration=1,
                tool_calls=[{"id": "tc-2", "name": "rag", "arguments": {}}],
            )
        )
    compat_mock.assert_awaited_once()
    assert res_compat.tool_messages[0]["content"] == "compat summary"

    # 3. Stripped-ID status fallback skips non-summarizable status.
    base_outcome_ws = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": " tc-3 ", "name": "rag", "content": "err detail"}
        ],
        tool_call_statuses={"tc-3": "error"},
    )
    ws_mock = AsyncMock(return_value="should not run")
    pipeline._summarize_tool_result = ws_mock  # type: ignore[method-assign]
    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome_ws)):
        res_ws = asyncio.run(
            host.dispatch_tools(
                iteration=1,
                tool_calls=[{"id": " tc-3 ", "name": "rag", "arguments": {}}],
            )
        )
    ws_mock.assert_not_awaited()
    assert res_ws.tool_messages[0]["content"] == "err detail"
    assert res_ws.tool_call_statuses == {"tc-3": "error"}


# ---------------------------------------------------------------------------
# Tool Summarizer — timeout, stream cleanup, trace state, cancellation, truncation
# ---------------------------------------------------------------------------


def _make_thinking_bus() -> _StubStreamBus:
    bus = _StubStreamBus()
    bus.thinking_events: list[dict[str, Any]] = []  # type: ignore[attr-defined]

    async def _thinking(
        text: str,
        source: str = "",
        stage: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        bus.thinking_events.append(  # type: ignore[attr-defined]
            {"text": text, "source": source, "stage": stage, "metadata": metadata or {}}
        )

    bus.thinking = _thinking  # type: ignore[assignment]
    return bus


def _usage_frame(prompt: int, completion: int, total: int | None = None) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=(prompt + completion) if total is None else total,
    )


def _stream_chunk(
    content: str | None = None,
    *,
    finish_reason: str | None = None,
    usage: Any = None,
    empty_choices: bool = False,
) -> Any:
    from types import SimpleNamespace

    if empty_choices:
        return SimpleNamespace(choices=[], usage=usage)
    delta = SimpleNamespace(content=content)
    choice = SimpleNamespace(delta=delta, finish_reason=finish_reason)
    return SimpleNamespace(choices=[choice], usage=usage)


def _usage_snapshot(pipeline: QuestionPipeline) -> tuple[int, int, int, int]:
    return (
        pipeline.usage.calls,
        pipeline.usage.prompt_tokens,
        pipeline.usage.completion_tokens,
        pipeline.usage.total_tokens,
    )


def _usage_delta(
    before: tuple[int, int, int, int], after: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    return tuple(a - b for a, b in zip(after, before))  # type: ignore[return-value]


def _seed_baseline_usage(pipeline: QuestionPipeline) -> tuple[int, int, int, int]:
    pipeline.usage.add_from_response(_usage_frame(100, 25))
    return _usage_snapshot(pipeline)


def _reflection_call_states(bus: _StubStreamBus) -> list[str | None]:
    assert bus.progress_events
    call_ids = {ev["metadata"].get("call_id") for ev in bus.progress_events}
    assert len(call_ids) == 1
    assert next(iter(call_ids))
    return [ev["metadata"].get("call_state") for ev in bus.progress_events]


def _client_with_create(create_fn: Any) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create_fn)))


def test_summarize_tool_result_normal_completion_timeouts_close_and_latest_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T1: Clean completion closes stream, uses distinct setup/read vs close
    timeouts, emits ``['running', 'complete']`` on one ``call_id``, and records
    the latest valid usage frame exactly once."""
    from deeptutor.agents.question import pipeline as pipeline_mod

    pipeline = _make_pipeline()
    baseline = _seed_baseline_usage(pipeline)
    bus = _make_thinking_bus()

    idle_timeout = 37.0
    monkeypatch.setattr(pipeline_mod, "get_stream_idle_timeout_seconds", lambda: idle_timeout)

    observed_timeouts: list[float | None] = []
    real_timeout = asyncio.timeout

    def _spy_timeout(delay: float | None):
        observed_timeouts.append(delay)
        return real_timeout(delay)

    monkeypatch.setattr(pipeline_mod.asyncio, "timeout", _spy_timeout)

    events_order: list[str] = []
    orig_progress = bus.progress

    async def _recording_progress(*args: Any, **kwargs: Any) -> None:
        meta = kwargs.get("metadata") or {}
        events_order.append(f"progress:{meta.get('call_state')}")
        await orig_progress(*args, **kwargs)

    bus.progress = _recording_progress  # type: ignore[assignment]

    class _FakeStream:
        def __init__(self) -> None:
            self.closed = False
            self._items = iter(
                [
                    _stream_chunk("Summary ", usage=_usage_frame(10, 4)),
                    _stream_chunk("complete.", usage=_usage_frame(10, 8)),
                    _stream_chunk(empty_choices=True, usage=_usage_frame(12, 15)),
                ]
            )

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                return next(self._items)
            except StopIteration:
                raise StopAsyncIteration from None

        async def close(self) -> None:
            self.closed = True
            events_order.append("stream:close")

    fake_stream = _FakeStream()

    async def _create(**kwargs: Any) -> _FakeStream:
        return fake_stream

    summary = asyncio.run(
        asyncio.wait_for(
            pipeline._summarize_tool_result(
                tool_name="rag",
                tool_result="raw rag content",
                iteration=1,
                stream=bus,
                client=_client_with_create(_create),
            ),
            timeout=2.0,
        )
    )

    assert summary == "Summary complete."
    assert fake_stream.closed is True
    assert _reflection_call_states(bus) == ["running", "complete"]
    assert bus.error_events == []
    # Stream is closed before the terminal "complete" event is emitted.
    assert events_order == ["progress:running", "stream:close", "progress:complete"]
    # Latest usage frame wins, recorded exactly once.
    assert _usage_delta(baseline, _usage_snapshot(pipeline)) == (1, 12, 15, 27)
    # 1 setup + 3 chunk reads + 1 EOF probe use idle_timeout; 1 close uses close timeout.
    assert observed_timeouts == [idle_timeout] * 5 + [pipeline_mod._STREAM_CLOSE_TIMEOUT_S]


def test_summarize_tool_result_no_usage_and_whitespace_only_completions() -> None:
    """T2: (a) Stream without usage never estimates tokens; (b) whitespace-only
    stream with valid usage returns None, closes as complete, and records usage."""
    # (a) Valid text, no usage -> zero usage delta (no char-estimate fallback).
    p1 = _make_pipeline()
    base1 = _seed_baseline_usage(p1)
    bus1 = _make_thinking_bus()

    async def _gen_no_usage():
        yield _stream_chunk("Key fact: 42.")

    async def _create_no_usage(**kwargs: Any):
        return _gen_no_usage()

    res1 = asyncio.run(
        asyncio.wait_for(
            p1._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus1,
                client=_client_with_create(_create_no_usage),
            ),
            timeout=2.0,
        )
    )
    assert res1 == "Key fact: 42."
    assert _reflection_call_states(bus1) == ["running", "complete"]
    assert _usage_delta(base1, _usage_snapshot(p1)) == (0, 0, 0, 0)

    # (b) Whitespace-only content with valid usage -> None + complete + usage recorded.
    p2 = _make_pipeline()
    base2 = _seed_baseline_usage(p2)
    bus2 = _make_thinking_bus()

    async def _gen_ws():
        yield _stream_chunk("   \n\t ")
        yield _stream_chunk(empty_choices=True, usage=_usage_frame(9, 2))

    async def _create_ws(**kwargs: Any):
        return _gen_ws()

    res2 = asyncio.run(
        asyncio.wait_for(
            p2._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus2,
                client=_client_with_create(_create_ws),
            ),
            timeout=2.0,
        )
    )
    assert res2 is None
    assert _reflection_call_states(bus2) == ["running", "complete"]
    assert _usage_delta(base2, _usage_snapshot(p2)) == (1, 9, 2, 11)


def test_summarize_tool_result_terminal_finish_reason_and_usage_trailer_matrix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T3: Exercise terminal ``finish_reason`` settlement, trailer grace,
    intermediate-vs-terminal usage precedence, zero-usage filtering, post-terminal
    content suppression, whitespace finish_reason, and ``finish_reason='error'``."""
    from deeptutor.agents.question import pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "get_stream_idle_timeout_seconds", lambda: 10.0)
    monkeypatch.setattr(pipeline_mod, "_USAGE_TRAILER_GRACE_TIMEOUT_S", 0.03)

    class _ScriptedStream:
        def __init__(self, steps: list[Any], *, stall_after: bool = False) -> None:
            self._steps = list(steps)
            self._stall_after = stall_after
            self.reads = 0
            self.closed = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            self.reads += 1
            if self._steps:
                step = self._steps.pop(0)
                if callable(step):
                    return await step()
                return step
            if self._stall_after:
                await asyncio.Event().wait()
            raise StopAsyncIteration

        async def close(self) -> None:
            self.closed = True

    async def _run(stream_obj: _ScriptedStream):
        pipeline = _make_pipeline()
        base = _seed_baseline_usage(pipeline)
        bus = _make_thinking_bus()

        async def _create(**kwargs: Any):
            return stream_obj

        res = await asyncio.wait_for(
            pipeline._summarize_tool_result(
                tool_name="rag",
                tool_result="raw content",
                iteration=1,
                stream=bus,
                client=_client_with_create(_create),
            ),
            timeout=2.0,
        )
        return res, bus, _usage_delta(base, _usage_snapshot(pipeline))

    # (a) Terminal finish_reason + valid usage on same chunk -> immediate break (no extra read!).
    s_a = _ScriptedStream(
        [_stream_chunk("Done.", finish_reason="stop", usage=_usage_frame(11, 5))],
        stall_after=True,
    )
    res_a, bus_a, delta_a = asyncio.run(_run(s_a))
    assert res_a == "Done."
    assert s_a.reads == 1
    assert s_a.closed is True
    assert _reflection_call_states(bus_a) == ["running", "complete"]
    assert delta_a == (1, 11, 5, 16)

    # (b) Terminal without usage + delayed usage trailer within grace -> captures trailer & exits.
    async def _delayed_trailer():
        await asyncio.sleep(0)
        return _stream_chunk(empty_choices=True, usage=_usage_frame(20, 7))

    with monkeypatch.context() as mp:
        mp.setattr(pipeline_mod, "_USAGE_TRAILER_GRACE_TIMEOUT_S", 1.0)
        s_b = _ScriptedStream(
            [_stream_chunk("Done.", finish_reason="stop"), _delayed_trailer],
            stall_after=True,
        )
        res_b, bus_b, delta_b = asyncio.run(_run(s_b))
    assert res_b == "Done."
    assert s_b.reads == 2
    assert s_b.closed is True
    assert _reflection_call_states(bus_b) == ["running", "complete"]
    assert delta_b == (1, 20, 7, 27)

    # (c) Terminal without usage + stalled SSE past grace -> clean complete with zero usage delta.
    s_c = _ScriptedStream([_stream_chunk("Done.", finish_reason="stop")], stall_after=True)
    res_c, bus_c, delta_c = asyncio.run(_run(s_c))
    assert res_c == "Done."
    assert s_c.closed is True
    assert _reflection_call_states(bus_c) == ["running", "complete"]
    assert bus_c.error_events == []
    assert delta_c == (0, 0, 0, 0)

    # (d) Intermediate usage -> terminal without usage -> newer authoritative cumulative trailer.
    s_d = _ScriptedStream(
        [
            _stream_chunk("Part 1 ", usage=_usage_frame(10, 2)),
            _stream_chunk("Part 2.", finish_reason="stop"),
            _stream_chunk(empty_choices=True, usage=_usage_frame(10, 9)),
        ],
        stall_after=True,
    )
    res_d, bus_d, delta_d = asyncio.run(_run(s_d))
    assert res_d == "Part 1 Part 2."
    assert s_d.reads == 3
    assert s_d.closed is True
    assert _reflection_call_states(bus_d) == ["running", "complete"]
    assert delta_d == (1, 10, 9, 19)

    # (e1) Zero/empty usage on terminal chunk -> still waits for valid trailer.
    s_e1 = _ScriptedStream(
        [
            _stream_chunk("Done.", finish_reason="stop", usage=_usage_frame(0, 0, 0)),
            _stream_chunk(empty_choices=True, usage=_usage_frame(15, 6)),
        ],
        stall_after=True,
    )
    res_e1, bus_e1, delta_e1 = asyncio.run(_run(s_e1))
    assert res_e1 == "Done."
    assert s_e1.reads == 2
    assert _reflection_call_states(bus_e1) == ["running", "complete"]
    assert delta_e1 == (1, 15, 6, 21)

    # (e2) Valid intermediate usage -> zero usage trailer -> retains valid earlier usage.
    s_e2 = _ScriptedStream(
        [
            _stream_chunk("Done.", usage=_usage_frame(14, 4)),
            _stream_chunk(None, finish_reason="stop"),
            _stream_chunk(empty_choices=True, usage=_usage_frame(0, 0, 0)),
        ],
        stall_after=False,
    )
    res_e2, bus_e2, delta_e2 = asyncio.run(_run(s_e2))
    assert res_e2 == "Done."
    assert _reflection_call_states(bus_e2) == ["running", "complete"]
    assert delta_e2 == (1, 14, 4, 18)

    # (f) Post-terminal content delta must NOT extend summary or emit stream.thinking.
    s_f = _ScriptedStream(
        [
            _stream_chunk("Finished.", finish_reason="stop"),
            _stream_chunk("STRAY TRAILING TEXT", usage=_usage_frame(13, 3)),
        ],
        stall_after=True,
    )
    res_f, bus_f, delta_f = asyncio.run(_run(s_f))
    assert res_f == "Finished."
    assert "".join(ev["text"] for ev in bus_f.thinking_events) == "Finished."  # type: ignore[attr-defined]
    assert delta_f == (1, 13, 3, 16)

    # (g) Whitespace-only finish_reason must not trigger early terminal settlement.
    s_g = _ScriptedStream(
        [
            _stream_chunk("First ", finish_reason="   ", usage=_usage_frame(8, 2)),
            _stream_chunk("Second.", finish_reason="stop", usage=_usage_frame(8, 5)),
        ],
        stall_after=True,
    )
    res_g, bus_g, delta_g = asyncio.run(_run(s_g))
    assert res_g == "First Second."
    assert s_g.reads == 2
    assert _reflection_call_states(bus_g) == ["running", "complete"]
    assert delta_g == (1, 8, 5, 13)

    # (h) Explicit finish_reason="error" fails without emitting error prose or recording usage.
    s_h = _ScriptedStream(
        [
            _stream_chunk("Partial "),
            _stream_chunk(
                "Error calling LLM: upstream failed",
                finish_reason="ERROR",
                usage=_usage_frame(10, 5),
            ),
        ]
    )
    res_h, bus_h, delta_h = asyncio.run(_run(s_h))
    assert res_h is None
    assert s_h.closed is True
    assert _reflection_call_states(bus_h) == ["running", "error"]
    assert bus_h.error_events == []
    assert "".join(ev["text"] for ev in bus_h.thinking_events) == "Partial "  # type: ignore[attr-defined]
    assert delta_h == (0, 0, 0, 0)

    # (h2) Post-terminal explicit finish_reason="error" also rejects the stream.
    s_h2 = _ScriptedStream(
        [
            _stream_chunk("Seems done", finish_reason="stop"),
            _stream_chunk("late error", finish_reason="error"),
        ]
    )
    res_h2, bus_h2, delta_h2 = asyncio.run(_run(s_h2))
    assert res_h2 is None
    assert s_h2.closed is True
    assert _reflection_call_states(bus_h2) == ["running", "error"]
    assert delta_h2 == (0, 0, 0, 0)


@pytest.mark.parametrize("reject_stream_options", [False, True])
def test_summarize_tool_result_connection_timeout_shared_budget_and_error_state(
    monkeypatch: pytest.MonkeyPatch,
    reject_stream_options: bool,
) -> None:
    """T4: Connection setup (covering initial attempt + ``stream_options`` retry
    under one enclosing timeout) cancels the stalled create call, emits
    ``['running', 'error']`` only, and records zero usage."""
    from deeptutor.agents.question import pipeline as pipeline_mod

    pipeline = _make_pipeline()
    base = _seed_baseline_usage(pipeline)
    bus = _make_thinking_bus()

    monkeypatch.setattr(pipeline_mod, "get_stream_idle_timeout_seconds", lambda: 0.02)

    setup_timeouts: list[float | None] = []
    real_timeout = asyncio.timeout

    def _spy_timeout(delay: float | None):
        setup_timeouts.append(delay)
        return real_timeout(delay)

    monkeypatch.setattr(pipeline_mod.asyncio, "timeout", _spy_timeout)

    calls: list[dict[str, Any]] = []
    create_cancelled = False

    async def _stalled_create(**kwargs: Any):
        nonlocal create_cancelled
        calls.append(dict(kwargs))
        if reject_stream_options and len(calls) == 1:
            raise ValueError("unknown parameter: stream_options")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            create_cancelled = True
            raise
        raise AssertionError("unreachable")

    result = asyncio.run(
        asyncio.wait_for(
            pipeline._summarize_tool_result(
                tool_name="rag",
                tool_result="raw content",
                iteration=1,
                stream=bus,
                client=_client_with_create(_stalled_create),
            ),
            timeout=2.0,
        )
    )

    assert result is None
    assert create_cancelled is True
    assert len(calls) == (2 if reject_stream_options else 1)
    # Single enclosing setup timeout context covers both initial and fallback attempts.
    assert setup_timeouts == [0.02]
    assert _reflection_call_states(bus) == ["running", "error"]
    assert bus.error_events == []
    assert "connection timed out" in bus.progress_events[-1]["message"].lower()
    assert _usage_delta(base, _usage_snapshot(pipeline)) == (0, 0, 0, 0)


@pytest.mark.parametrize(
    ("close_attr", "reject_stream_options"),
    [
        ("close", False),
        ("aclose", False),
        ("close", True),
    ],
)
def test_summarize_tool_result_midstream_idle_timeout_closes_before_error(
    monkeypatch: pytest.MonkeyPatch,
    close_attr: str,
    reject_stream_options: bool,
) -> None:
    """T5: Pre-terminal mid-stream idle timeout cancels the stalled read, closes
    the stream (supporting both ``close`` and ``aclose``) before emitting
    ``call_state='error'``, omits ``complete``, and records zero usage."""
    from deeptutor.agents.question import pipeline as pipeline_mod

    pipeline = _make_pipeline()
    base = _seed_baseline_usage(pipeline)
    bus = _make_thinking_bus()
    monkeypatch.setattr(pipeline_mod, "get_stream_idle_timeout_seconds", lambda: 0.02)

    events_order: list[str] = []
    orig_progress = bus.progress

    async def _recording_progress(*args: Any, **kwargs: Any) -> None:
        meta = kwargs.get("metadata") or {}
        events_order.append(f"progress:{meta.get('call_state')}")
        await orig_progress(*args, **kwargs)

    bus.progress = _recording_progress  # type: ignore[assignment]

    read_cancelled = False
    closed = False

    class _BaseStallingStream:
        def __init__(self) -> None:
            self._emitted = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            nonlocal read_cancelled
            if not self._emitted:
                self._emitted = True
                return _stream_chunk("Partial chunk", usage=_usage_frame(15, 4))
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                read_cancelled = True
                raise
            raise AssertionError("unreachable")

    class _CloseOnlyStream(_BaseStallingStream):
        async def close(self) -> None:
            nonlocal closed
            closed = True
            events_order.append("stream:close")

    class _AcloseOnlyStream(_BaseStallingStream):
        async def aclose(self) -> None:
            nonlocal closed
            closed = True
            events_order.append("stream:close")

    stream_obj = _CloseOnlyStream() if close_attr == "close" else _AcloseOnlyStream()
    create_calls: list[dict[str, Any]] = []

    async def _create(**kwargs: Any):
        create_calls.append(dict(kwargs))
        if reject_stream_options and len(create_calls) == 1:
            raise ValueError("unknown parameter: stream_options")
        return stream_obj

    result = asyncio.run(
        asyncio.wait_for(
            pipeline._summarize_tool_result(
                tool_name="rag",
                tool_result="raw content",
                iteration=1,
                stream=bus,
                client=_client_with_create(_create),
            ),
            timeout=2.0,
        )
    )

    assert result is None
    assert read_cancelled is True
    assert closed is True
    assert len(create_calls) == (2 if reject_stream_options else 1)
    assert _reflection_call_states(bus) == ["running", "error"]
    assert bus.error_events == []
    assert events_order == ["progress:running", "stream:close", "progress:error"]
    assert "stream timed out" in bus.progress_events[-1]["message"].lower()
    assert _usage_delta(base, _usage_snapshot(pipeline)) == (0, 0, 0, 0)


def test_summarize_tool_result_closes_distinct_stream_iter_and_handles_aiter_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T6: (a) When ``__aiter__`` returns a distinct iterator (as in
    ``openai.AsyncStream``), both response and iterator are closed on failure
    and timeout; (b) if ``__aiter__`` itself raises, the response is still closed."""
    from deeptutor.agents.question import pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "get_stream_idle_timeout_seconds", lambda: 0.02)

    class _DistinctIter:
        def __init__(self, *, mode: str) -> None:
            self._mode = mode
            self._step = 0
            self.aclose_calls = 0

        async def __anext__(self):
            self._step += 1
            if self._step == 1:
                return _stream_chunk("chunk 1")
            if self._mode == "error":
                raise RuntimeError("socket reset")
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        async def aclose(self) -> None:
            self.aclose_calls += 1

    class _WrapperStream:
        def __init__(self, iterator: _DistinctIter) -> None:
            self._iterator = iterator
            self.close_calls = 0

        def __aiter__(self):
            return self._iterator

        async def close(self) -> None:
            self.close_calls += 1

    for mode in ("error", "timeout"):
        pipeline = _make_pipeline()
        bus = _make_thinking_bus()
        distinct_iter = _DistinctIter(mode=mode)
        wrapper = _WrapperStream(distinct_iter)

        def _make_create(w: Any):
            async def _create(**kwargs: Any):
                return w

            return _create

        result = asyncio.run(
            asyncio.wait_for(
                pipeline._summarize_tool_result(
                    tool_name="rag",
                    tool_result="raw",
                    iteration=1,
                    stream=bus,
                    client=_client_with_create(_make_create(wrapper)),
                ),
                timeout=2.0,
            )
        )
        assert result is None
        assert wrapper.close_calls == 1
        assert distinct_iter.aclose_calls == 1
        assert _reflection_call_states(bus) == ["running", "error"]
        assert bus.error_events == []
        expected_msg = "socket reset" if mode == "error" else "stream timed out"
        assert expected_msg in bus.progress_events[-1]["message"].lower()

    # (b) __aiter__() itself raises -> acquired response_stream still closed.
    class _BrokenAiterStream:
        def __init__(self) -> None:
            self.close_calls = 0

        def __aiter__(self):
            raise RuntimeError("broken iterator")

        async def close(self) -> None:
            self.close_calls += 1

    pipeline_b = _make_pipeline()
    bus_b = _make_thinking_bus()
    broken = _BrokenAiterStream()

    async def _create_broken(**kwargs: Any):
        return broken

    res_b = asyncio.run(
        asyncio.wait_for(
            pipeline_b._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_b,
                client=_client_with_create(_create_broken),
            ),
            timeout=2.0,
        )
    )
    assert res_b is None
    assert broken.close_calls == 1
    assert _reflection_call_states(bus_b) == ["running", "error"]
    assert "broken iterator" in bus_b.progress_events[-1]["message"]


def test_summarize_tool_result_cleanup_errors_and_cooperative_close_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T7: Cleanup failures never mask primary errors or discard a valid summary;
    a cooperatively hanging ``close()`` is cancelled after ``_STREAM_CLOSE_TIMEOUT_S``."""
    from deeptutor.agents.question import pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "_STREAM_CLOSE_TIMEOUT_S", 0.02)

    # (a) close() raises after stream error -> original error preserved.
    close_calls_a = 0

    class _ErrThenBoomClose:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise RuntimeError("primary stream failure")

        async def close(self) -> None:
            nonlocal close_calls_a
            close_calls_a += 1
            raise RuntimeError("close boom")

    p_a = _make_pipeline()
    bus_a = _make_thinking_bus()

    async def _create_a(**kwargs: Any):
        return _ErrThenBoomClose()

    res_a = asyncio.run(
        asyncio.wait_for(
            p_a._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_a,
                client=_client_with_create(_create_a),
            ),
            timeout=2.0,
        )
    )
    assert res_a is None
    assert close_calls_a == 1
    assert _reflection_call_states(bus_a) == ["running", "error"]
    assert "primary stream failure" in bus_a.progress_events[-1]["message"]
    assert "close boom" not in bus_a.progress_events[-1]["message"]

    # (b) close() raises after clean consumption -> valid summary & usage survive.
    close_calls_b = 0

    class _OkThenBoomClose:
        def __init__(self) -> None:
            self._done = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self._done:
                raise StopAsyncIteration
            self._done = True
            return _stream_chunk("Good summary.", usage=_usage_frame(7, 3))

        async def close(self) -> None:
            nonlocal close_calls_b
            close_calls_b += 1
            raise RuntimeError("close boom after success")

    p_b = _make_pipeline()
    base_b = _seed_baseline_usage(p_b)
    bus_b = _make_thinking_bus()

    async def _create_b(**kwargs: Any):
        return _OkThenBoomClose()

    res_b = asyncio.run(
        asyncio.wait_for(
            p_b._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_b,
                client=_client_with_create(_create_b),
            ),
            timeout=2.0,
        )
    )
    assert res_b == "Good summary."
    assert close_calls_b == 1
    assert _reflection_call_states(bus_b) == ["running", "complete"]
    assert _usage_delta(base_b, _usage_snapshot(p_b)) == (1, 7, 3, 10)

    # (c) close() cooperatively hangs -> cancelled by _STREAM_CLOSE_TIMEOUT_S, error preserved.
    close_cancelled = False

    class _ErrThenHangClose:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise RuntimeError("root failure")

        async def close(self) -> None:
            nonlocal close_cancelled
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                close_cancelled = True
                raise

    p_c = _make_pipeline()
    bus_c = _make_thinking_bus()

    async def _create_c(**kwargs: Any):
        return _ErrThenHangClose()

    res_c = asyncio.run(
        asyncio.wait_for(
            p_c._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_c,
                client=_client_with_create(_create_c),
            ),
            timeout=2.0,
        )
    )
    assert res_c is None
    assert close_cancelled is True
    assert _reflection_call_states(bus_c) == ["running", "error"]
    assert "root failure" in bus_c.progress_events[-1]["message"]

    # (d) Synchronous close() is invoked cleanly without awaiting a non-awaitable.
    sync_closed = False

    class _SyncCloseStream:
        def __init__(self) -> None:
            self._done = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self._done:
                raise StopAsyncIteration
            self._done = True
            return _stream_chunk("Sync closed summary.")

        def close(self) -> None:
            nonlocal sync_closed
            sync_closed = True

    p_d = _make_pipeline()
    bus_d = _make_thinking_bus()

    async def _create_d(**kwargs: Any):
        return _SyncCloseStream()

    res_d = asyncio.run(
        asyncio.wait_for(
            p_d._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_d,
                client=_client_with_create(_create_d),
            ),
            timeout=2.0,
        )
    )
    assert res_d == "Sync closed summary."
    assert sync_closed is True
    assert _reflection_call_states(bus_d) == ["running", "complete"]

    # (e) Failing property lookup on ``close`` does not mask the primary error.
    prop_accessed_e = 0

    class _BrokenClosePropertyStream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise RuntimeError("original failure")

        @property
        def close(self):
            nonlocal prop_accessed_e
            prop_accessed_e += 1
            raise RuntimeError("broken close attribute")

    p_e = _make_pipeline()
    bus_e = _make_thinking_bus()

    async def _create_e(**kwargs: Any):
        return _BrokenClosePropertyStream()

    res_e = asyncio.run(
        asyncio.wait_for(
            p_e._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_e,
                client=_client_with_create(_create_e),
            ),
            timeout=2.0,
        )
    )
    assert res_e is None
    assert prop_accessed_e == 1
    assert _reflection_call_states(bus_e) == ["running", "error"]
    assert "original failure" in bus_e.progress_events[-1]["message"]
    assert "broken close attribute" not in bus_e.progress_events[-1]["message"]


def test_summarize_tool_result_external_cancellation_matrix() -> None:
    """T8: External ``CancelledError`` propagates across all interruption points
    (setup, blocked read, ``stream.thinking``, during first-handle close with a
    distinct iterator, and during final ``progress('complete')`` delivery)."""

    async def _run_all() -> None:
        # (a) Cancel during suspended create().
        p_a = _make_pipeline()
        base_a = _seed_baseline_usage(p_a)
        bus_a = _make_thinking_bus()
        entered_create = asyncio.Event()
        create_cancelled = False

        async def _blocking_create(**kwargs: Any):
            nonlocal create_cancelled
            entered_create.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                create_cancelled = True
                raise

        task_a = asyncio.create_task(
            p_a._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_a,
                client=_client_with_create(_blocking_create),
            )
        )
        try:
            await asyncio.wait_for(entered_create.wait(), timeout=2.0)
            task_a.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task_a, timeout=2.0)
        finally:
            if not task_a.done():
                task_a.cancel()
                await asyncio.gather(task_a, return_exceptions=True)

        assert create_cancelled is True
        assert _reflection_call_states(bus_a) == ["running"]
        assert _usage_delta(base_a, _usage_snapshot(p_a)) == (0, 0, 0, 0)

        # (b) Cancel while blocked inside second __anext__() after yielding chunk 1 + usage.
        p_b = _make_pipeline()
        base_b = _seed_baseline_usage(p_b)
        bus_b = _make_thinking_bus()
        in_second_read = asyncio.Event()

        class _BlockSecondReadStream:
            def __init__(self) -> None:
                self._step = 0
                self.closed = False

            def __aiter__(self):
                return self

            async def __anext__(self):
                self._step += 1
                if self._step == 1:
                    return _stream_chunk("part 1", usage=_usage_frame(10, 4))
                in_second_read.set()
                await asyncio.Event().wait()
                raise AssertionError("unreachable")

            async def close(self) -> None:
                self.closed = True

        s_b = _BlockSecondReadStream()

        async def _create_b(**kwargs: Any):
            return s_b

        task_b = asyncio.create_task(
            p_b._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_b,
                client=_client_with_create(_create_b),
            )
        )
        try:
            await asyncio.wait_for(in_second_read.wait(), timeout=2.0)
            task_b.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task_b, timeout=2.0)
        finally:
            if not task_b.done():
                task_b.cancel()
                await asyncio.gather(task_b, return_exceptions=True)

        assert s_b.closed is True
        assert _reflection_call_states(bus_b) == ["running"]
        assert _usage_delta(base_b, _usage_snapshot(p_b)) == (0, 0, 0, 0)

        # (c) Cancel inside stream.thinking().
        p_c = _make_pipeline()
        base_c = _seed_baseline_usage(p_c)
        bus_c = _make_thinking_bus()
        in_thinking = asyncio.Event()

        async def _blocking_thinking(*args: Any, **kwargs: Any) -> None:
            in_thinking.set()
            await asyncio.Event().wait()

        bus_c.thinking = _blocking_thinking  # type: ignore[assignment]

        class _OneChunkCloseStream:
            def __init__(self) -> None:
                self._done = False
                self.closed = False

            def __aiter__(self):
                return self

            async def __anext__(self):
                if self._done:
                    raise StopAsyncIteration
                self._done = True
                return _stream_chunk("hello", usage=_usage_frame(8, 3))

            async def close(self) -> None:
                self.closed = True

        s_c = _OneChunkCloseStream()

        async def _create_c(**kwargs: Any):
            return s_c

        task_c = asyncio.create_task(
            p_c._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_c,
                client=_client_with_create(_create_c),
            )
        )
        try:
            await asyncio.wait_for(in_thinking.wait(), timeout=2.0)
            task_c.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task_c, timeout=2.0)
        finally:
            if not task_c.done():
                task_c.cancel()
                await asyncio.gather(task_c, return_exceptions=True)

        assert s_c.closed is True
        assert _reflection_call_states(bus_c) == ["running"]
        assert _usage_delta(base_c, _usage_snapshot(p_c)) == (0, 0, 0, 0)

        # (d) Cancel during first-handle close() -> distinct stream_iter still gets aclose().
        p_d = _make_pipeline()
        base_d = _seed_baseline_usage(p_d)
        bus_d = _make_thinking_bus()
        in_first_close = asyncio.Event()

        class _DistinctIterD:
            def __init__(self) -> None:
                self._done = False
                self.aclose_calls = 0

            async def __anext__(self):
                if self._done:
                    raise StopAsyncIteration
                self._done = True
                return _stream_chunk("hello")

            async def aclose(self) -> None:
                self.aclose_calls += 1

        class _BlockingCloseStreamD:
            def __init__(self, it: _DistinctIterD) -> None:
                self._it = it
                self.close_calls = 0

            def __aiter__(self):
                return self._it

            async def close(self) -> None:
                self.close_calls += 1
                in_first_close.set()
                await asyncio.Event().wait()

        iter_d = _DistinctIterD()
        s_d = _BlockingCloseStreamD(iter_d)

        async def _create_d(**kwargs: Any):
            return s_d

        task_d = asyncio.create_task(
            p_d._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_d,
                client=_client_with_create(_create_d),
            )
        )
        try:
            await asyncio.wait_for(in_first_close.wait(), timeout=2.0)
            task_d.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task_d, timeout=2.0)
        finally:
            if not task_d.done():
                task_d.cancel()
                await asyncio.gather(task_d, return_exceptions=True)

        assert s_d.close_calls == 1
        assert iter_d.aclose_calls == 1
        assert _reflection_call_states(bus_d) == ["running"]
        assert _usage_delta(base_d, _usage_snapshot(p_d)) == (0, 0, 0, 0)

        # (e) Cancel during final progress("complete") delivery -> stream closed & usage preserved.
        p_e = _make_pipeline()
        base_e = _seed_baseline_usage(p_e)
        bus_e = _make_thinking_bus()
        in_complete_progress = asyncio.Event()
        orig_progress_e = bus_e.progress

        async def _blocking_complete_progress(*args: Any, **kwargs: Any) -> None:
            meta = kwargs.get("metadata") or {}
            if meta.get("call_state") == "complete":
                in_complete_progress.set()
                await asyncio.Event().wait()
            await orig_progress_e(*args, **kwargs)

        bus_e.progress = _blocking_complete_progress  # type: ignore[assignment]
        s_e = _OneChunkCloseStream()

        async def _create_e(**kwargs: Any):
            return s_e

        task_e = asyncio.create_task(
            p_e._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_e,
                client=_client_with_create(_create_e),
            )
        )
        try:
            await asyncio.wait_for(in_complete_progress.wait(), timeout=2.0)
            task_e.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task_e, timeout=2.0)
        finally:
            if not task_e.done():
                task_e.cancel()
                await asyncio.gather(task_e, return_exceptions=True)

        assert s_e.closed is True
        # Provider call already completed before final progress delivery was cancelled.
        assert _usage_delta(base_e, _usage_snapshot(p_e)) == (1, 8, 3, 11)

    asyncio.run(_run_all())


def test_summarize_tool_result_config_provider_errors_and_message_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T9: Config-build failures, ordinary create errors, retry failures, and
    blank/timeout exceptions all close the reflection card as ``error`` only."""
    from deeptutor.agents.question import pipeline as pipeline_mod

    # (a) build_completion_kwargs raises after "running" is emitted.
    p_a = _make_pipeline()
    base_a = _seed_baseline_usage(p_a)
    bus_a = _make_thinking_bus()

    def _boom_kwargs(**kwargs: Any) -> dict[str, Any]:
        raise ValueError("bad summarizer config")

    with patch.object(pipeline_mod, "build_completion_kwargs", side_effect=_boom_kwargs):
        res_a = asyncio.run(
            p_a._summarize_tool_result(
                tool_name="rag",
                tool_result="raw",
                iteration=1,
                stream=bus_a,
                client=object(),
            )
        )
    assert res_a is None
    assert _reflection_call_states(bus_a) == ["running", "error"]
    assert bus_a.error_events == []
    assert "bad summarizer config" in bus_a.progress_events[-1]["message"]
    assert _usage_delta(base_a, _usage_snapshot(p_a)) == (0, 0, 0, 0)

    # (b) Ordinary provider error without stream_options signature -> exactly 1 attempt.
    p_b = _make_pipeline()
    bus_b = _make_thinking_bus()
    calls_b: list[dict[str, Any]] = []

    async def _create_b(**kwargs: Any):
        calls_b.append(dict(kwargs))
        raise RuntimeError("rate limit 429")

    res_b = asyncio.run(
        p_b._summarize_tool_result(
            tool_name="rag",
            tool_result="raw",
            iteration=1,
            stream=bus_b,
            client=_client_with_create(_create_b),
        )
    )
    assert res_b is None
    assert len(calls_b) == 1
    assert _reflection_call_states(bus_b) == ["running", "error"]

    # (c) Unsupported stream_options followed by ordinary retry failure -> exactly 2 attempts.
    p_c = _make_pipeline()
    bus_c = _make_thinking_bus()
    calls_c: list[dict[str, Any]] = []

    async def _create_c(**kwargs: Any):
        calls_c.append(dict(kwargs))
        if len(calls_c) == 1:
            raise ValueError("unknown parameter: stream_options")
        raise RuntimeError("backend 502")

    res_c = asyncio.run(
        p_c._summarize_tool_result(
            tool_name="rag",
            tool_result="raw",
            iteration=1,
            stream=bus_c,
            client=_client_with_create(_create_c),
        )
    )
    assert res_c is None
    assert len(calls_c) == 2
    assert "stream_options" in calls_c[0]
    assert "stream_options" not in calls_c[1]
    assert _reflection_call_states(bus_c) == ["running", "error"]
    assert "backend 502" in bus_c.progress_events[-1]["message"]

    # (d1) Whitespace-only RuntimeError message falls back to exception class name.
    p_d1 = _make_pipeline()
    bus_d1 = _make_thinking_bus()

    async def _create_d1(**kwargs: Any):
        raise RuntimeError("   ")

    res_d1 = asyncio.run(
        p_d1._summarize_tool_result(
            tool_name="rag",
            tool_result="raw",
            iteration=1,
            stream=bus_d1,
            client=_client_with_create(_create_d1),
        )
    )
    assert res_d1 is None
    assert _reflection_call_states(bus_d1) == ["running", "error"]
    assert "RuntimeError" in bus_d1.progress_events[-1]["message"]
    assert "()" not in bus_d1.progress_events[-1]["message"]

    # (d2) Direct TimeoutError() from create() normalizes to connection timeout message.
    p_d2 = _make_pipeline()
    bus_d2 = _make_thinking_bus()

    async def _create_d2(**kwargs: Any):
        raise TimeoutError()

    res_d2 = asyncio.run(
        p_d2._summarize_tool_result(
            tool_name="rag",
            tool_result="raw",
            iteration=1,
            stream=bus_d2,
            client=_client_with_create(_create_d2),
        )
    )
    assert res_d2 is None
    assert _reflection_call_states(bus_d2) == ["running", "error"]
    assert "connection timed out" in bus_d2.progress_events[-1]["message"].lower()
    assert "()" not in bus_d2.progress_events[-1]["message"]


def test_summarize_tool_result_truncation_boundaries_and_dispatch_disclosure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T10: Exact boundary checks on ``_truncate_summarizer_input``, plus
    end-to-end ``_ExploreLoopHost.dispatch_tools`` verification for both
    successful oversized summarization (head/tail bounding + disclosure note)
    and failure/empty fallback (full raw output preserved)."""
    from deeptutor.agents.question import pipeline as pipeline_mod
    from deeptutor.agents.question.pipeline import (
        TOOL_SUMMARIZER_MAX_INPUT_CHARS,
        _BaseLoopHost,
        _ExploreLoopHost,
        _truncate_summarizer_input,
    )
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.agentic.tool_dispatch import DispatchOutcome

    cap = TOOL_SUMMARIZER_MAX_INPUT_CHARS
    exact = "A" * cap
    bounded_eq, omitted_eq, region_eq = _truncate_summarizer_input(exact, cap)
    assert bounded_eq == exact
    assert omitted_eq == 0
    assert region_eq == ""

    over_one = "H" * (cap // 2) + "M" + "T" * (cap - cap // 2)
    assert len(over_one) == cap + 1
    bounded_over, omitted_over, region_over = _truncate_summarizer_input(over_one, cap)
    assert len(bounded_over) <= cap
    assert omitted_over > 0
    assert region_over == "middle"
    assert bounded_over.startswith("H")
    assert bounded_over.endswith("T")
    assert pipeline_mod._TOOL_SUMMARIZER_TRUNCATION_MARKER in bounded_over

    # Tiny cap falls back to prefix-only with "trailing" omitted region.
    bounded_tiny, omitted_tiny, region_tiny = _truncate_summarizer_input("0123456789" * 5, 10)
    assert bounded_tiny == "0123456789"
    assert omitted_tiny == 40
    assert region_tiny == "trailing"

    # End-to-end through _ExploreLoopHost.dispatch_tools with monkeypatched small cap.
    small_cap = 80
    monkeypatch.setattr(pipeline_mod, "TOOL_SUMMARIZER_MAX_INPUT_CHARS", small_cap)
    oversized_raw = "HEAD_MARKER_" + ("x" * 200) + "_TAIL_MARKER"
    expected_bounded, expected_omitted, expected_region = _truncate_summarizer_input(
        oversized_raw, small_cap
    )
    assert expected_region == "middle"
    expected_retained = len(oversized_raw) - expected_omitted

    captured_user_prompts: list[str] = []

    async def _create_ok(**kwargs: Any):
        captured_user_prompts.append(kwargs["messages"][1]["content"])

        async def _gen():
            yield _stream_chunk("Distilled facts.")

        return _gen()

    pipeline_ok = _make_pipeline()
    bus_ok = _make_thinking_bus()
    host_ok = _ExploreLoopHost(
        pipeline=pipeline_ok,
        stream=bus_ok,  # type: ignore[arg-type]
        context=UnifiedContext(user_message="quiz"),
        client=_client_with_create(_create_ok),
    )
    base_outcome = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "tc-big", "name": "rag", "content": oversized_raw}
        ],
        tool_call_statuses={"tc-big": "ok"},
    )
    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome)):
        out_ok = asyncio.run(
            host_ok.dispatch_tools(
                iteration=1,
                tool_calls=[{"id": "tc-big", "name": "rag", "arguments": {}}],
            )
        )

    assert len(captured_user_prompts) == 1
    expected_user_prompt = pipeline_ok._t(
        "tool_summarizer.user_template", tool_result=expected_bounded
    )
    assert captured_user_prompts[0] == expected_user_prompt
    assert len(expected_bounded) <= small_cap
    assert "HEAD_MARKER_" in expected_bounded
    assert "_TAIL_MARKER" in expected_bounded
    substituted = out_ok.tool_messages[0]["content"]
    assert substituted.startswith("Distilled facts.")
    assert f"{expected_retained} of {len(oversized_raw)} original characters" in substituted
    assert f"{expected_omitted} middle characters were omitted" in substituted

    # Failure and empty summary both preserve the full original raw tool_result unchanged.
    for mode in ("error", "empty"):
        pipeline_fb = _make_pipeline()
        bus_fb = _make_thinking_bus()

        def _make_create_fb(current_mode: str):
            async def _create_fb(**kwargs: Any):
                if current_mode == "error":
                    raise RuntimeError("boom")

                async def _gen():
                    yield _stream_chunk("   ")

                return _gen()

            return _create_fb

        host_fb = _ExploreLoopHost(
            pipeline=pipeline_fb,
            stream=bus_fb,  # type: ignore[arg-type]
            context=UnifiedContext(user_message="quiz"),
            client=_client_with_create(_make_create_fb(mode)),
        )
        with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome)):
            out_fb = asyncio.run(
                host_fb.dispatch_tools(
                    iteration=1,
                    tool_calls=[{"id": "tc-big", "name": "rag", "arguments": {}}],
                )
            )
        assert out_fb.tool_messages[0]["content"] == oversized_raw


# ---------------------------------------------------------------------------
# Explore dispatch — bounded concurrent summarization & deterministic backfill
# ---------------------------------------------------------------------------


def test_explore_dispatch_summarizes_in_parallel_with_bounded_concurrency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multiple valid tool results summarize concurrently up to
    ``TOOL_SUMMARIZER_MAX_CONCURRENCY`` rather than waiting serially."""
    from deeptutor.agents.question import pipeline as pipeline_mod
    from deeptutor.agents.question.pipeline import _BaseLoopHost, _ExploreLoopHost
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.agentic.tool_dispatch import DispatchOutcome
    from deeptutor.runtime.stream_bus import StreamBus

    monkeypatch.setattr(pipeline_mod, "TOOL_SUMMARIZER_MAX_CONCURRENCY", 2)

    pipeline = _make_pipeline()
    host = _ExploreLoopHost(
        pipeline=pipeline,
        stream=StreamBus(),
        context=UnifiedContext(user_message="quiz"),
        client=object(),
    )

    active = 0
    peak_active = 0
    wave_full = asyncio.Event()

    async def _bounded_summarize(
        *,
        tool_name: str,
        tool_result: str,
        iteration: int,
        stream: Any,
        client: Any,
    ) -> str:
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        if active == 2:
            wave_full.set()
        try:
            # Blocks until at least 2 calls overlap in flight; would time out if serial.
            await asyncio.wait_for(wave_full.wait(), timeout=2.0)
            await asyncio.sleep(0)
            return f"sum:{tool_result}"
        finally:
            active -= 1

    pipeline._summarize_tool_result = _bounded_summarize  # type: ignore[method-assign]

    base_outcome = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": f"tc-{i}", "name": "rag", "content": f"raw-{i}"}
            for i in range(5)
        ],
        tool_call_statuses={f"tc-{i}": "ok" for i in range(5)},
    )
    tool_calls = [{"id": f"tc-{i}", "name": "rag", "arguments": {}} for i in range(5)]

    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome)):
        outcome = asyncio.run(
            asyncio.wait_for(host.dispatch_tools(iteration=1, tool_calls=tool_calls), timeout=2.0)
        )

    assert peak_active == 2
    assert [m["content"] for m in outcome.tool_messages] == [f"sum:raw-{i}" for i in range(5)]


def test_explore_dispatch_preserves_order_and_outcome_fields_on_out_of_order_completion() -> None:
    """When concurrent summaries finish in reverse order alongside non-``ok``
    statuses, ``tool_messages`` order, ``model_messages`` anchoring, and all
    ``DispatchOutcome`` fields must remain deterministically preserved."""
    from deeptutor.agents.question.pipeline import _BaseLoopHost, _ExploreLoopHost
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.agentic.messages import with_transient_model_messages
    from deeptutor.runtime.agentic.tool_dispatch import DispatchOutcome
    from deeptutor.runtime.stream_bus import StreamBus

    pipeline = _make_pipeline()
    host = _ExploreLoopHost(
        pipeline=pipeline,
        stream=StreamBus(),
        context=UnifiedContext(user_message="quiz"),
        client=object(),
    )

    completion_order: list[str] = []
    started = 0
    all_started = asyncio.Event()
    gates = {f"raw-{i}": asyncio.Event() for i in range(4)}

    async def _reverse_order_summarize(
        *,
        tool_name: str,
        tool_result: str,
        iteration: int,
        stream: Any,
        client: Any,
    ) -> str:
        nonlocal started
        started += 1
        if started == 4:
            all_started.set()
            gates["raw-3"].set()
        await asyncio.wait_for(all_started.wait(), timeout=2.0)
        await asyncio.wait_for(gates[tool_result].wait(), timeout=2.0)
        completion_order.append(tool_result)
        idx = int(tool_result.split("-")[1])
        if idx > 0:
            gates[f"raw-{idx - 1}"].set()
        return f"summary:{tool_name}:{tool_result}"

    pipeline._summarize_tool_result = _reverse_order_summarize  # type: ignore[method-assign]

    img_0 = {"type": "image_url", "image_url": {"url": "data:image/png;base64,IMG0"}}
    img_2 = {"type": "image_url", "image_url": {"url": "data:image/png;base64,IMG2"}}
    base_outcome = DispatchOutcome(
        sources=[{"type": "rag", "title": "doc-a"}],
        tool_messages=[
            {"role": "tool", "tool_call_id": "tc-0", "name": "rag", "content": "raw-0"},
            {"role": "tool", "tool_call_id": "tc-err", "name": "web_search", "content": "err msg"},
            {"role": "tool", "tool_call_id": "tc-1", "content": "raw-1"},
            {"role": "tool", "tool_call_id": "tc-dup", "name": "rag", "content": "dup notice"},
            {"role": "tool", "tool_call_id": "tc-2", "name": "paper_search", "content": "raw-2"},
            {"role": "tool", "tool_call_id": "tc-skip", "name": "rag", "content": "skipped notice"},
            {"role": "tool", "tool_call_id": "tc-3", "name": "rag", "content": "raw-3"},
        ],
        model_messages=[
            {"role": "user", "content": [img_0], "_after_tool_call_id": "tc-0"},
            {"role": "user", "content": [img_2], "_after_tool_call_id": "tc-2"},
        ],
        tool_metadata_by_id={"tc-0": {"kb": "kb-0"}, "tc-2": {"paper": "p-2"}},
        terminate=True,
        terminate_payload={"tool_name": "rag", "content": "done"},
        pause=True,
        pause_payload={"tool_name": "ask_user"},
        pause_tool_call_id="tc-2",
        tool_call_statuses={
            "tc-0": "ok",
            "tc-err": "error",
            "tc-1": "ok",
            "tc-dup": "duplicate",
            "tc-2": "ok",
            "tc-skip": "skipped",
            "tc-3": "ok",
        },
    )
    tool_calls = [
        {"id": "tc-0", "name": "rag", "arguments": {}},
        {"id": "tc-err", "name": "web_search", "arguments": {}},
        {"id": "tc-1", "name": "fallback_tool", "arguments": {}},
        {"id": "tc-dup", "name": "rag", "arguments": {}},
        {"id": "tc-2", "name": "paper_search", "arguments": {}},
        {"id": "tc-skip", "name": "rag", "arguments": {}},
        {"id": "tc-3", "name": "rag", "arguments": {}},
    ]

    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome)):
        outcome = asyncio.run(
            asyncio.wait_for(host.dispatch_tools(iteration=2, tool_calls=tool_calls), timeout=2.0)
        )

    assert completion_order == ["raw-3", "raw-2", "raw-1", "raw-0"]
    assert [m["tool_call_id"] for m in outcome.tool_messages] == [
        "tc-0",
        "tc-err",
        "tc-1",
        "tc-dup",
        "tc-2",
        "tc-skip",
        "tc-3",
    ]
    assert [m["content"] for m in outcome.tool_messages] == [
        "summary:rag:raw-0",
        "err msg",
        "summary:fallback_tool:raw-1",
        "dup notice",
        "summary:paper_search:raw-2",
        "skipped notice",
        "summary:rag:raw-3",
    ]
    assert outcome.sources == base_outcome.sources
    assert outcome.model_messages == base_outcome.model_messages
    assert outcome.tool_metadata_by_id == base_outcome.tool_metadata_by_id
    assert outcome.tool_call_statuses == base_outcome.tool_call_statuses
    assert outcome.terminate is True
    assert outcome.terminate_payload == base_outcome.terminate_payload
    assert outcome.pause is True
    assert outcome.pause_payload == base_outcome.pause_payload
    assert outcome.pause_tool_call_id == "tc-2"

    merged = with_transient_model_messages(
        [{"role": "assistant", "content": "", "tool_calls": tool_calls}, *outcome.tool_messages],
        outcome.model_messages,
    )
    assert merged[-2:] == [
        {"role": "user", "content": [img_0]},
        {"role": "user", "content": [img_2]},
    ]


def test_explore_dispatch_isolates_single_summary_failure_and_tracks_concurrent_usage() -> None:
    """Single-item failure degrades only that message to raw output without
    disrupting sibling summaries, across both real ``_summarize_tool_result``
    provider failures and unexpected exceptions; concurrent ``UsageTracker``
    totals and breakdown remain exact."""
    from deeptutor.agents.question.pipeline import _BaseLoopHost, _ExploreLoopHost
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.agentic.tool_dispatch import DispatchOutcome
    from deeptutor.runtime.stream_bus import StreamBus

    # Part A: Real _summarize_tool_result path with concurrent streams,
    # duplicate tool names, one failing call, and UsageTracker verification.
    pipeline = _make_pipeline()
    baseline = _seed_baseline_usage(pipeline)
    bus = _make_thinking_bus()

    async def _create(**kwargs: Any):
        user_msg = kwargs["messages"][1]["content"]
        if "RAW_FAIL" in user_msg:
            raise RuntimeError("upstream 503")
        if "RAW_A" in user_msg:

            async def _gen_a():
                await asyncio.sleep(0)
                yield _stream_chunk("Summary A.", usage=_usage_frame(10, 4))

            return _gen_a()

        async def _gen_c():
            yield _stream_chunk("Summary C.", usage=_usage_frame(20, 6))

        return _gen_c()

    host = _ExploreLoopHost(
        pipeline=pipeline,
        stream=bus,  # type: ignore[arg-type]
        context=UnifiedContext(user_message="quiz"),
        client=_client_with_create(_create),
    )
    base_outcome = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "tc-a", "name": "rag", "content": "RAW_A"},
            {"role": "tool", "tool_call_id": "tc-b", "name": "web_search", "content": "RAW_FAIL"},
            {"role": "tool", "tool_call_id": "tc-c", "name": "rag", "content": "RAW_C"},
        ],
        tool_call_statuses={"tc-a": "ok", "tc-b": "ok", "tc-c": "ok"},
    )
    tool_calls = [
        {"id": "tc-a", "name": "rag", "arguments": {}},
        {"id": "tc-b", "name": "web_search", "arguments": {}},
        {"id": "tc-c", "name": "rag", "arguments": {}},
    ]

    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome)):
        outcome = asyncio.run(
            asyncio.wait_for(host.dispatch_tools(iteration=1, tool_calls=tool_calls), timeout=2.0)
        )

    assert [m["content"] for m in outcome.tool_messages] == [
        "Summary A.",
        "RAW_FAIL",
        "Summary C.",
    ]
    assert _usage_delta(baseline, _usage_snapshot(pipeline)) == (2, 30, 10, 40)
    summarizer_rows = [
        row for row in pipeline.usage.breakdown() if row["agent_name"] == "tool_summarizer"
    ]
    assert len(summarizer_rows) == 1
    assert summarizer_rows[0]["stage"] == "tool:rag"
    assert summarizer_rows[0]["calls"] == 2
    assert summarizer_rows[0]["total_tokens"] == 40

    # Three distinct reflection call_ids, two complete and one error.
    states_by_call: dict[str, list[str | None]] = {}
    for ev in bus.progress_events:
        cid = str(ev["metadata"].get("call_id") or "")
        states_by_call.setdefault(cid, []).append(ev["metadata"].get("call_state"))
    assert len(states_by_call) == 3
    assert sorted(states_by_call.values()) == [
        ["running", "complete"],
        ["running", "complete"],
        ["running", "error"],
    ]

    # Part B: Unexpected Exception escaping _summarize_tool_result directly
    # (both multi-item concurrent path and single-item fast path).
    pipeline_b = _make_pipeline()
    host_b = _ExploreLoopHost(
        pipeline=pipeline_b,
        stream=StreamBus(),
        context=UnifiedContext(user_message="quiz"),
        client=object(),
    )

    async def _raising_summarize(
        *,
        tool_name: str,
        tool_result: str,
        iteration: int,
        stream: Any,
        client: Any,
    ) -> str:
        if tool_result == "BOOM":
            raise RuntimeError("unexpected summarizer crash")
        return f"ok:{tool_result}"

    pipeline_b._summarize_tool_result = _raising_summarize  # type: ignore[method-assign]

    multi_outcome = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "tc-1", "name": "rag", "content": "A"},
            {"role": "tool", "tool_call_id": "tc-2", "name": "rag", "content": "BOOM"},
            {"role": "tool", "tool_call_id": "tc-3", "name": "rag", "content": "C"},
        ],
        tool_call_statuses={"tc-1": "ok", "tc-2": "ok", "tc-3": "ok"},
    )
    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=multi_outcome)):
        res_multi = asyncio.run(
            host_b.dispatch_tools(
                iteration=1,
                tool_calls=[{"id": f"tc-{i}", "name": "rag", "arguments": {}} for i in (1, 2, 3)],
            )
        )
    assert [m["content"] for m in res_multi.tool_messages] == ["ok:A", "BOOM", "ok:C"]

    single_outcome = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "tc-only", "name": "rag", "content": "BOOM"}
        ],
        tool_call_statuses={"tc-only": "ok"},
    )
    with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=single_outcome)):
        res_single = asyncio.run(
            host_b.dispatch_tools(
                iteration=1,
                tool_calls=[{"id": "tc-only", "name": "rag", "arguments": {}}],
            )
        )
    assert res_single.tool_messages[0]["content"] == "BOOM"


def test_explore_dispatch_cancellation_drains_stream_close_and_skips_queued_tasks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """External ``CancelledError`` cancels active sibling summaries, lets an
    active stream's ``finally`` async ``close()`` finish without double-cancel,
    prevents semaphore-queued tasks from starting, and propagates cancellation."""
    from deeptutor.agents.question import pipeline as pipeline_mod
    from deeptutor.agents.question.pipeline import _BaseLoopHost, _ExploreLoopHost
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.agentic.tool_dispatch import DispatchOutcome

    monkeypatch.setattr(pipeline_mod, "TOOL_SUMMARIZER_MAX_CONCURRENCY", 2)

    async def _run() -> None:
        pipeline = _make_pipeline()
        baseline = _seed_baseline_usage(pipeline)
        bus = _make_thinking_bus()

        fast_in_read = asyncio.Event()
        slow_in_read = asyncio.Event()
        create_calls = 0

        class _FastCancelStream:
            def __init__(self) -> None:
                self.closed = False

            def __aiter__(self):
                return self

            async def __anext__(self):
                fast_in_read.set()
                await asyncio.Event().wait()
                raise AssertionError("unreachable")

            async def close(self) -> None:
                self.closed = True

        class _SlowCloseStream:
            def __init__(self) -> None:
                self.close_started = False
                self.close_completed = False
                self.close_cancelled = False

            def __aiter__(self):
                return self

            async def __anext__(self):
                slow_in_read.set()
                await asyncio.Event().wait()
                raise AssertionError("unreachable")

            async def close(self) -> None:
                self.close_started = True
                try:
                    # Yield across multiple ticks so a duplicate cancel from
                    # dispatch_tools would interrupt cleanup if not guarded.
                    await asyncio.sleep(0)
                    await asyncio.sleep(0)
                    self.close_completed = True
                except asyncio.CancelledError:
                    self.close_cancelled = True
                    raise

        fast_stream = _FastCancelStream()
        slow_stream = _SlowCloseStream()

        async def _create(**kwargs: Any):
            nonlocal create_calls
            create_calls += 1
            user_msg = kwargs["messages"][1]["content"]
            if "ITEM_0" in user_msg:
                return fast_stream
            if "ITEM_1" in user_msg:
                return slow_stream
            raise AssertionError("queued semaphore task should never start after cancellation")

        host = _ExploreLoopHost(
            pipeline=pipeline,
            stream=bus,  # type: ignore[arg-type]
            context=UnifiedContext(user_message="quiz"),
            client=_client_with_create(_create),
        )
        base_outcome = DispatchOutcome(
            tool_messages=[
                {"role": "tool", "tool_call_id": f"tc-{i}", "name": "rag", "content": f"ITEM_{i}"}
                for i in range(4)
            ],
            tool_call_statuses={f"tc-{i}": "ok" for i in range(4)},
        )
        tool_calls = [{"id": f"tc-{i}", "name": "rag", "arguments": {}} for i in range(4)]

        with patch.object(_BaseLoopHost, "dispatch_tools", AsyncMock(return_value=base_outcome)):
            dispatch_task = asyncio.create_task(
                host.dispatch_tools(iteration=1, tool_calls=tool_calls)
            )
            try:
                await asyncio.wait_for(fast_in_read.wait(), timeout=2.0)
                await asyncio.wait_for(slow_in_read.wait(), timeout=2.0)
                dispatch_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(dispatch_task, timeout=2.0)
            finally:
                if not dispatch_task.done():
                    dispatch_task.cancel()
                    await asyncio.gather(dispatch_task, return_exceptions=True)

        assert create_calls == 2
        assert fast_stream.closed is True
        assert slow_stream.close_started is True
        assert slow_stream.close_completed is True
        assert slow_stream.close_cancelled is False
        assert len(bus.progress_events) == 2
        assert all(ev["metadata"].get("call_state") == "running" for ev in bus.progress_events)
        assert _usage_delta(baseline, _usage_snapshot(pipeline)) == (0, 0, 0, 0)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Backward-compat helpers that still need to exist for legacy callers
# ---------------------------------------------------------------------------


def test_parse_exam_paper_to_templates_happy_path(monkeypatch, tmp_path: Path) -> None:
    """End-to-end of the mimic adapter, mocking out MinerU + the question
    extractor. Verifies that the JSON payload becomes a list of
    ``QuizTemplate`` with ``source="mimic"`` and the reference fields
    populated."""
    from deeptutor.agents.question import mimic_source

    parsed_dir = tmp_path / "parsed-001"
    parsed_dir.mkdir()
    questions_file = parsed_dir / "exam_questions.json"
    questions_file.write_text(
        json.dumps(
            {
                "questions": [
                    {
                        "question_text": "Define an eigenvalue.",
                        "question_type": "written",
                        "answer": "A scalar λ such that Av = λv …",
                    },
                    {
                        "question_text": "What is the rank of an identity matrix?",
                        "question_type": "choice",
                        "answer": "n",
                    },
                    # Blank rows must be skipped, not crash the loop.
                    {"question_text": "", "question_type": "written"},
                ]
            }
        )
    )

    # "parsed" mode reads an already-parsed dir; it never invokes the parse
    # layer, so only the question extractor needs stubbing.
    monkeypatch.setattr(mimic_source, "extract_questions_from_paper", lambda *a, **k: True)

    templates, trace = asyncio.run(
        mimic_source.parse_exam_paper_to_templates(
            parsed_dir,
            max_questions=10,
            paper_mode="parsed",
            output_dir=tmp_path,
        )
    )

    assert len(templates) == 2  # the blank row was filtered
    assert all(t.source == "mimic" for t in templates)
    assert templates[0].reference_question.startswith("Define")
    assert templates[0].reference_answer.startswith("A scalar")
    assert templates[1].question_type == "choice"
    assert trace["template_count"] == "2"
    assert trace["question_file"].endswith("exam_questions.json")


def test_parse_quiz_payload_tolerates_trailing_brace_prose() -> None:
    raw = (
        '{"question":"What is 2+2?","correct_answer":"4",'
        '"explanation":"basic arithmetic"} note: see {docs}'
    )
    parsed = QuestionPipeline._parse_quiz_payload(raw)
    assert parsed["question"] == "What is 2+2?"
    assert parsed["correct_answer"] == "4"
    assert parsed["explanation"] == "basic arithmetic"


_CODING_QUIZ = {
    "question_type": "coding",
    "question": (
        "Complete `total` so it returns the sum of `xs`:\n\n```python\ndef total(xs):\n    ...\n```"
    ),
    "options": None,
    "correct_answer": "```python\ndef total(xs):\n    return sum(xs)\n```",
    "explanation": "`sum()` adds up every element of the list.",
}


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(json.dumps(_CODING_QUIZ), id="bare-object"),
        pytest.param(
            "```json\n" + json.dumps(_CODING_QUIZ, indent=2) + "\n```", id="json-fenced-object"
        ),
    ],
)
def test_parse_quiz_payload_keeps_code_fences_inside_fields(raw: str) -> None:
    """``question`` is Markdown and a coding answer is code, so fields carry fences.

    The parser took the first fence in the reply for a wrapper around the
    JSON and parsed the code sample inside it instead, so the whole question
    came back as ``{}``.
    """
    assert QuestionPipeline._parse_quiz_payload(raw) == _CODING_QUIZ


def test_parse_quiz_payload_still_unwraps_a_fence_after_brace_prose() -> None:
    """The fence still wins over a JSON object in the prose ahead of it."""
    raw = (
        'Following the {"question_id": "q1"} template:\n'
        '```json\n{"question": "What is 2+2?", "correct_answer": "4", '
        '"explanation": "basic arithmetic"}\n```'
    )
    assert QuestionPipeline._parse_quiz_payload(raw) == {
        "question": "What is 2+2?",
        "correct_answer": "4",
        "explanation": "basic arithmetic",
    }


def test_coding_question_with_a_code_block_is_kept_without_a_repair_round() -> None:
    """The learner got ``[Generation failed] <topic>`` for every such question.

    The FINISH body was a valid question, but the parser returned ``{}`` for
    it, so the pipeline spent a repair round whose reply the same parser
    rejected again, then shipped the placeholder with ``N/A`` as the answer
    and the explanation.
    """
    from deeptutor.core.context import UnifiedContext

    pipeline = _make_pipeline()
    template = QuizTemplate(
        question_id="q1", topic="Python lists", question_type="coding", difficulty="easy"
    )
    body = json.dumps(_CODING_QUIZ)
    repair_calls: list[dict[str, Any]] = []

    async def _fake_repair_step(**kwargs: Any) -> LabeledStepResult:
        repair_calls.append(kwargs)
        return LabeledStepResult(label="FINISH", text=body)

    loop = AsyncMock(return_value=LoopOutcome(final_label="FINISH", final_text=body, iterations=1))
    with (
        patch("deeptutor.agents.question.pipeline.run_agentic_loop", loop),
        patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_repair_step),
    ):
        qa = asyncio.run(
            pipeline._quiz_one(
                template=template,
                question_number=1,
                total_questions=1,
                exploration_trace="",
                plan=QuizPlan(analysis="", templates=[template]),
                previous_pairs=[],
                image_attachments=[],
                context=UnifiedContext(user_message="quiz me"),
                stream=_StubStreamBus(),
                client=object(),
            )
        )

    assert repair_calls == []
    assert qa.question == _CODING_QUIZ["question"]
    assert qa.correct_answer == _CODING_QUIZ["correct_answer"]
    assert qa.metadata == {}


# ---------------------------------------------------------------------------
# plan starvation (#1318)
# ---------------------------------------------------------------------------


async def _plan_with_steps(
    steps: list[LabeledStepResult],
) -> tuple[QuizPlan, list[dict[str, Any]], list[dict[str, Any]]]:
    """Drive ``_plan`` against scripted labeled-step outcomes.

    Returns the plan, the bus's progress events, and the kwargs each
    ``_run_labeled_step`` call was made with.
    """
    pipeline = _make_pipeline()
    bus = _StubStreamBus()
    calls: list[dict[str, Any]] = []
    remaining = list(steps)

    async def _fake_step(**kwargs: Any) -> LabeledStepResult:
        calls.append(kwargs)
        return remaining.pop(0)

    with patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_step):
        plan = await pipeline._plan(
            user_message="quiz me on gradients",
            exploration_trace="",
            num_questions=2,
            difficulty="medium",
            allowed_types=[],
            per_type_counts={},
            stream=bus,
            client=object(),
        )
    return plan, bus.progress_events, calls


_PLAN_JSON = json.dumps(
    {
        "analysis": "two ideas",
        "templates": [
            {"question_id": "q1", "topic": "chain rule", "question_type": "short_answer"},
            {"question_id": "q2", "topic": "gradients", "question_type": "short_answer"},
        ],
    }
)


def test_plan_starved_by_reasoning_is_asked_again_with_less_thinking() -> None:
    """The reporter's quiz: round one is all scratchpad, so no quiz shipped.

    ``text=""`` alone could not justify a retry — it is also what a model
    with nothing to say returns — so the plan step degraded to zero templates
    and phase 3, which iterates them, emitted no questions at all.
    """
    plan, progress, calls = asyncio.run(
        _plan_with_steps(
            [
                LabeledStepResult(label="UNKNOWN", text="", reasoning_only=True),
                LabeledStepResult(label="FINISH", text=_PLAN_JSON),
            ]
        )
    )

    assert [t.topic for t in plan.templates] == ["chain rule", "gradients"]
    assert len(calls) == 2
    assert calls[0].get("reasoning_effort") is None
    assert calls[1]["reasoning_effort"] == RETRY_REASONING_EFFORT
    assert any("reasoning" in event["message"].lower() for event in progress)


def test_plan_that_answers_first_time_is_not_asked_twice() -> None:
    """The retry costs a whole LLM round; a healthy plan must not pay it."""
    plan, _progress, calls = asyncio.run(
        _plan_with_steps([LabeledStepResult(label="FINISH", text=_PLAN_JSON)])
    )

    assert len(plan.templates) == 2
    assert len(calls) == 1


def test_plan_holds_the_planner_to_the_requested_per_type_counts() -> None:
    """The quiz panel's per-type counts reach ``_plan``; the plan must honour them."""
    pipeline = _make_pipeline()
    raw = json.dumps(
        {"templates": [{"topic": f"Topic {i}", "question_type": "choice"} for i in range(1, 6)]}
    )

    async def _fake_step(**_kwargs: Any) -> LabeledStepResult:
        return LabeledStepResult(label="PLAN", text=raw)

    with patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_step):
        plan = asyncio.run(
            pipeline._plan(
                user_message="quiz me",
                exploration_trace="",
                num_questions=5,
                difficulty="",
                allowed_types=["choice", "fill_in_blank"],
                per_type_counts={"choice": 3, "fill_in_blank": 2},
                stream=_StubStreamBus(),
                client=object(),
            )
        )

    types = [t.question_type for t in plan.templates]
    assert types.count("choice") == 3
    assert types.count("fill_in_blank") == 2


def test_plan_still_empty_after_the_retry_fails_instead_of_returning_nothing() -> None:
    """Two starved rounds and no plan is the end of the road.

    The retry exists so a starved planner gets a second pass; when that pass
    is starved too there is no quiz to build, and returning an empty plan let
    phase 3 iterate nothing and ship a zero-question result (#1318). This PR
    settles the product question this test used to hold open: no templates
    fails, and the retry is still spent before it does.
    """
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(
            _plan_with_steps(
                [
                    LabeledStepResult(label="UNKNOWN", text="", reasoning_only=True),
                    LabeledStepResult(label="UNKNOWN", text="", reasoning_only=True),
                ]
            )
        )

    assert "retry" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# quiz repair starvation and honest failure accounting (#1508)
# ---------------------------------------------------------------------------


_QUIZ_JSON = json.dumps(
    {
        "question": "State the chain rule in one line.",
        "correct_answer": "dy/dx = (dy/du)(du/dx)",
        "explanation": "Compose the derivative of the outer with the inner.",
    }
)


def _quiz_template() -> QuizTemplate:
    return QuizTemplate(
        question_id="q1",
        topic="chain rule",
        question_type="short_answer",
        difficulty="medium",
    )


async def _repair_with_steps(
    steps: list[LabeledStepResult],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Drive ``_repair_quiz_payload`` against scripted labeled-step outcomes.

    Returns the payload it landed on, the bus's progress events, and the kwargs
    each ``_run_labeled_step`` call was made with.
    """
    pipeline = _make_pipeline()
    bus = _StubStreamBus()
    calls: list[dict[str, Any]] = []
    remaining = list(steps)

    async def _fake_step(**kwargs: Any) -> LabeledStepResult:
        calls.append(kwargs)
        return remaining.pop(0)

    with patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_step):
        payload = await pipeline._repair_quiz_payload(
            template=_quiz_template(),
            payload={},
            issues=["missing_question"],
            stream=bus,
            client=object(),
        )
    return payload or {}, bus.progress_events, calls


def test_starved_repair_round_is_asked_again_with_less_thinking() -> None:
    """The round that rescues a starved question can itself starve.

    A reasoning model that spends the whole ``repair`` budget thinking leaves no
    JSON behind, and nothing after this call asks again — so the learner got the
    ``[Generation failed]`` placeholder with the retry never spent (#1508).
    """
    payload, progress, calls = asyncio.run(
        _repair_with_steps(
            [
                LabeledStepResult(label="UNKNOWN", text="", reasoning_only=True),
                LabeledStepResult(label="FINISH", text=_QUIZ_JSON),
            ]
        )
    )

    assert len(calls) == 2
    assert calls[0].get("reasoning_effort") is None
    assert calls[1]["reasoning_effort"] == RETRY_REASONING_EFFORT
    assert payload["question"].startswith("State the chain rule")
    assert any("reasoning" in event["message"].lower() for event in progress)


def test_repair_that_answers_first_time_is_not_asked_twice() -> None:
    """The retry costs a whole LLM round; a repair that answered must not pay it."""
    payload, _progress, calls = asyncio.run(
        _repair_with_steps([LabeledStepResult(label="FINISH", text=_QUIZ_JSON)])
    )

    assert payload["correct_answer"]
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("language", "shape", "array_rule"),
    [
        (
            "en",
            '"options": {"A": "...", "B": "...", "C": "...", "D": "..."}',
            "Never write ``options`` as an array/list",
        ),
        (
            "zh",
            '"options": {"A": "...", "B": "...", "C": "...", "D": "..."}',
            "**不要**把 ``options`` 写成数组/列表",
        ),
    ],
)
def test_repair_prompt_spells_out_choice_options_object(
    language: str, shape: str, array_rule: str
) -> None:
    """The repair prompt must show the A–D object shape, not just the letters.

    The old wording ("provide exactly four options A/B/C/D") let the model
    answer with ``["A: 14", ...]``, which the choice schema rejects (#3810).
    """
    pipeline = _make_pipeline(language)
    bus = _StubStreamBus()
    calls: list[dict[str, Any]] = []
    repaired = {
        "question_type": "choice",
        "question": "Which number is prime?",
        "options": {"A": "14", "B": "17", "C": "18", "D": "20"},
        "correct_answer": "B",
        "explanation": "17 is prime.",
    }
    payload = {
        "question_type": "choice",
        "question": "",
        "options": None,
        "correct_answer": "",
        "explanation": "",
    }

    async def _fake_step(**kwargs: Any) -> LabeledStepResult:
        calls.append(kwargs)
        return LabeledStepResult(label="FINISH", text=json.dumps(repaired))

    with patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_step):
        result = asyncio.run(
            pipeline._repair_quiz_payload(
                template=_choice_template(),
                payload=payload,
                issues=["choice_options_must_be_a_to_d"],
                stream=bus,
                client=object(),
            )
        )

    assert result == repaired
    system_prompt = calls[0]["messages"][0]["content"]
    assert shape in system_prompt
    assert array_rule in system_prompt
    assert '{"A": "14", "B": "17", "C": "18", "D": "20"}' in system_prompt


_MALFORMED_CHOICE_FINISH = (
    '{"question":"Prime numbers below 20\nChoose from the following.",'
    '"options":{"A":"15","B":"17","C":"18","D":"19"},"correct_answer":"B,D",'
    '"explanation":"17 and 19 are prime."}'
)


def _quiz_one_with_repair(
    repair_text: str,
    *,
    template: QuizTemplate | None = None,
    finish_text: str = _MALFORMED_CHOICE_FINISH,
) -> tuple[QuizPair, list[dict[str, Any]]]:
    """Replay a scripted FINISH (default: the #3810 fixture) plus repair."""
    from deeptutor.core.context import UnifiedContext

    pipeline = _make_pipeline()
    template = template or _choice_template()
    repair_calls: list[dict[str, Any]] = []

    async def _fake_repair_step(**kwargs: Any) -> LabeledStepResult:
        repair_calls.append(kwargs)
        return LabeledStepResult(label="FINISH", text=repair_text)

    loop = AsyncMock(
        return_value=LoopOutcome(final_label="FINISH", final_text=finish_text, iterations=1)
    )
    with (
        patch("deeptutor.agents.question.pipeline.run_agentic_loop", loop),
        patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_repair_step),
    ):
        qa = asyncio.run(
            pipeline._quiz_one(
                template=template,
                question_number=1,
                total_questions=1,
                exploration_trace="",
                plan=QuizPlan(analysis="", templates=[template]),
                previous_pairs=[],
                image_attachments=[],
                context=UnifiedContext(user_message="quiz me"),
                stream=_StubStreamBus(),
                client=object(),
            )
        )
    return qa, repair_calls


def test_quiz_one_turns_a_labeled_options_array_from_repair_into_a_valid_item() -> None:
    """The malformed-newline fixture plus the reported repair reply (#3810)."""
    repair_text = json.dumps(
        {
            "question_type": "choice",
            "question": "Which of these numbers is prime?",
            "options": ["A: 14", "B: 17", "C: 18", "D: 20"],
            "correct_answer": "B",
            "explanation": "17 is prime; 14, 18 and 20 are composite.",
        }
    )

    qa, repair_calls = _quiz_one_with_repair(repair_text)

    assert len(repair_calls) == 1
    assert qa.question == "Which of these numbers is prime?"
    assert qa.options == {"A": "14", "B": "17", "C": "18", "D": "20"}
    assert qa.correct_answer == "B"
    assert qa.metadata == {}


def test_quiz_one_keeps_an_unlabeled_options_array_failed_after_repair() -> None:
    """Strict validation is unchanged for arrays that are not labeled A–D."""
    repair_text = json.dumps(
        {
            "question_type": "choice",
            "question": "Which of these numbers is prime?",
            "options": ["14", "17", "18", "20"],
            "correct_answer": "B",
            "explanation": "17 is prime; 14, 18 and 20 are composite.",
        }
    )

    qa, repair_calls = _quiz_one_with_repair(repair_text)

    assert len(repair_calls) == 1
    assert qa.options is None
    assert "choice_options_must_be_a_to_d" in qa.metadata["issues"]


# Duplicate ``"A"`` option key: the decoder keeps the last value (``8``), so
# publishing this item would grade ``8 + 5`` correct against ``A,C``.
_DUPLICATE_KEY_FINISH = (
    '{"question": "Which are prime?", "options": {"A": "2", "A": "8", '
    '"B": "4", "C": "5", "D": "6"}, "correct_answer": "A,C", '
    '"explanation": "2 and 5 are prime."}'
)


def test_quiz_one_successful_repair_of_duplicate_keys_is_gradable() -> None:
    """A clean repair (even echoing the internal marker) yields a valid,
    gradable item; the marker never reaches the repair model."""
    repair_text = json.dumps(
        {
            "question_type": "multiple_select",
            "question": "Which are prime?",
            "options": {"A": "2", "B": "4", "C": "5", "D": "6"},
            "correct_answer": "A,C",
            "explanation": "2 and 5 are prime.",
            "__duplicate_json_keys__": ["A"],
        }
    )

    qa, repair_calls = _quiz_one_with_repair(
        repair_text,
        template=_multiple_select_template(),
        finish_text=_DUPLICATE_KEY_FINISH,
    )

    assert len(repair_calls) == 1
    repair_prompt = repair_calls[0]["messages"][1]["content"]
    assert "__duplicate_json_keys__" not in repair_prompt
    assert qa.options == {"A": "2", "B": "4", "C": "5", "D": "6"}
    assert qa.correct_answer == "A,C"
    assert qa.metadata == {}


def test_quiz_one_unsuccessful_repair_is_not_gradable() -> None:
    """Repair returning the same duplicate key leaves the item failed and
    stripped of everything gradable."""
    qa, repair_calls = _quiz_one_with_repair(
        _DUPLICATE_KEY_FINISH,
        template=_multiple_select_template(),
        finish_text=_DUPLICATE_KEY_FINISH,
    )

    assert len(repair_calls) == 1
    assert "duplicate_json_keys" in qa.metadata["issues"]
    assert qa.options is None
    assert qa.correct_answer == "N/A"
    assert qa.explanation == "N/A"


def test_mixed_batch_publishes_only_valid_and_counts_failed(monkeypatch) -> None:
    """One unresolved failure + one valid question: the failure reaches
    neither the streamed cards nor the final results, the valid question
    is retained, and the summary counts stay accurate."""
    from contextlib import asynccontextmanager

    from deeptutor.core.context import UnifiedContext

    pipeline = _make_pipeline()
    bus = _StubStreamBus()

    @asynccontextmanager
    async def _fake_stage(*args: Any, **kwargs: Any):
        yield None

    async def _fake_result(payload: dict[str, Any], **kwargs: Any) -> None:
        bus.contents.append({"text": "result", "metadata": payload})

    bus.stage = _fake_stage  # type: ignore[attr-defined]
    bus.result = _fake_result  # type: ignore[attr-defined]

    finishes = [
        _DUPLICATE_KEY_FINISH,
        json.dumps(
            {
                "question": "Capital of France?",
                "options": {"A": "Paris", "B": "London", "C": "Rome", "D": "Berlin"},
                "correct_answer": "A",
                "explanation": "Paris is the capital of France.",
            }
        ),
    ]

    async def _fake_loop(**kwargs: Any) -> LoopOutcome:
        return LoopOutcome(final_label="FINISH", final_text=finishes.pop(0), iterations=1)

    async def _fake_repair_step(**kwargs: Any) -> LabeledStepResult:
        return LabeledStepResult(label="FINISH", text=_DUPLICATE_KEY_FINISH)

    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.build_openai_client",
        lambda config: object(),
    )
    templates = [
        QuizTemplate(
            question_id="q_1", topic="primes", question_type="multiple_select", difficulty="easy"
        ),
        QuizTemplate(
            question_id="q_2", topic="capitals", question_type="choice", difficulty="easy"
        ),
    ]
    with (
        patch("deeptutor.agents.question.pipeline.run_agentic_loop", side_effect=_fake_loop),
        patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_repair_step),
    ):
        payload = asyncio.run(
            pipeline.run(
                context=UnifiedContext(user_message="quiz me"),
                user_message="quiz me",
                num_questions=2,
                templates_override=templates,
                stream=bus,
            )
        )

    streamed = [
        event["metadata"]["qa_pair"]
        for event in bus.contents
        if event["metadata"].get("call_kind") == CALL_KIND_QUIZ_QUESTION
    ]
    assert [qa["question_id"] for qa in streamed] == ["q_2"]

    summary = payload["summary"]
    assert summary["completed"] == 1
    assert summary["failed"] == 1
    assert summary["success"] is False
    assert [item["qa_pair"]["question_id"] for item in summary["results"]] == ["q_2"]
    assert "Which are prime?" not in payload["response"]


def test_all_questions_failed_tells_the_user_and_suggests_retrying() -> None:
    """Custom mode, single question, generation and repair both invalid.

    The streamed introduction ("Here's a quiz...") must not be the whole
    final reply when no usable question survives: the learner needs explicit
    feedback that generation failed and a suggestion to retry, not a quiz
    announcement with no card behind it.
    """
    pipeline = _make_pipeline()
    plan = QuizPlan(
        analysis="primes",
        templates=[
            QuizTemplate(
                question_id="q_1",
                topic="primes",
                question_type="multiple_select",
                difficulty="easy",
            )
        ],
    )
    payload = pipeline._build_result_payload(
        plan,
        [],
        is_mimic=False,
        finish_text="Here's a quiz on prime numbers.",
        failed_count=1,
    )

    summary = payload["summary"]
    assert summary["completed"] == 0
    assert summary["failed"] == 1
    assert summary["success"] is False
    assert summary["results"] == []
    response = payload["response"]
    assert "Here's a quiz on prime numbers." in response
    assert "couldn't generate" in response
    assert "try again" in response.lower()


def test_all_failed_streams_notice_into_visible_and_saved_reply(monkeypatch) -> None:
    """The retry notice must reach the chat bubble, not only the payload.

    Chat rebuilds the visible reply from content events and session
    persistence captures the same events, so a notice that only lives in
    ``payload["response"]`` never shows and is lost on reload. With a
    non-empty introduction already streamed, the final visible/saved reply
    must contain the introduction and the notice exactly once each, with
    no quiz card.
    """
    from deeptutor.core.context import UnifiedContext
    from deeptutor.core.stream import StreamEventType
    from deeptutor.runtime.stream_bus import StreamBus
    from deeptutor.services.session._turn_runtime_shared import (
        _should_capture_assistant_content,
    )

    pipeline = _make_pipeline()
    bus = StreamBus()
    context = UnifiedContext(user_message="quiz me", session_id="all-failed-test")
    monkeypatch.setattr(
        "deeptutor.agents.question.pipeline.build_openai_client", lambda config: object()
    )
    monkeypatch.setattr(pipeline, "_prepare_pageindex_tools", AsyncMock())

    async def explore(*, stream, **kwargs):
        await stream.content("Here's a quiz on prime numbers.", source="question")
        return "Here's a quiz on prime numbers.", "exploration"

    monkeypatch.setattr(pipeline, "_explore", explore)
    plan = QuizPlan(
        analysis="primes",
        templates=[
            QuizTemplate(
                question_id="q_1",
                topic="primes",
                question_type="multiple_select",
                difficulty="easy",
            )
        ],
    )
    monkeypatch.setattr(pipeline, "_plan", AsyncMock(return_value=plan))

    async def quiz_one(*, template: QuizTemplate, **kwargs: Any) -> QuizPair:
        return QuizPair(
            question_id=template.question_id,
            question="Which are prime?",
            question_type=template.question_type,
            options={"A": "2", "B": "4", "C": "5", "D": "9"},
            correct_answer="A,C",
            explanation="2 and 5 are prime.",
            metadata={"issues": ["duplicate_json_keys"]},
        )

    monkeypatch.setattr(pipeline, "_quiz_one", AsyncMock(side_effect=quiz_one))

    async def run():
        payload = await pipeline.run(
            context=context, user_message="quiz me", num_questions=1, stream=bus
        )
        await bus.close()
        return payload, [event async for event in bus.subscribe()]

    payload, events = asyncio.run(run())
    assert payload["summary"]["completed"] == 0
    assert payload["summary"]["results"] == []
    # No quiz card was streamed for the failed question.
    assert not any(
        (event.metadata or {}).get("call_kind") == CALL_KIND_QUIZ_QUESTION for event in events
    )
    notice = pipeline._t("notices.all_questions_failed")
    # Visible reply (content events) and saved reply (captured subset)
    # each carry introduction + notice exactly once.
    for reply in (
        "".join(event.content or "" for event in events if event.type == StreamEventType.CONTENT),
        "".join(
            event.content or "" for event in events if _should_capture_assistant_content(event)
        ),
    ):
        assert reply.count("Here's a quiz on prime numbers.") == 1
        assert reply.count(notice) == 1


@pytest.mark.parametrize(
    ("language", "skipped", "retry"),
    [("en", "skipped", "try again"), ("zh", "跳过", "重试")],
)
def test_failed_question_notices_say_skipped_and_suggest_retry(
    language: str, skipped: str, retry: str
) -> None:
    """The repair warning must not imply a failed question is still shown,
    and the all-failed notice must suggest retrying, in both languages."""
    pipeline = _make_pipeline(language)
    assert skipped in pipeline._t("notices.repair_failed")
    notice = pipeline._t("notices.all_questions_failed")
    assert skipped in notice
    assert retry in notice.lower()


def _quiz_pair(question: str, *, issues: list[str]) -> QuizPair:
    return QuizPair(
        question_id="q1",
        question=question,
        question_type="short_answer",
        correct_answer="N/A" if issues else "42",
        explanation="N/A" if issues else "arithmetic",
        topic="chain rule",
        difficulty="medium",
        metadata={"issues": issues} if issues else {},
    )


def _summary_for(pairs: list[QuizPair]) -> dict[str, Any]:
    pipeline = _make_pipeline()
    plan = QuizPlan(analysis="two ideas", templates=[_quiz_template(), _quiz_template()])
    payload = pipeline._build_result_payload(plan, pairs, is_mimic=False, finish_text="preface")
    return payload["summary"]


def test_unrepaired_question_is_counted_as_failed_in_the_envelope() -> None:
    """The envelope read a key nothing ever writes.

    ``metadata["error"]`` is set nowhere in the pipeline, so a quiz of
    ``[Generation failed]`` placeholders still reported ``success=True`` and
    ``failed=0`` — the reason #1508 left no trace of having failed. ``issues``
    is recomputed after the repair attempt, so what survives it is the question
    the learner actually got.
    """
    broken = _quiz_pair("[Generation failed] chain rule", issues=["missing_question"])
    good = _quiz_pair("What is 2+2?", issues=[])

    summary = _summary_for([broken, good])

    assert summary["completed"] == 1
    assert summary["failed"] == 1
    assert summary["success"] is False
    # The failed item is counted, not published as a gradable result.
    assert [item["qa_pair"]["question"] for item in summary["results"]] == ["What is 2+2?"]


def test_a_clean_quiz_is_still_reported_successful() -> None:
    """The other direction: counting issues must not turn into always-failed."""
    summary = _summary_for(
        [_quiz_pair("What is 2+2?", issues=[]), _quiz_pair("And 3+3?", issues=[])]
    )

    assert summary["completed"] == 2
    assert summary["failed"] == 0
    assert summary["success"] is True


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ("none", "none"),
        ("minimal", "minimal"),
        ("minimum", "minimum"),
        ("high", RETRY_REASONING_EFFORT),
        (None, RETRY_REASONING_EFFORT),
    ],
)
def test_reasoning_retry_does_not_turn_thinking_back_on(configured, expected) -> None:
    """The plan and repair retries lower thinking; with it already off, they must keep it off."""
    pipeline = _make_pipeline()
    pipeline.reasoning_effort = configured
    seen: list[Any] = []

    def _capture(**kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs["reasoning_effort"])
        return {}

    with patch("deeptutor.agents.question.pipeline.build_completion_kwargs", side_effect=_capture):
        pipeline._completion_kwargs(256, RETRY_REASONING_EFFORT)

    assert seen == [expected]


@pytest.mark.parametrize(
    "template,question,key,solved",
    [
        (_choice_template(), "What is 2 + 3?", "A", "B"),
        (_fill_in_blank_template(), "1 + 1 = ____", "99", "2"),
    ],
)
@pytest.mark.parametrize("fixed", [True, False])
def test_optional_blind_answer_check_repairs_then_rechecks(template, question, key, solved, fixed):
    from deeptutor.agents.question.request_config import build_question_runtime_config
    from deeptutor.core.context import UnifiedContext

    pipeline = _make_pipeline()
    pipeline.runtime_config = build_question_runtime_config(
        base_config={"capabilities": {"deep_question": {"verify_answer_keys": True}}}
    )
    item = {"question": question, "correct_answer": key, "explanation": "private rationale"}
    if key == "A":
        item["options"] = dict(zip("ABCD", "4567"))
    loop = AsyncMock(
        return_value=LoopOutcome(final_label="FINISH", final_text=json.dumps(item), iterations=1)
    )
    check = {"correct_answer": solved}
    steps = AsyncMock(
        side_effect=[
            LabeledStepResult(label="FINISH", text=json.dumps(value))
            for value in (check, {**item, "correct_answer": solved if fixed else key}, check)
        ]
    )
    with (
        patch("deeptutor.agents.question.pipeline.run_agentic_loop", loop),
        patch.object(pipeline, "_run_labeled_step", steps),
    ):
        qa = asyncio.run(
            pipeline._quiz_one(
                template=template,
                question_number=1,
                total_questions=1,
                exploration_trace="",
                plan=QuizPlan(analysis="", templates=[template]),
                previous_pairs=[],
                image_attachments=[],
                context=UnifiedContext(user_message="quiz me"),
                stream=_StubStreamBus(),
                client=object(),
            )
        )
    assert steps.await_count == 3
    for call in (steps.await_args_list[0], steps.await_args_list[2]):
        assert call.kwargs["tool_schemas"] is None
        assert "private rationale" not in str(call.kwargs["messages"])
        request = json.loads(call.kwargs["messages"][-1]["content"])
        assert set(request) <= {"question", "question_type", "options"}
        assert request["question"] == question
    if fixed:
        assert not qa.metadata.get("issues")
        assert qa.correct_answer == solved
    else:
        assert qa.metadata["issues"] == ["answer_key_unconfirmed"]

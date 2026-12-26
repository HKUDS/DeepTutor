"""Qualitative statement-choice cards: label guards and complete-option contract."""

from __future__ import annotations

import json

import pytest

from deeptutor.learning.storage import LearningStore
from deeptutor.tools.mastery_tool import (
    MasteryAssessTool,
    MasteryBuildTool,
    MasteryQuizTool,
)


def _store_init_factory(root):
    def _init(self, root_arg=None):
        from pathlib import Path

        self._root = Path(root) / "learning"
        self._root.mkdir(parents=True, exist_ok=True)

    return _init


@pytest.fixture
def path_id(tmp_path, monkeypatch):
    monkeypatch.setattr(LearningStore, "__init__", _store_init_factory(tmp_path))
    return "test_path"


async def _build_basic(path_id):
    return await MasteryBuildTool().execute(
        _mastery_path_id=path_id,
        mode="replace",
        modules=[
            {
                "name": "Module 1",
                "knowledge_points": [
                    {"name": "Truth tables", "type": "memory"},
                    {"name": "Why XOR matters", "type": "concept"},
                ],
            }
        ],
    )


async def _open_concept_choice_card(path_id):
    build = json.loads((await _build_basic(path_id)).content)
    concept_id = next(
        p["id"] for p in build["map"]["modules"][0]["knowledge_points"] if p["type"] == "concept"
    )
    posed = await MasteryQuizTool().execute(
        _mastery_path_id=path_id,
        knowledge_point_id=concept_id,
        question="Which statement explains XOR?",
        question_type="choice",
        options=[
            {"label": "A", "body": "XOR is true when both inputs match."},
            {"label": "B", "body": "XOR is true when exactly one input is true."},
        ],
        expected_answer="XOR is true when exactly one input is true.",
        explanation="XOR is true when exactly one input is true.",
    )
    assert posed.success, posed.content
    return concept_id


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["B 不平稳", "B, not sure", "B or C"])
async def test_unparsed_option_label_does_not_grade_an_open_choice_card(
    path_id, monkeypatch, message
):
    from deeptutor.learning import semantic_assessment

    async def judge(_config, items):
        raise AssertionError("an unparsed card label must not reach the qualitative judge")

    concept_id = await _open_concept_choice_card(path_id)
    monkeypatch.setattr(semantic_assessment, "judge_answers", judge)
    result = await MasteryAssessTool().execute(
        _mastery_path_id=path_id,
        _mastery_session_mode="study",
        _session_id="s1",
        _turn_id="t1",
        knowledge_point_id=concept_id,
        _learner_message=message,
    )
    assert result.success is False
    payload = json.loads(result.content)
    assert payload["status"] == "card_selection_unclear"
    assert payload["recorded"] is False
    assert "mastery_quiz" in payload["instruction"]
    progress = LearningStore().load(path_id)
    assert not [e for e in progress.learning_evidence if e.assessment_type == "qualitative"]
    assert not progress.qualitative_mastery.get(concept_id)


@pytest.mark.asyncio
async def test_long_explanation_that_mentions_a_label_is_still_assessed(path_id, monkeypatch):
    from deeptutor.learning import semantic_assessment

    answers: list[str] = []

    async def judge(_config, items):
        answers.extend(item["answer"] for item in items)
        return {
            item["question_id"]: semantic_assessment.Verdict(
                result="partial",
                confidence=0.9,
                feedback="The general condition is still missing.",
                missing="the general condition",
            )
            for item in items
        }

    concept_id = await _open_concept_choice_card(path_id)
    monkeypatch.setattr(semantic_assessment, "judge_answers", judge)
    explanation = (
        "B is correct because XOR is true when exactly one input is true; "
        "the two-input truth table has four rows and two of them have exactly one true input."
    )
    result = await MasteryAssessTool().execute(
        _mastery_path_id=path_id,
        _mastery_session_mode="study",
        _session_id="s1",
        _turn_id="t1",
        knowledge_point_id=concept_id,
        _learner_message=explanation,
    )
    assert result.success, result.content
    payload = json.loads(result.content)
    assert payload["result"] == "partial"
    assert answers == [explanation]
    assert "correct option must state this missing element" in payload["next_step"]


def test_statement_card_contract_requires_a_complete_correct_option():
    quiz = MasteryQuizTool().get_definition().description
    assess = MasteryAssessTool().get_definition().description
    assert "every facet" in quiz and "graded partial again" in quiz
    assert "refuses" in assess and "re-present the card" in assess

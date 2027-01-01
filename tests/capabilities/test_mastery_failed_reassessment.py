"""A failed re-assessment after an earlier pass never credits this attempt (#4211)."""

import json

import pytest

from deeptutor.capabilities.mastery import tools
from deeptutor.learning import semantic_assessment as semantic
from deeptutor.learning.models import KnowledgeType, LearnerMasteryOverride
from tests.capabilities.test_mastery_question_groups import service as service


def _concept_mastered(tx):
    tx.progress.modules[0].knowledge_points[0].type = KnowledgeType.CONCEPT
    tx.progress.qualitative_mastery["kp1"] = True
    tx.progress.mastery_levels["kp1"] = 1.0
    tx.touch()


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["incorrect", "partial"])
async def test_failed_reassessment_keeps_the_earlier_pass_and_says_so(service, monkeypatch, result):
    service.store.mutate("p", _concept_mastered)

    async def judge(config, items):
        return {
            "kp1": semantic.Verdict(
                result=result, confidence=0.99, feedback="The two roles are reversed."
            )
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(tools, "_new_service", lambda: service)

    outcome = await tools.MasteryAssessTool().execute(
        _mastery_path_id="p",
        knowledge_point_id="kp1",
        _learner_message="The claim is the data and the evidence is the author's position.",
    )

    assert outcome.success
    payload = json.loads(outcome.content)
    assert payload["result"] == result
    assert payload["passed"] is False
    assert payload["mastered"] is True
    # The gate stays cleared (by earlier evidence), but the instruction must
    # not tell the tutor that this failed attempt cleared it.
    assert "already marked as mastered" in payload["instruction"]
    assert "This cleared the objective's gate" not in payload["instruction"]
    progress = service.store.load("p")
    assert progress.qualitative_mastery["kp1"] is True
    assert progress.mastery_levels["kp1"] == 1.0


@pytest.mark.asyncio
async def test_failed_reassessment_on_learner_override_does_not_claim_earlier_answer(
    service, monkeypatch
):
    def override(tx):
        tx.progress.modules[0].knowledge_points[0].type = KnowledgeType.CONCEPT
        tx.progress.learner_mastery_overrides["kp1"] = LearnerMasteryOverride(
            knowledge_point_id="kp1"
        )
        tx.touch()

    service.store.mutate("p", override)

    async def judge(config, items):
        return {
            "kp1": semantic.Verdict(result="incorrect", confidence=0.99, feedback="Still missing.")
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    monkeypatch.setattr(tools, "_new_service", lambda: service)

    outcome = await tools.MasteryAssessTool().execute(
        _mastery_path_id="p",
        knowledge_point_id="kp1",
        _learner_message="A guess.",
    )

    assert outcome.success
    payload = json.loads(outcome.content)
    assert payload["result"] == "incorrect"
    assert payload["passed"] is False
    assert payload["mastered"] is True
    # A learner override has no earlier answer to point at.
    assert "already marked as mastered" in payload["instruction"]
    assert "earlier answer" not in payload["instruction"]
    progress = service.store.load("p")
    assert "kp1" in progress.learner_mastery_overrides
    assert progress.qualitative_mastery.get("kp1") is not True


def test_passing_verdicts_keep_the_passing_instructions():
    assert tools._assess_next_move(False, {"action": "lesson"}).startswith(
        "The gate is not cleared"
    )
    assert tools._assess_next_move(True, {"action": "lesson"}).startswith(
        "This cleared the objective's gate."
    )
    assert tools._assess_next_move(True, {"action": "complete"}).startswith(
        "This cleared the objective's gate and the path is complete."
    )

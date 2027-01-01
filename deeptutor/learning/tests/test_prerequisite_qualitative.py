"""Independent prerequisite receipt checks using the real MasteryAssessTool."""

from unittest.mock import AsyncMock

import pytest

from deeptutor.capabilities.mastery import tools
from deeptutor.learning import semantic_assessment
from deeptutor.learning.models import KnowledgePoint, LearningModule, LearningProgress
from deeptutor.learning.prerequisite_check import change_prerequisite_check, prerequisite_check_view
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore


@pytest.fixture
def qualitative_check_service(tmp_path, monkeypatch):
    store = LearningStore(tmp_path / "learning")
    store.save(
        LearningProgress(
            book_id="path",
            name="Transaction reasoning",
            modules=[
                LearningModule(
                    id="m",
                    name="Database transactions",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(
                            id="origin",
                            name="Apply transaction rollback",
                            module_id="m",
                            type="procedure",
                            prerequisite_ids=["concept"],
                        ),
                        KnowledgePoint(
                            id="concept",
                            name="Transaction atomicity",
                            module_id="m",
                            type="concept",
                        ),
                    ],
                )
            ],
        )
    )
    service = LearningService(store)
    # Legitimate ordinary Review of a previously mastered prerequisite.
    service.set_learner_mastery_override("path", "concept", mastered=True)
    monkeypatch.setattr(tools, "_new_service", lambda: service)
    monkeypatch.setattr(tools, "_sync_qualitative_to_question_bank", AsyncMock())
    return service


def _start(service):
    return change_prerequisite_check(
        service.store,
        "path",
        action="start",
        request_id="start",
        expected_revision=service.store.load("path").version,
        origin_id="origin",
        prerequisite_id="concept",
        session_id="study1",
    ).prerequisite_check


async def _assess(message, turn_id, mode="study", *, card_id=""):
    result = await tools.MasteryAssessTool().execute(
        _mastery_path_id="path",
        _mastery_session_mode=mode,
        _session_id="study1",
        _turn_id=turn_id,
        _learner_message=message,
        _mastery_answer_question_id=card_id,
        knowledge_point_id="concept",
    )
    assert result.success, result.content
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize("earlier_mode", ["review", "study"])
async def test_prerequisite_qualitative_followup_requires_same_visit(
    qualitative_check_service, monkeypatch, earlier_mode
):
    service = qualitative_check_service
    answers = []

    async def judge(_config, items):
        # Several replies arrive as ordered turns (#3539).
        item = items[0]
        turns = [turn["text"] for turn in item.get("learner_turns", [])]
        answer = "\n\n".join(turns) if turns else item["answer"]
        answers.append(answer)
        return {
            "concept": semantic_assessment.Verdict(
                result="partial" if len(answers) == 1 else "correct",
                confidence=0.99,
                feedback="Complete" if len(answers) == 2 else "Explain what happens on failure",
                reference_answer="Atomicity means all transaction operations succeed or fail together.",
                missing="What happens on failure?" if len(answers) == 1 else "",
            )
        }

    monkeypatch.setattr(semantic_assessment, "judge_answers", judge)
    check = _start(service) if earlier_mode == "study" else None
    await _assess("All operations form one unit.", "first", earlier_mode)
    if check is None:
        check = _start(service)
    await _assess("On a failure, roll back the completed operations.", "followup")
    progress = service.store.load("path")
    assert answers == [
        "All operations form one unit.",
        "All operations form one unit.\n\nOn a failure, roll back the completed operations.",
    ]
    assert len(progress.learning_evidence) == 2
    assert progress.learning_evidence[-1].result == "correct"
    assert progress.learning_evidence[-1].learner_answer == answers[-1]
    latest = prerequisite_check_view(progress)["latest_result"]
    if earlier_mode == "study":
        assert progress.learning_evidence[-1].prerequisite_check_id == check.check_id
        assert latest["result"] == "correct"
    else:
        assert progress.learning_evidence[-1].prerequisite_check_id == ""
        assert latest is None


@pytest.mark.asyncio
@pytest.mark.parametrize("issued_mode", ["review", "study"])
async def test_prerequisite_qualitative_choice_receipt_requires_bound_card(
    qualitative_check_service, monkeypatch, issued_mode
):
    service = qualitative_check_service
    check = _start(service)
    correct_body = "All transaction operations succeed or fail as one unit."
    posted = await tools.MasteryQuizTool().execute(
        _mastery_path_id="path",
        _mastery_session_mode=issued_mode,
        _session_id="study1",
        _turn_id="card-turn",
        knowledge_point_id="concept",
        question="Which statement describes transaction atomicity?",
        expected_answer="A",
        question_type="choice",
        options=[f"A: {correct_body}", "B: Transactions always complete individually."],
    )
    assert posted.success, posted.content
    pending = service.store.get_active_interaction("path").question
    selected = pending.expected_answer
    assert pending.choice_map[selected] == correct_body
    # User switches back to Study before submitting the ordinary Review card.
    service.grade_interaction(
        "path",
        question_id=pending.question_id,
        answer=selected,
        session_id="study1",
        turn_id="answer-turn",
        mastery_mode="study",
    )

    async def judge(_config, items):
        assert items[0]["answer"] == correct_body
        return {
            "concept": semantic_assessment.Verdict(
                result="correct",
                confidence=0.99,
                feedback="Correct",
                reference_answer=correct_body,
            )
        }

    monkeypatch.setattr(semantic_assessment, "judge_answers", judge)
    await _assess(selected, "answer-turn", card_id=pending.question_id)
    progress = service.store.load("path")
    assert progress.learning_evidence[-1].assessment_type == "qualitative"
    assert progress.learning_evidence[-1].result == "correct"
    assert progress.learning_evidence[-1].learner_answer == correct_body
    latest = prerequisite_check_view(progress)["latest_result"]
    if issued_mode == "study":
        assert progress.learning_evidence[-1].prerequisite_check_id == check.check_id
        assert latest["result"] == "correct"
    else:
        assert progress.learning_evidence[-1].prerequisite_check_id == ""
        assert latest is None

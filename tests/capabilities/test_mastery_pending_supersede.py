"""An unanswered card must not block a fresh card for another objective."""

import pytest

from deeptutor.learning.models import (
    InteractionStatus,
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    PendingQuestion,
)
from deeptutor.learning.service import LearningService, MasteryInteractionError
from deeptutor.learning.storage import LearningStore


def card(question_id, kp_id, expected="alpha"):
    return PendingQuestion(
        question_id=question_id,
        knowledge_point_id=kp_id,
        module_id="m",
        prompt="Name this.",
        expected_answer=expected,
        explanation="PRIVATE explanation",
    )


@pytest.fixture
def service(tmp_path):
    svc = LearningService(LearningStore(tmp_path))
    svc.save(
        LearningProgress(
            book_id="p",
            modules=[
                LearningModule(
                    id="m",
                    name="Module",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(id=kp, name=kp, type=KnowledgeType.MEMORY, module_id="m")
                        for kp in ["kp1", "kp2"]
                    ],
                )
            ],
        )
    )
    return svc


def test_retain_supersedes_an_unanswered_card_for_another_objective(service):
    service.register_question("p", card("q1", "kp1"), session_id="s")
    progress, active, created = service.register_question(
        "p", card("q2", "kp2", "beta"), session_id="s"
    )

    assert created is True
    assert active.interaction_id == "q2"
    assert progress.pending_question is not None
    assert progress.pending_question.question_id == "q2"
    assert service.store.get_interaction("p", "q1").status is InteractionStatus.ABANDONED
    assert progress.mastery_levels == {}
    assert progress.quiz_attempts == []


def test_same_objective_retain_still_replays_the_open_card(service):
    service.register_question("p", card("q1", "kp1"), session_id="s")
    _, active, created = service.register_question(
        "p", card("q2", "kp1", "another"), session_id="s"
    )

    assert created is False
    assert active.interaction_id == "q1"
    assert service.store.get_active_interaction("p").interaction_id == "q1"


def test_answered_card_for_another_objective_is_not_silently_dropped(service):
    service.register_question("p", card("q1", "kp1"), session_id="s")
    answered = service.record_question_answer("p", "alpha", interaction_id="q1")
    assert answered.status is InteractionStatus.ANSWERED

    _, active, created = service.register_question("p", card("q2", "kp2", "beta"), session_id="s")

    assert created is False
    assert active.interaction_id == "q1"
    assert service.store.get_active_interaction("p").status is InteractionStatus.ANSWERED


def test_invalid_replacement_for_another_objective_leaves_old_card_ready(service):
    service.register_question("p", card("q1", "kp1"), session_id="s")

    with pytest.raises(MasteryInteractionError, match="Unknown objective"):
        service.register_question("p", card("q2", "missing-objective", "beta"), session_id="s")

    active = service.store.get_active_interaction("p")
    assert active.interaction_id == "q1"
    assert active.status in {InteractionStatus.REGISTERED, InteractionStatus.AWAITING_INPUT}

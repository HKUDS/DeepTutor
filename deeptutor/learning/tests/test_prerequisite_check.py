"""Prerequisite advice and explicit, resumable study focus."""

import json
import time

import pytest

from deeptutor.capabilities.mastery import tools
from deeptutor.learning.models import (
    KnowledgePoint,
    LearningEvidence,
    LearningModule,
    LearningProgress,
    PendingQuestion,
    QuizAttempt,
)
from deeptutor.learning.policy import next_objective
from deeptutor.learning.prerequisite_check import (
    PrerequisiteCheckConflict,
    change_prerequisite_check,
    lesson_objective_id,
    prerequisite_candidates,
    prerequisite_check_view,
    study_focus_id,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore


@pytest.fixture
def store(tmp_path):
    result = LearningStore(tmp_path / "learning")
    points = [
        KnowledgePoint(
            id="origin",
            name="Apply a conditional route",
            type="memory",
            module_id="m",
            prerequisite_ids=["a", "b"],
        ),
        KnowledgePoint(id="a", name="Read a message field", type="memory", module_id="m"),
        KnowledgePoint(id="b", name="Match the tool call ID", type="memory", module_id="m"),
    ]
    result.save(
        LearningProgress(
            book_id="path",
            modules=[LearningModule(id="m", name="Routing", order=0, knowledge_points=points)],
        )
    )
    return result


def change(store, action, request, **kwargs):
    return change_prerequisite_check(
        store,
        "path",
        action=action,
        request_id=request,
        expected_revision=kwargs.pop("expected_revision", store.load("path").version),
        **kwargs,
    )


def start(store):
    return change(
        store, "start", "check1", origin_id="origin", prerequisite_id="b", session_id="study1"
    )


def test_candidates_distinguish_direct_failure_unknown_and_voided(store):
    progress = store.load("path")
    progress.quiz_attempts.extend(
        [
            QuizAttempt(question_id="origin-miss", knowledge_point_id="origin", is_correct=False),
            QuizAttempt(question_id="old-a", knowledge_point_id="a", is_correct=False, voided=True),
            QuizAttempt(
                question_id="assisted-a", knowledge_point_id="a", is_correct=True, independent=False
            ),
            QuizAttempt(question_id="real-b", knowledge_point_id="b", is_correct=False),
        ]
    )
    candidates = prerequisite_candidates(progress, "origin")
    assert [(row["knowledge_point_id"], row["reason"]) for row in candidates] == [
        ("b", "recent_failure"),
        ("a", "unassessed"),
    ]
    assert candidates[0]["latest_result"]["question_id"] == "real-b"
    assert candidates[1]["latest_result"] is None
    assert prerequisite_candidates(progress, "b") == []


def test_candidates_resolve_latest_question_record_before_filtering(store):
    progress = store.load("path")
    old_questions = ["voided", "assisted", "completion", "visual-hint", "evidence-hint"]
    progress.quiz_attempts.extend(
        QuizAttempt(
            question_id=question_id,
            knowledge_point_id="a",
            is_correct=False,
            timestamp=index + 1,
        )
        for index, question_id in enumerate(old_questions)
    )
    for timestamp, question_id, fields in [
        (6, "voided", {"voided": True}),
        (7, "assisted", {"assistance_used": True}),
        (8, "completion", {"completes_question_id": "original"}),
        (9, "visual-hint", {"visual_context": {"hints_used": 1}}),
    ]:
        progress.quiz_attempts.append(
            QuizAttempt(
                question_id=question_id,
                knowledge_point_id="a",
                is_correct=True,
                timestamp=timestamp,
                **fields,
            )
        )
    progress.learning_evidence.append(
        LearningEvidence(question_id="evidence-hint", knowledge_point_id="a", hints_used=1)
    )
    candidate = next(
        row
        for row in prerequisite_candidates(progress, "origin")
        if row["knowledge_point_id"] == "a"
    )
    assert candidate["reason"] == "unassessed"
    assert candidate["latest_result"] is None


def test_start_retry_return_and_cancel_preserve_native_state(store):
    original = store.load("path")
    revision = original.version
    started = start(store)
    assert lesson_objective_id(started, "study") == "b"
    assert lesson_objective_id(started, "study", "study1") == "b"
    assert lesson_objective_id(started, "study", "study2") == "origin"
    assert next_objective(started).knowledge_point_id == "origin"
    assert lesson_objective_id(started, "review") == "origin"
    assert started.learning_evidence == started.quiz_attempts == started.review_queue == []
    replay = change(
        store,
        "start",
        "check1",
        expected_revision=revision,
        origin_id="origin",
        prerequisite_id="b",
        session_id="study1",
    )
    assert replay.version == started.version
    with pytest.raises(PrerequisiteCheckConflict, match="current prerequisite check"):
        change(store, "start", "check2", origin_id="origin", prerequisite_id="a")
    returning = change(store, "return", "return1", check_id="check1", session_id="study2")
    assert returning.prerequisite_check.return_session_id == "study2"
    assert prerequisite_check_view(returning)["focus_id"] == "origin"
    replay = change(
        store,
        "return",
        "return1",
        check_id="check1",
        expected_revision=started.version,
        session_id="study2",
    )
    assert replay.version == returning.version
    cancelled = change(store, "cancel", "cancel1", check_id="check1")
    assert prerequisite_check_view(cancelled) is None
    assert cancelled.learning_evidence == cancelled.quiz_attempts == cancelled.review_queue == []


def test_unbound_legacy_check_needs_explicit_session_resume(store):
    with pytest.raises(PrerequisiteCheckConflict, match="Open a study session"):
        change(store, "start", "empty", origin_id="origin", prerequisite_id="b")
    progress = start(store)
    progress.prerequisite_check.origin_session_id = ""
    progress.prerequisite_check.check_session_id = ""
    progress.prerequisite_check.session_windows = []
    store.save(progress)
    assert study_focus_id(store.load("path"), "study1") == ""
    assert study_focus_id(store.load("path"), "study2") == ""
    resumed = change(store, "resume", "resume1", check_id="check1", session_id="study2")
    assert study_focus_id(resumed, "study2") == "b"
    assert study_focus_id(resumed, "study1") == ""
    assert resumed.prerequisite_check.session_windows[0].session_id == "study2"
    service = LearningService(store)
    service.register_question(
        "path",
        PendingQuestion(question_id="new-check", knowledge_point_id="b", expected_answer="yes"),
        session_id="study2",
    )
    graded, _, _ = service.grade_interaction(
        "path", question_id="new-check", answer="yes", session_id="study2"
    )
    assert prerequisite_check_view(graded)["latest_result"]["question_id"] == "new-check"


def test_pending_question_is_retained_and_grade_belongs_to_prerequisite(store):
    service = LearningService(store)
    pending = PendingQuestion(
        question_id="origin-q", knowledge_point_id="origin", expected_answer="yes"
    )
    service.register_question("path", pending, session_id="study1")
    with pytest.raises(PrerequisiteCheckConflict, match="pending question"):
        start(store)
    assert store.get_active_interaction("path").interaction_id == "origin-q"
    service.abandon_active_question("path")
    start(store)
    pending = PendingQuestion(question_id="prereq-q", knowledge_point_id="b", expected_answer="yes")
    service.register_question("path", pending, session_id="study1")
    with pytest.raises(PrerequisiteCheckConflict, match="pending question"):
        change(store, "return", "return1", check_id="check1", session_id="study2")
    resumed = change(store, "resume", "resume1", check_id="check1", session_id="study2")
    assert resumed.prerequisite_check.check_session_id == "study2"
    assert store.get_active_interaction("path").interaction_id == "prereq-q"
    grade, _, _ = service.grade_interaction(
        "path", question_id="prereq-q", answer="yes", session_id="study2"
    )
    assert grade.quiz_attempts[-1].knowledge_point_id == "b"
    assert grade.learning_evidence[-1].knowledge_point_id == "b"
    assert prerequisite_check_view(grade)["latest_result"]["result"] == "correct"
    assert prerequisite_check_view(store.load("path"))["focus_id"] == "b"
    assert lesson_objective_id(grade, "study") == "b"


def test_return_finishes_only_on_new_receipt_in_return_session(store):
    start(store)
    change(store, "return", "return1", check_id="check1", session_id="study2")
    service = LearningService(store)
    service.register_question(
        "path",
        PendingQuestion(question_id="other-q", knowledge_point_id="origin", expected_answer="yes"),
        session_id="other",
    )
    progress, _, _ = service.grade_interaction(
        "path", question_id="other-q", answer="yes", session_id="other"
    )
    assert prerequisite_check_view(progress)["status"] == "returning"
    service.register_question(
        "path",
        PendingQuestion(question_id="return-q", knowledge_point_id="origin", expected_answer="yes"),
        session_id="study2",
    )
    progress, _, _ = service.grade_interaction(
        "path", question_id="return-q", answer="yes", session_id="study2"
    )
    assert progress.prerequisite_check.status == "completed"
    assert prerequisite_check_view(progress) is None
    # A later removal of assessment evidence must not resurrect an already completed return.
    progress.learning_evidence.clear()
    assert prerequisite_check_view(progress) is None


def test_check_result_uses_only_accepted_session_windows_and_valid_attempts(store):
    start(store)
    service = LearningService(store)

    def grade(question_id, session_id, answer):
        service.register_question(
            "path",
            PendingQuestion(question_id=question_id, knowledge_point_id="b", expected_answer="yes"),
            session_id=session_id,
        )
        progress, _, _ = service.grade_interaction(
            "path", question_id=question_id, answer=answer, session_id=session_id
        )
        return progress

    progress = grade("check-answer", "study1", "yes")
    assert prerequisite_check_view(progress)["latest_result"]["question_id"] == "check-answer"
    progress = grade("unrelated-answer", "other", "no")
    assert prerequisite_check_view(progress)["latest_result"]["question_id"] == "check-answer"
    change(store, "resume", "resume1", check_id="check1", session_id="study2")
    progress = grade("after-resume-old-session", "study1", "no")
    assert prerequisite_check_view(progress)["latest_result"]["question_id"] == "check-answer"
    progress = grade("check-answer2", "study2", "yes")
    assert prerequisite_check_view(progress)["latest_result"]["question_id"] == "check-answer2"
    progress.quiz_attempts[-1].voided = True
    assert prerequisite_check_view(progress)["latest_result"]["question_id"] == "check-answer"
    progress.quiz_attempts.append(
        QuizAttempt(
            question_id="assisted", knowledge_point_id="b", is_correct=True, independent=False
        )
    )
    progress.learning_evidence.append(
        LearningEvidence(
            question_id="assisted", knowledge_point_id="b", result="correct", session_id="study2"
        )
    )
    assert prerequisite_check_view(progress)["latest_result"]["question_id"] == "check-answer"


def test_changed_relation_invalidates_focus_without_touching_progress(store):
    progress = start(store)
    progress.modules[0].knowledge_points[0].prerequisite_ids.remove("b")
    store.save(progress)
    assert prerequisite_check_view(store.load("path"))["status"] == "stale"
    assert lesson_objective_id(store.load("path"), "study") == "origin"
    with pytest.raises(PrerequisiteCheckConflict, match="relationship changed"):
        change(store, "return", "return1", check_id="check1")
    assert prerequisite_check_view(change(store, "cancel", "cancel1", check_id="check1")) is None


@pytest.mark.asyncio
async def test_status_and_quiz_follow_accepted_focus_and_preserve_pending_card(store, monkeypatch):
    service = LearningService(store)
    monkeypatch.setattr(tools, "_new_service", lambda: service)
    start(store)
    kwargs = {"_mastery_path_id": "path", "_mastery_session_mode": "study", "_session_id": "study1"}
    status = await tools.MasteryStatusTool().execute(**kwargs, _working_brief=True)
    payload = json.loads(status.content)
    assert payload["study_focus"]["knowledge_point_id"] == "b"
    assert payload["next"]["knowledge_point_id"] == "origin"
    other_status = await tools.MasteryStatusTool().execute(**{**kwargs, "_session_id": "study2"})
    assert "study_focus" not in json.loads(other_status.content)
    assert {
        point["id"] for module in payload["map"]["modules"] for point in module["knowledge_points"]
    } >= {"origin", "b"}
    refused = await tools.MasteryQuizTool().execute(
        **kwargs, knowledge_point_id="origin", question="Original?", expected_answer="yes"
    )
    assert not refused.success
    posed = await tools.MasteryQuizTool().execute(
        **kwargs, knowledge_point_id="b", question="Prerequisite?", expected_answer="yes"
    )
    assert posed.success, posed.content
    pending = store.get_active_interaction("path")
    assert pending.question.knowledge_point_id == "b"
    refused = await tools.MasteryQuizTool().execute(
        **{**kwargs, "_session_id": "study2"},
        knowledge_point_id="b",
        question="Another?",
        expected_answer="yes",
    )
    assert not refused.success
    assert store.get_active_interaction("path").interaction_id == pending.interaction_id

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
    prerequisite_binding,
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


def test_reused_request_id_cannot_revive_previous_acceptance(store):
    started = start(store)
    check_id = started.prerequisite_check.check_id
    first = change(store, "resume", "resume-a", check_id=check_id, session_id="study1")
    first_binding = prerequisite_binding(first, "b", "study1", "study")
    assert first_binding is not None
    replay = change(store, "resume", "resume-a", check_id=check_id, session_id="study1")
    assert prerequisite_binding(replay, "b", "study1", "study") == first_binding

    change(store, "resume", "resume-b", check_id=check_id, session_id="study2")
    returned = change(store, "resume", "resume-a", check_id=check_id, session_id="study1")
    current_binding = prerequisite_binding(returned, "b", "study1", "study")
    assert current_binding is not None
    assert current_binding[:2] == first_binding[:2]
    assert current_binding != first_binding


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
    assert lesson_objective_id(started, "study") == "origin"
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
    returning = change(
        store,
        "return",
        "return1",
        check_id=store.load("path").prerequisite_check.check_id,
        session_id="study2",
    )
    assert returning.prerequisite_check.return_session_id == "study2"
    assert prerequisite_check_view(returning)["focus_id"] == "origin"
    replay = change(
        store,
        "return",
        "return1",
        check_id=store.load("path").prerequisite_check.check_id,
        expected_revision=started.version,
        session_id="study2",
    )
    assert replay.version == returning.version
    cancelled = change(
        store, "cancel", "cancel1", check_id=store.load("path").prerequisite_check.check_id
    )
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
    resumed = change(
        store,
        "resume",
        "resume1",
        check_id=store.load("path").prerequisite_check.check_id,
        session_id="study2",
    )
    assert study_focus_id(resumed, "study2") == "b"
    assert study_focus_id(resumed, "study1") == ""
    assert resumed.prerequisite_check.session_windows[0].session_id == "study2"
    service = LearningService(store)
    service.register_question(
        "path",
        PendingQuestion(question_id="new-check", knowledge_point_id="b", expected_answer="yes"),
        session_id="study2",
        mastery_mode="study",
    )
    graded, _, _ = service.grade_interaction(
        "path", question_id="new-check", answer="yes", session_id="study2", mastery_mode="study"
    )
    assert prerequisite_check_view(graded)["latest_result"]["question_id"] == "new-check"


def test_pending_question_is_retained_and_grade_belongs_to_prerequisite(store):
    service = LearningService(store)
    pending = PendingQuestion(
        question_id="origin-q", knowledge_point_id="origin", expected_answer="yes"
    )
    service.register_question("path", pending, session_id="study1", mastery_mode="study")
    with pytest.raises(PrerequisiteCheckConflict, match="pending question"):
        start(store)
    assert store.get_active_interaction("path").interaction_id == "origin-q"
    service.abandon_active_question("path")
    start(store)
    pending = PendingQuestion(question_id="prereq-q", knowledge_point_id="b", expected_answer="yes")
    service.register_question("path", pending, session_id="study1", mastery_mode="study")
    with pytest.raises(PrerequisiteCheckConflict, match="pending question"):
        change(
            store,
            "return",
            "return1",
            check_id=store.load("path").prerequisite_check.check_id,
            session_id="study2",
        )
    resumed = change(
        store,
        "resume",
        "resume1",
        check_id=store.load("path").prerequisite_check.check_id,
        session_id="study2",
    )
    assert resumed.prerequisite_check.check_session_id == "study2"
    assert store.get_active_interaction("path").interaction_id == "prereq-q"
    grade, _, _ = service.grade_interaction(
        "path", question_id="prereq-q", answer="yes", session_id="study2", mastery_mode="study"
    )
    assert grade.quiz_attempts[-1].knowledge_point_id == "b"
    assert grade.learning_evidence[-1].knowledge_point_id == "b"
    assert prerequisite_check_view(grade)["latest_result"]["result"] == "correct"
    assert prerequisite_check_view(store.load("path"))["focus_id"] == "b"
    assert lesson_objective_id(grade, "study", "study2") == "b"


def test_return_finishes_only_on_new_receipt_in_return_session(store):
    start(store)
    change(
        store,
        "return",
        "return1",
        check_id=store.load("path").prerequisite_check.check_id,
        session_id="study2",
    )
    service = LearningService(store)
    service.register_question(
        "path",
        PendingQuestion(question_id="other-q", knowledge_point_id="origin", expected_answer="yes"),
        session_id="other",
        mastery_mode="study",
    )
    progress, _, _ = service.grade_interaction(
        "path", question_id="other-q", answer="yes", session_id="other", mastery_mode="study"
    )
    assert prerequisite_check_view(progress)["status"] == "returning"
    service.register_question(
        "path",
        PendingQuestion(question_id="return-q", knowledge_point_id="origin", expected_answer="yes"),
        session_id="study2",
        mastery_mode="study",
    )
    progress, _, _ = service.grade_interaction(
        "path", question_id="return-q", answer="yes", session_id="study2", mastery_mode="study"
    )
    assert progress.prerequisite_check.status == "completed"
    assert prerequisite_check_view(progress) is None
    # A later removal of assessment evidence must not resurrect an already completed return.
    progress.learning_evidence.clear()
    assert prerequisite_check_view(progress) is None


def test_check_result_uses_only_accepted_receipts_and_valid_attempts(store):
    start(store)
    service = LearningService(store)

    def grade(question_id, session_id, answer):
        service.register_question(
            "path",
            PendingQuestion(question_id=question_id, knowledge_point_id="b", expected_answer="yes"),
            session_id=session_id,
            mastery_mode="study",
        )
        progress, _, _ = service.grade_interaction(
            "path",
            question_id=question_id,
            answer=answer,
            session_id=session_id,
            mastery_mode="study",
        )
        return progress

    progress = grade("check-answer", "study1", "yes")
    assert prerequisite_check_view(progress)["latest_result"]["question_id"] == "check-answer"
    progress = grade("unrelated-answer", "other", "no")
    assert prerequisite_check_view(progress)["latest_result"]["question_id"] == "check-answer"
    change(
        store,
        "resume",
        "resume1",
        check_id=store.load("path").prerequisite_check.check_id,
        session_id="study2",
    )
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
        change(store, "return", "return1", check_id=store.load("path").prerequisite_check.check_id)
    assert (
        prerequisite_check_view(
            change(
                store, "cancel", "cancel1", check_id=store.load("path").prerequisite_check.check_id
            )
        )
        is None
    )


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


def test_review_card_cannot_be_claimed_by_study_and_reused_request_does_not_reuse_check(store):
    started = start(store)
    check_id = started.prerequisite_check.check_id
    service = LearningService(store)
    # Server registration must replace client/model-supplied ownership.
    ordinary = PendingQuestion(
        question_id="review",
        knowledge_point_id="b",
        expected_answer="yes",
        prerequisite_check_id=check_id,
        prerequisite_check_phase="checking",
    )
    service.register_question("path", ordinary, session_id="study1", mastery_mode="review")
    assert store.get_active_interaction("path").question.prerequisite_check_id == ""
    graded, _, _ = service.grade_interaction(
        "path", question_id="review", answer="yes", session_id="study1", mastery_mode="study"
    )
    assert graded.quiz_attempts[-1].is_correct
    assert prerequisite_check_view(graded)["latest_result"] is None

    service.register_question(
        "path",
        PendingQuestion(question_id="check-q", knowledge_point_id="b", expected_answer="yes"),
        session_id="study1",
        mastery_mode="study",
    )
    graded, _, _ = service.grade_interaction(
        "path", question_id="check-q", answer="yes", session_id="study1", mastery_mode="study"
    )
    assert prerequisite_check_view(graded)["latest_result"]["question_id"] == "check-q"
    assert graded.learning_evidence[-1].prerequisite_check_id == check_id
    change(store, "cancel", "cancel", check_id=check_id, session_id="study1")

    restarted = start(store)  # same client request_id, different actual check
    assert restarted.prerequisite_check.check_id != check_id
    assert prerequisite_check_view(restarted)["latest_result"] is None
    replayed, _, replay = service.grade_interaction(
        "path", question_id="check-q", answer="yes", session_id="study1", mastery_mode="study"
    )
    assert replay and len(replayed.quiz_attempts) == 2
    assert prerequisite_check_view(replayed)["latest_result"] is None


def test_group_leaves_transfer_and_void_recompute_check_receipts(store):
    check_id = start(store).prerequisite_check.check_id
    service = LearningService(store)
    question = PendingQuestion(
        question_id="group",
        knowledge_point_id="b",
        question_type="group",
        questions=[
            PendingQuestion(
                question_id=q,
                knowledge_point_id="b",
                prompt=f"Question {q}?",
                expected_answer="yes",
            )
            for q in ("q1", "q2")
        ],
    )
    service.register_question("path", question, session_id="study1", mastery_mode="study")
    row = store.get_active_interaction("path")
    assert all(leaf.prerequisite_check_id == check_id for leaf in row.question.questions)
    partial, _, _ = service.grade_interaction(
        "path",
        question_id="group",
        answer="",
        answers={"q1": "yes"},
        session_id="study1",
        mastery_mode="study",
    )
    assert prerequisite_check_view(partial)["latest_result"]["question_id"] == "q1"
    change(store, "resume", "transfer", check_id=check_id, session_id="study2")
    finished, _, _ = service.grade_interaction(
        "path",
        question_id="group",
        answer="",
        answers={"q2": "yes"},
        session_id="study2",
        mastery_mode="study",
    )
    assert len(finished.quiz_attempts) == 2
    assert prerequisite_check_view(finished)["latest_result"]["question_id"] == "q2"
    repaired, _ = service.repair_question("path", "q2", action="void", reason="Invalid question")
    assert prerequisite_check_view(repaired)["latest_result"]["question_id"] == "q1"


def test_legacy_pending_adoption_requires_explicit_resume(store):
    check_id = start(store).prerequisite_check.check_id
    service = LearningService(store)
    service.register_question(
        "path",
        PendingQuestion(question_id="legacy", knowledge_point_id="b", expected_answer="yes"),
        session_id="study1",
        mastery_mode="review",
    )

    def legacy(tx):
        active = tx.active_interaction()
        active.question.prerequisite_check_id = None
        tx.put_interaction(active)
        tx.progress.pending_question = active.question
        tx.touch()

    store.mutate("path", legacy)
    service.register_question(
        "path",
        None,
        pending_action="resume",
        resume_question_id="legacy",
        session_id="study1",
        mastery_mode="study",
    )
    assert store.get_active_interaction("path").question.prerequisite_check_id is None
    change(store, "resume", "explicit", check_id=check_id, session_id="study2")
    assert store.get_active_interaction("path").question.prerequisite_check_id == check_id
    graded, _, _ = service.grade_interaction(
        "path", question_id="legacy", answer="yes", session_id="study2", mastery_mode="study"
    )
    assert prerequisite_check_view(graded)["latest_result"]["question_id"] == "legacy"


def test_late_quiz_binding_cannot_claim_new_check_and_mode_epoch_is_fenced(store):
    from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
    from deeptutor.core.context import UnifiedContext

    started = start(store)
    capability = MasteryLoopCapability()
    context = UnifiedContext(
        session_id="study1",
        metadata={
            "mastery_mode": True,
            "mastery_path_id": "path",
            "mastery_session_mode": "study",
            "turn_id": "turn",
        },
    )
    old = capability.augment_kwargs("mastery_quiz", {}, context)["_prerequisite_mode"]
    assert old() == "study"
    binder = capability.augment_kwargs("mastery_mode", {}, context)["_bind_active_mode"]
    binder("review")
    binder("study")
    assert old() == ""
    note = capability.augment_kwargs("mastery_note_explained", {}, context)["_prerequisite_mode"]
    assert note() == ""
    fresh = capability.augment_kwargs("mastery_quiz", {}, context)["_prerequisite_mode"]
    stale_binding = prerequisite_binding(started, "b", "study1", fresh)
    change(
        store, "cancel", "cancel", check_id=started.prerequisite_check.check_id, session_id="study1"
    )
    new = start(store)
    assert new.prerequisite_check.check_id != started.prerequisite_check.check_id
    service = LearningService(store)
    service.register_question(
        "path",
        PendingQuestion(question_id="stale", knowledge_point_id="b", expected_answer="yes"),
        session_id="study1",
        mastery_mode=fresh,
        prerequisite_bindings={"b": stale_binding},
    )
    assert store.get_active_interaction("path").question.prerequisite_check_id == ""


@pytest.mark.asyncio
async def test_delivered_study_teaching_completes_return_but_review_does_not(store, monkeypatch):
    check_id = start(store).prerequisite_check.check_id
    change(store, "return", "return", check_id=check_id, session_id="study1")
    service = LearningService(store)
    monkeypatch.setattr(tools, "_new_service", lambda: service)
    explanation = "The original route selects its branch by checking the message field."

    async def delivered(mode, turn):
        return await tools.MasteryNoteExplainedTool().execute(
            _mastery_path_id="path",
            _session_id="study1",
            _turn_id=turn,
            _mastery_session_mode=mode,
            knowledge_point_id="origin",
            summary="Branch selection",
            explanation_quote=explanation,
            _teaching_delivery=lambda: {
                "path_id": "path",
                "session_id": "study1",
                "turn_id": turn,
                "segments": ((1, time.time(), explanation),),
            },
        )

    result = await delivered("review", "review-turn")
    assert result.success, result.content
    reviewed = store.load("path")
    assert reviewed.explained_objectives["origin"]["turn_id"] == "review-turn"
    assert reviewed.prerequisite_check.status == "returning"
    assert reviewed.learning_evidence == []
    result = await delivered("study", "study-turn")
    assert result.success, result.content
    returned = store.load("path")
    assert returned.explained_objectives["origin"]["turn_id"] == "study-turn"
    assert returned.prerequisite_check.status == "completed"
    assert returned.learning_evidence == []


@pytest.mark.asyncio
async def test_module_check_and_prerequisite_check_keep_separate_cards_and_results(
    store, monkeypatch
):
    from deeptutor.learning.module_checks import project_check, start_check

    service = LearningService(store)
    monkeypatch.setattr(tools, "_new_service", lambda: service)

    def add_module(tx):
        tx.progress.modules.append(
            LearningModule(
                id="done",
                name="Finished module",
                order=1,
                knowledge_points=[
                    KnowledgePoint(id="known", name="Known", type="memory", module_id="done")
                ],
            )
        )
        tx.touch()

    store.mutate("path", add_module)
    service.set_learner_mastery_override("path", "known", mastered=True)
    check_id = start(store).prerequisite_check.check_id
    _, run = start_check(store, "path", "done", "module", [])

    def card(question_id, point_id, module_id):
        return PendingQuestion(
            question_id=question_id,
            knowledge_point_id=point_id,
            module_id=module_id,
            question_type="short",
            prompt=f"Question {question_id}",
            expected_answer="42",
        )

    async def instruction(session_id, mode):
        status = await tools.MasteryStatusTool().execute(
            _mastery_path_id="path", _session_id=session_id, _mastery_session_mode=mode
        )
        return json.loads(status.content)["pending_interaction"]["instruction"]

    service.register_question(
        "path",
        card("module-card", "known", "done"),
        session_id=run.session_id,
        mastery_mode="review",
    )
    assert "original module check" in await instruction("study1", "study")
    with pytest.raises(PrerequisiteCheckConflict, match="pending question"):
        change(store, "return", "early", check_id=check_id, session_id="study1")
    progress, _, _ = service.grade_interaction(
        "path",
        answer="42",
        question_id="module-card",
        session_id=run.session_id,
        mastery_mode="review",
    )
    assert progress.learning_evidence[-1].prerequisite_check_id == ""
    assert progress.prerequisite_check.status == "checking"
    assert project_check(progress, progress.module_checks[0])["independent_correct"] == 1

    service.register_question(
        "path", card("prerequisite-card", "b", "m"), session_id="study1", mastery_mode="study"
    )
    assert "prerequisite check has a pending card" in await instruction("study2", "study")
    assert "original learning conversation" in await instruction(run.session_id, "review")
    progress, _, _ = service.grade_interaction(
        "path",
        answer="42",
        question_id="prerequisite-card",
        session_id="study1",
        mastery_mode="study",
    )
    assert progress.learning_evidence[-1].prerequisite_check_id == check_id
    assert project_check(progress, progress.module_checks[0])["checked"] == 1


@pytest.mark.asyncio
async def test_selected_waypoint_drives_tutor_and_cannot_discard_card(store, monkeypatch):
    from deeptutor.learning.prerequisite_check import select_study_point

    monkeypatch.setattr(tools, "_new_service", lambda: LearningService(store))

    def choose(point):
        select_study_point(
            store,
            "path",
            session_id="study1",
            knowledge_point_id=point,
            expected_revision=store.load("path").version,
        )

    choose("b")
    kwargs = {"_mastery_path_id": "path", "_mastery_session_mode": "study", "_session_id": "study1"}
    result = await tools.MasteryStatusTool().execute(**kwargs, _working_brief=True)
    payload = json.loads(result.content)
    assert payload["study_focus"]["knowledge_point_id"] == "b"
    assert payload["next"]["knowledge_point_id"] == "origin"
    quiz = await tools.MasteryQuizTool().execute(
        **kwargs, knowledge_point_id="b", question="Study B?", expected_answer="yes"
    )
    assert quiz.success, quiz.content
    with pytest.raises(ValueError, match="pending question"):
        choose("origin")
    assert store.get_active_interaction("path").question.knowledge_point_id == "b"


def test_study_selection_cannot_replace_prerequisite_check(store):
    from deeptutor.learning.prerequisite_check import select_study_point

    progress = start(store)
    with pytest.raises(ValueError, match="prerequisite check"):
        select_study_point(
            store,
            "path",
            session_id="study1",
            knowledge_point_id="a",
            expected_revision=progress.version,
        )
    assert study_focus_id(store.load("path"), "study1") == "b"

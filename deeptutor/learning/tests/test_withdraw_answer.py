import time

import pytest

from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    PendingOption,
    PendingQuestion,
)
from deeptutor.learning.policy import is_mastered
from deeptutor.learning.question_card import attempt_number
from deeptutor.learning.scheduler import SpacedRepetitionScheduler
from deeptutor.learning.service import LearningService, MasteryInteractionError
from deeptutor.learning.storage import LearningStore


@pytest.fixture
def service(tmp_path):
    service = LearningService(LearningStore(root=tmp_path))
    points = [
        KnowledgePoint(id=key, name=key, type=KnowledgeType.MEMORY, module_id="m")
        for key in ("kp", "other")
    ]
    service.replace_modules_for_path(
        "path", [LearningModule(id="m", name="Python", order=0, knowledge_points=points)]
    )
    return service


def question(key, objective="kp"):
    return PendingQuestion(
        question_id=key,
        knowledge_point_id=objective,
        module_id="m",
        prompt=f"Question {key}",
        expected_answer="B",
        question_type="choice",
    )


def submit(service, key, answer="B", **kwargs):
    service.register_question("path", question(key))
    return service.grade_interaction(
        "path", answer=answer, question_id=key, scheduler=SpacedRepetitionScheduler(), **kwargs
    )[0]


def candidate(service):
    return service.withdrawal_status("path")["candidate"]


def test_wrong_withdrawal_survives_reopen_and_does_not_touch_pending(service):
    submit(service, "one")
    before = submit(service, "two")
    wrong = submit(service, "bad", "C")
    assert before.mastery_levels["kp"] == 0.8
    assert wrong.mastery_levels["kp"] == pytest.approx(0.6429, abs=0.0001)
    assert len(wrong.error_records) == 1
    service.register_question("path", question("next", "other"))
    token = candidate(service)["attempt_id"]
    after = service.withdraw_answer("path", "bad", token)
    assert after.mastery_levels == before.mastery_levels
    assert after.pending_question.question_id == "next"
    assert after.learning_evidence == before.learning_evidence
    assert (
        after.repetition_states["kp"].interval_index
        == before.repetition_states["kp"].interval_index
    )
    assert after.repetition_states["kp"].next_review_at == pytest.approx(
        before.repetition_states["kp"].next_review_at, abs=0.1, rel=0
    )
    assert not after.error_records
    assert attempt_number(after, "kp") == 3
    reopened = LearningService(LearningStore(root=service.store.db_path.parent))
    assert reopened.withdrawal_status("path")["withdrawn"] == ["bad"]
    assert candidate(reopened) is None
    assert not reopened.store.list_assessment_records("path", record_id="interaction:bad")
    assert reopened.withdraw_answer("path", "bad", token).version == after.version
    receipt = service.store.get_interaction("path", "bad")
    assert receipt.user_answer == "C" and receipt.result["is_correct"] is False
    with pytest.raises(MasteryInteractionError):
        service.grade_interaction("path", question_id="bad", answer="B")
    with pytest.raises(MasteryInteractionError):
        service.repair_question("path", "bad", action="correct", reason="test", expected_answer="C")
    service.abandon_active_question("path")
    with pytest.raises(MasteryInteractionError, match="fresh"):
        service.register_question(
            "path", question("bad").model_copy(update={"question_id": "copy"})
        )
    final = submit(service, "fresh")
    assert final.mastery_levels["kp"] == 1
    assert is_mastered(final, final.modules[0].knowledge_points[0])
    assert service.withdraw_answer("path", "bad", token).version == final.version


def test_withdrawing_passing_grade_requires_warning(service):
    for key in ("one", "two", "three"):
        submit(service, key)
    info = candidate(service)
    assert info["loses_pass"]
    with pytest.raises(MasteryInteractionError):
        service.withdraw_answer("path", "three", info["attempt_id"])
    after = service.withdraw_answer("path", "three", info["attempt_id"], acknowledge_loss=True)
    assert not is_mastered(after, after.modules[0].knowledge_points[0])


@pytest.mark.parametrize("answer", ["C", "B"])
def test_same_question_keeps_earlier_mistake(service, answer):
    service.grade_and_record(
        service.store.load("path"),
        question_id="same",
        knowledge_point_id="kp",
        module_id="m",
        user_answer="C",
        expected_answer="B",
        question_type="choice",
        scheduler=SpacedRepetitionScheduler(),
    )
    before = service.store.load("path")
    submit(service, "same", answer)
    after = service.withdraw_answer("path", "same", candidate(service)["attempt_id"])
    assert after.error_records == before.error_records
    assert after.learning_evidence == before.learning_evidence
    assert not after.quiz_attempts[0].voided and after.quiz_attempts[1].withdrawn


def test_later_submission_closes_even_if_abandoned(service):
    submit(service, "one")
    token = candidate(service)["attempt_id"]
    service.register_question("path", question("two", "other"))
    service.record_question_answer("path", "B", interaction_id="two")
    service.abandon_active_question("path")
    assert candidate(service) is None
    with pytest.raises(MasteryInteractionError):
        service.withdraw_answer("path", "one", token)


def test_group_cannot_be_withdrawn(service):
    group = question("group").model_copy(
        update={
            "questions": [
                q.model_copy(update={"question_type": "short"})
                for q in [question("one"), question("two", "other")]
            ],
            "question_type": "group",
            "expected_answer": "",
        }
    )
    service.register_question("path", group)
    service.grade_interaction("path", answer="", answers={"one": "B", "two": "C"})
    assert candidate(service) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["B", "C"])
@pytest.mark.parametrize("interrupted", [True, False])
async def test_withdrawal_route_syncs_only_original_turn(
    service, tmp_path, monkeypatch, answer, interrupted
):
    from unittest.mock import AsyncMock

    from deeptutor.api.routers import mastery_path as api
    from deeptutor.learning.assessment import AssessmentRecord, record_assessment
    from deeptutor.services.practice.storage import PracticeStore, ReviewConflict
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    bank = SQLiteSessionStore(db_path=tmp_path / "chat.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: bank)
    monkeypatch.setattr(api, "LearningStore", lambda: service.store)
    session = (await bank.create_session(title="Python"))["id"]
    service.store.bind_session("path", session)
    submit(service, "one", answer, session_id=session, turn_id="current")
    for turn in ["earlier", "current"]:
        await record_assessment(
            AssessmentRecord(
                session_id=session,
                turn_id=turn,
                question_id="one",
                source="mastery_path",
                question="Question one",
                user_answer=answer if turn == "current" else "C",
                result="correct" if turn == "current" and answer == "B" else "incorrect",
                mastery_path_id="path",
                knowledge_point_id="kp",
            )
        )
    entry = await bank.find_notebook_entry(session, "one", "current")
    await bank.update_notebook_entry(
        entry["id"], {"ai_verdict": {"result": entry["result"], "final": True}}
    )
    practice = PracticeStore(tmp_path / "chat.db")
    version = practice.state(entry["id"])["version"]
    state = await api.withdrawal_status(session_id=session)
    body = api.WithdrawAnswerRequest(question_id="one", attempt_id=state["candidate"]["attempt_id"])
    if interrupted:
        with monkeypatch.context() as fault:
            fault.setattr(bank, "record_assessment", AsyncMock(side_effect=OSError("offline")))
            pending = await api.withdraw_answer("path", body)
        assert pending["pending_sync"] == {"one": body.attempt_id}
        assert pending["withdrawn"] == ["one"]
        assert (await api.withdrawal_status(session_id=session)) == pending
        assert service.store.load("path").mastery_levels["kp"] == 0
    result = await api.withdraw_answer("path", body)
    assert sum(e.event_type == "attempt.withdrawn" for e in service.store.list_events("path")) == 1
    assert result["withdrawn"] == ["one"]
    assert not result["pending_sync"]
    assert await api.withdraw_answer("path", body) == result
    assert (await bank.list_notebook_entries(is_correct=False))["total"] == 1
    assert (await bank.find_notebook_entry(session, "one", "earlier"))["result"] == "incorrect"
    assert (await bank.find_notebook_entry(session, "one", "current"))["result"] == "voided"
    assert len(await bank.list_assessment_attempts(session, question_id="one")) == 3
    assert (await bank.list_notebook_entries(mistakes_only=True))["total"] == 1
    assert (await bank.question_bank_stats())["wrong"] == 1
    with pytest.raises(ReviewConflict):
        practice.review(entry["id"], "stale", version, "again", "C")
    assert practice.overview("UTC")["mistakes"] == 1
    assert practice.analytics("UTC")["totals"]["mistakes"] == 1
    assert entry["id"] not in practice.queue("UTC", now=time.time() + 4 * 86400)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("original_answer", "rating", "manually_resolved"),
    [
        ("B", "again", False),
        ("B", "again", True),
        ("C", "again", False),
        ("C", "good", False),
        ("B", "good", False),
        ("C", None, False),
    ],
)
async def test_withdrawal_preserves_independent_practice(
    service, tmp_path, monkeypatch, original_answer, rating, manually_resolved
):
    from deeptutor.api.routers import mastery_path as api
    from deeptutor.learning.assessment import AssessmentRecord, record_assessment
    from deeptutor.services.practice.storage import PracticeStore, ReviewConflict
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore
    from deeptutor.services.settings import interface_settings

    bank = SQLiteSessionStore(db_path=tmp_path / "chat.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: bank)
    monkeypatch.setattr(api, "LearningStore", lambda: service.store)
    session = (await bank.create_session(title="Python"))["id"]
    service.store.bind_session("path", session)
    submit(service, "one", original_answer, session_id=session, turn_id="current")
    await record_assessment(
        AssessmentRecord(
            session_id=session,
            turn_id="current",
            question_id="one",
            source="mastery_path",
            question="Question one",
            question_type="choice",
            options={"B": "Right", "C": "Wrong"},
            correct_answer="B",
            user_answer=original_answer,
            result="correct" if original_answer == "B" else "incorrect",
            mastery_path_id="path",
            knowledge_point_id="kp",
        )
    )
    entry = await bank.find_notebook_entry(session, "one", "current")
    entry_id = entry["id"]
    practice = PracticeStore(tmp_path / "chat.db")
    if rating is not None:
        practice.review(
            entry_id,
            "independent-review",
            practice.state(entry_id)["version"],
            rating,
            "C" if rating == "again" else "B",
        )
    if manually_resolved:
        await bank.update_notebook_entry(entry_id, {"resolved": True})
    before = practice.state(entry_id)
    previous = await bank.get_notebook_entry(entry_id)
    if rating == "again":
        assert previous["resolved"] is manually_resolved
    body = api.WithdrawAnswerRequest(question_id="one", attempt_id=candidate(service)["attempt_id"])

    monkeypatch.setattr(interface_settings, "get_mastery_question_bank_sync", lambda: False)
    result = await api.withdraw_answer("path", body)
    assert result["withdrawn"] == ["one"]
    assert not result["pending_sync"]
    after = practice.state(entry_id)
    stored = await bank.get_notebook_entry(entry_id)
    assert stored["result"] == "voided"
    assert stored["resolved"] is (manually_resolved or rating != "again")
    assert after["is_mistake"] == (rating == "again")
    for key in ("review_count", "due_at", "interval_days", "streak", "lapses", "last_review_at"):
        assert after[key] == before[key]
    assert after["version"] == before["version"] + 1
    if rating == "again":
        assert after["first_wrong_at"] == before["last_review_at"]
    assert (await bank.list_notebook_entries(mistakes_only=True, resolved=False))["total"] == (
        rating == "again" and not manually_resolved
    )
    assert (entry_id in practice.queue("UTC", now=time.time() + 4 * 86400)) == (rating is not None)
    with pytest.raises(ReviewConflict):
        practice.review(entry_id, "stale-review", before["version"], "again", "C")

    assert await api.withdraw_answer("path", body) == result
    assert practice.state(entry_id) == after
    assert (await bank.get_notebook_entry(entry_id))["resolved"] is stored["resolved"]


@pytest.mark.asyncio
@pytest.mark.parametrize("late_after_grade", [False, True])
@pytest.mark.parametrize("settings", [None, "retention", "strategy"])
async def test_withdrawal_preserves_late_linked_retention(
    service, tmp_path, monkeypatch, late_after_grade, settings
):
    from deeptutor.api.routers import mastery_path as api
    from deeptutor.learning import assessment
    from deeptutor.learning.review_strategy import scheduler_for_progress
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    bank = SQLiteSessionStore(db_path=tmp_path / "chat.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: bank)
    monkeypatch.setattr(assessment, "_get_learning_store", lambda: service.store)
    monkeypatch.setattr(api, "LearningStore", lambda: service.store)
    session = (await bank.create_session(title="Python"))["id"]
    service.store.bind_session("path", session)
    start = time.time() - 4 * 86400
    old = assessment.AssessmentRecord(
        session_id=session,
        turn_id="book",
        question_id="book-question",
        question="Explain the concept",
        source="book",
        assessment_type="focus_check",
        result="incorrect",
        user_answer="wrong",
        mastery_path_id="path",
        knowledge_point_id="kp",
        attempt_id="book-old",
        created_at=start,
    )

    # The notebook write succeeds, but the linked retention write is retried
    # after a later assessment. This is the real reconciliation path.
    def interrupted(*args, **kwargs):
        raise OSError("interrupted")

    with monkeypatch.context() as fault:
        fault.setattr(assessment, "_apply_linked_retention", interrupted)
        with pytest.raises(assessment.RecordAssessmentError):
            await assessment.record_assessment(old)
    await assessment.record_assessment(
        old.model_copy(
            update={
                "attempt_id": "book-new",
                "user_answer": "right",
                "result": "correct",
                "created_at": start + 3 * 86400,
            }
        )
    )
    if late_after_grade:
        submit(service, "one", session_id=session, turn_id="current")
    assert await assessment.reconcile_linked_assessments() == (1, 0)
    if not late_after_grade:
        submit(service, "one", session_id=session, turn_id="current")
    if settings == "retention":
        await api.update_review_settings("path", api.ReviewSettingsRequest(desired_retention=0.97))
    elif settings == "strategy":
        await api.update_path_review_strategy(
            "path", api.PathReviewStrategyRequest(template_id="preset-exam-cramming")
        )
    before = service.store.load("path")
    remaining = [event for event in before.learning_evidence if event.source == "book"]
    assert [event.evidence_id for event in remaining] == ["book-new", "book-old"]
    # A strategy switch explicitly rebuilds in append order; otherwise the
    # late linked assessment has rebuilt its history in timestamp order.
    ordered = remaining if settings == "strategy" else list(reversed(remaining))
    expected = scheduler_for_progress(before).replay(
        KnowledgeType.MEMORY, ordered, desired_retention=before.desired_retention
    )
    after = service.withdraw_answer("path", "one", candidate(service)["attempt_id"])
    assert after.learning_evidence == remaining
    assert after.repetition_states["kp"] == expected


@pytest.mark.asyncio
async def test_new_explanation_closes_withdrawal_even_if_clarification_needed(service, monkeypatch):
    from deeptutor.learning import semantic_assessment as semantic

    progress = service.store.load("path")
    progress.modules[0].knowledge_points[1].type = KnowledgeType.CONCEPT
    progress.knowledge_types["other"] = KnowledgeType.CONCEPT
    service.store.save(progress)
    submit(service, "one", "C", session_id="s1", turn_id="t1")
    token = candidate(service)["attempt_id"]

    async def judge(_config, items):
        return {
            item["question_id"]: semantic.Verdict(
                result="ungraded", confidence=0.4, feedback="Explain"
            )
            for item in items
        }

    monkeypatch.setattr(semantic, "judge_answers", judge)
    await service.assess_qualitative_semantic(
        "path", "other", learner_answer="An algorithm is a function", session_id="s2", turn_id="t2"
    )
    assert service.store.list_events("path")[-1].event_type == "qualitative.clarification_requested"
    assert candidate(service) is None
    with pytest.raises(MasteryInteractionError):
        service.withdraw_answer("path", "one", token)


def test_racing_retries_commit_only_once(service):
    from concurrent.futures import ThreadPoolExecutor

    prior = submit(service, "race", "C")
    token = candidate(service)["attempt_id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        attempts = list(
            pool.map(lambda _: service.withdraw_answer("path", "race", token), range(4))
        )
    assert {result.version for result in attempts} == {prior.version + 1}
    assert not service.store.load("path").repetition_states
    assert not service.store.count_learning_evidence("path")


def test_ambiguous_legacy_evidence_is_never_guessed(service):
    progress = submit(service, "old", "C")
    progress.quiz_attempts[-1].attempt_id = ""
    progress.learning_evidence[0].evidence_id = ""
    progress.learning_evidence.append(progress.learning_evidence[0].model_copy())
    service.store.save(progress)
    assert candidate(service) is None


@pytest.mark.parametrize("prior_grade", [False, True])
def test_unreplayable_legacy_schedule_is_not_withdrawn(service, tmp_path, prior_grade):
    from deeptutor.learning.models import RepetitionState

    root = tmp_path / "legacy"
    root.mkdir()
    legacy = service.store.load("path")
    legacy.repetition_states["kp"] = RepetitionState(
        interval_index=2, consecutive_correct=1, next_review_at=time.time() + 86400
    )
    (root / "path.json").write_text(legacy.model_dump_json(), encoding="utf-8")
    imported = LearningService(LearningStore(root=root))
    if prior_grade:
        submit(imported, "earlier")
    before = submit(imported, "latest")
    token = before.quiz_attempts[-1].attempt_id
    assert candidate(imported) is None
    with pytest.raises(MasteryInteractionError, match="no longer eligible"):
        imported.withdraw_answer("path", "latest", token)
    assert imported.store.load("path") == before


def test_wrong_token_and_newer_grade_do_not_change_evidence(service):
    submit(service, "first")
    token = candidate(service)["attempt_id"]
    before = submit(service, "second", "C")
    for question_id in ("first", "second"):
        with pytest.raises(MasteryInteractionError):
            service.withdraw_answer("path", question_id, token)
    assert service.store.load("path") == before


def test_repeated_pending_card_retires_and_history_survives_reset(service):
    submit(service, "one", "C")
    duplicate = question("one").model_copy(update={"question_id": "copy"})
    service.register_question("path", duplicate)
    service.withdraw_answer("path", "one", candidate(service)["attempt_id"])
    assert service.store.get_active_interaction("path") is None
    assert service.withdrawal_status("path")["retired"] == ["copy"]
    submit(service, "two")
    service.withdraw_answer("path", "two", candidate(service)["attempt_id"])
    with pytest.raises(MasteryInteractionError, match="fresh"):
        service.register_question("path", duplicate.model_copy(update={"question_id": "third"}))
    service.reset_path("path")
    history = service.withdrawal_status("path")
    assert history["withdrawn"] == ["one", "two"]
    assert history["receipts"]["one"]["learner_answer"] == "C"
    assert history["receipts"]["one"]["correct_label"] == "B"


def test_same_stem_new_options_remain_pending(service):
    from deeptutor.learning.models import PendingOption

    submit(service, "one", "C")
    other = question("one").model_copy(
        update={
            "question_id": "fresh",
            "options": [
                PendingOption(label="A", body="new A"),
                PendingOption(label="B", body="new B"),
            ],
        }
    )
    service.register_question("path", other)
    service.withdraw_answer("path", "one", candidate(service)["attempt_id"])
    assert service.store.get_active_interaction("path").interaction_id == "fresh"


def test_corrected_grade_does_not_offer_ambiguous_rollback(service):
    card = question("one").model_copy(
        update={
            "options": [
                PendingOption(label="A", body="First option"),
                PendingOption(label="B", body="Second option"),
                PendingOption(label="C", body="Third option"),
            ]
        }
    )
    service.register_question("path", card)
    service.grade_interaction("path", question_id="one", answer="C")
    previous = candidate(service)
    service.repair_question(
        "path", "one", action="correct", expected_answer="Third option", reason="wrong key"
    )
    assert candidate(service) is None
    with pytest.raises(MasteryInteractionError):
        service.withdraw_answer("path", "one", previous["attempt_id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("sync_enabled", [True, False])
@pytest.mark.parametrize("repair_revision", [0, 1])
async def test_withdrawal_precedes_delayed_notebook_write(
    service, tmp_path, monkeypatch, sync_enabled, repair_revision
):
    from deeptutor.learning.assessment import (
        AssessmentRecord,
        record_assessment,
        sync_withdrawn_answer,
    )
    from deeptutor.services.practice.storage import PracticeStore
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore
    from deeptutor.services.settings import interface_settings

    bank = SQLiteSessionStore(db_path=tmp_path / "chat.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: bank)
    monkeypatch.setattr(interface_settings, "get_mastery_question_bank_sync", lambda: sync_enabled)
    session = (await bank.create_session(title="Python"))["id"]
    service.store.bind_session("path", session)
    submit(service, "one", "C", session_id=session, turn_id="current")
    delayed = AssessmentRecord(
        session_id=session,
        turn_id="current",
        question_id="one",
        source="mastery_path",
        question="Question one",
        user_answer="C",
        result="incorrect",
        mastery_path_id="path",
        knowledge_point_id="kp",
    )
    token = candidate(service)["attempt_id"]
    service.withdraw_answer("path", "one", token)
    if repair_revision and sync_enabled:
        # A committed repair projection can reach the bank before the withdrawal sync.
        await record_assessment(delayed.model_copy(update={"repair_revision": repair_revision}))
        assert (await bank.find_notebook_entry(session, "one", "current"))["result"] == "incorrect"
    await sync_withdrawn_answer(service.store, "path", "one", token)
    expected_result = "voided" if sync_enabled else None
    monkeypatch.setattr(interface_settings, "get_mastery_question_bank_sync", lambda: True)
    # A timed-out writer can still finish in its background thread.
    await record_assessment(delayed)
    entry = await bank.find_notebook_entry(session, "one", "current")
    assert (entry["result"] if entry else None) == expected_result
    if sync_enabled:
        assert entry["user_answer"] == "C"
    assert PracticeStore(tmp_path / "chat.db").overview("UTC")["mistakes"] == 0
    assert not service.withdrawal_status("path")["pending_sync"]
    # A retry using a newly generated timestamp also cannot re-grade a
    # withdrawn interaction.
    retry = (
        {"repair_revision": repair_revision + 1}
        if repair_revision
        else {"attempt_id": "late-retry"}
    )
    await record_assessment(delayed.model_copy(update={**retry, "created_at": time.time()}))
    entry = await bank.find_notebook_entry(session, "one", "current")
    assert (entry["result"] if entry else None) == expected_result
    assert PracticeStore(tmp_path / "chat.db").overview("UTC")["mistakes"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("delete_during_sync", [False, True])
async def test_withdrawal_does_not_restore_deleted_notebook_entry(
    service, tmp_path, monkeypatch, delete_during_sync
):
    from deeptutor.api.routers import mastery_path as api
    from deeptutor.learning.assessment import AssessmentRecord, record_assessment
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    bank = SQLiteSessionStore(db_path=tmp_path / "chat.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: bank)
    monkeypatch.setattr(api, "LearningStore", lambda: service.store)
    session = (await bank.create_session(title="Python"))["id"]
    service.store.bind_session("path", session)
    submit(service, "one", session_id=session, turn_id="current")
    grade = AssessmentRecord(
        session_id=session,
        turn_id="current",
        question_id="one",
        source="mastery_path",
        question="Question one",
        user_answer="B",
        result="correct",
        mastery_path_id="path",
        knowledge_point_id="kp",
        attempt_id="original-grade",
    )
    await record_assessment(grade)
    await record_assessment(
        grade.model_copy(update={"turn_id": "earlier", "attempt_id": "earlier-grade"})
    )
    original = await bank.find_notebook_entry(session, "one", "current")
    if not delete_during_sync:
        assert await bank.delete_notebook_entry(original["id"])

    body = api.WithdrawAnswerRequest(question_id="one", attempt_id=candidate(service)["attempt_id"])
    store_record = bank.record_assessment

    async def delete_before_commit(*args, **kwargs):
        assert await bank.delete_notebook_entry(original["id"])
        return await store_record(*args, **kwargs)

    with monkeypatch.context() as fault:
        if delete_during_sync:
            fault.setattr(bank, "record_assessment", delete_before_commit)
        result = await api.withdraw_answer("path", body)
    assert result["withdrawn"] == ["one"]
    assert not result["pending_sync"]
    assert await bank.find_notebook_entry(session, "one", "current") is None
    assert (await bank.find_notebook_entry(session, "one", "earlier"))["result"] == "correct"
    assert await api.withdraw_answer("path", body) == result
    # An independently retried grade can finish after withdrawal, even when
    # it carries a new timestamp. The withdrawn projection must stay absent.
    await record_assessment(
        grade.model_copy(update={"attempt_id": "delayed-grade", "created_at": time.time()})
    )
    assert await bank.find_notebook_entry(session, "one", "current") is None
    attempts = await bank.list_assessment_attempts(session, question_id="one")
    assert sum(event["result"] == "voided" for event in attempts) == 1
    assert (await bank.list_notebook_entries())["total"] == 1

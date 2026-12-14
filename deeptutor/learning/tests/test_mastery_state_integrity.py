"""Regression coverage for Mastery Path state integrity (#1527).

Learning evidence must stay attached only to the objective and question it
was created for. These tests lock the three repairs: outline identity,
invalid-assessment rollback, and non-mastery deferral.
"""

from __future__ import annotations

import json

import pytest

from deeptutor.learning.models import (
    ErrorRecord,
    ErrorType,
    InteractionStatus,
    KnowledgePoint,
    KnowledgeType,
    LearnerMasteryOverride,
    LearningModule,
    LearningProgress,
    MasteryInteraction,
    PendingQuestion,
    QuizAttempt,
    RepetitionState,
    ReviewTask,
)
from deeptutor.learning.policy import is_assessed_mastered, is_mastered, next_objective
from deeptutor.learning.scheduler import SpacedRepetitionScheduler
from deeptutor.learning.service import LearningService, MasteryInteractionError
from deeptutor.learning.storage import LearningStore
from deeptutor.tools.mastery_tool import (
    MasteryBuildTool,
    MasteryDeferObjectiveTool,
    MasteryGradeTool,
    MasteryQuizTool,
    MasteryRepairQuestionTool,
    MasteryReviseTool,
    MasterySkipQuestionTool,
    MasteryStatusTool,
)


def tool_payload(result):
    payload = (result.metadata or {}).get("mastery_quiz")
    return payload if isinstance(payload, dict) else json.loads(result.content)


@pytest.fixture
def path_id(tmp_path, monkeypatch):
    def _init(self, root_arg=None):
        from pathlib import Path

        self._root = Path(tmp_path) / "learning"
        self._root.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(LearningStore, "__init__", _init)
    return "test_path"


def _kp(
    kp_id: str, name: str, module_id: str = "m1", kp_type: KnowledgeType = KnowledgeType.MEMORY
):
    return KnowledgePoint(id=kp_id, name=name, type=kp_type, module_id=module_id)


def _module(mod_id: str, points: list[KnowledgePoint], order: int = 0) -> LearningModule:
    return LearningModule(id=mod_id, name=f"Module {mod_id}", order=order, knowledge_points=points)


def _seed_objective_evidence(tx, kp_id: str, module_id: str, *, mastery: float = 1.0) -> None:
    tx.progress.mastery_levels[kp_id] = mastery
    tx.progress.qualitative_mastery[kp_id] = True
    tx.progress.quiz_attempts.append(
        QuizAttempt(
            question_id=f"q-{kp_id}",
            knowledge_point_id=kp_id,
            module_id=module_id,
            is_correct=True,
        )
    )
    tx.progress.error_records.append(
        ErrorRecord(
            id=f"err-{kp_id}",
            question_id=f"q-{kp_id}",
            knowledge_point_id=kp_id,
            module_id=module_id,
            error_type=ErrorType.APPLICATION_ERROR,
            status="graduated",
        )
    )
    tx.progress.repetition_states[kp_id] = RepetitionState(
        interval_index=2,
        consecutive_correct=2,
        consecutive_wrong=0,
        next_review_at=99.0,
    )
    tx.progress.review_queue.append(
        ReviewTask(
            id=f"rv-{kp_id}",
            knowledge_point_id=kp_id,
            knowledge_type=KnowledgeType.MEMORY,
            due_at=99.0,
            priority=1,
            state=tx.progress.repetition_states[kp_id],
        )
    )
    tx.progress.learner_mastery_overrides[kp_id] = LearnerMasteryOverride(
        knowledge_point_id=kp_id,
        note="prior claim",
    )
    tx.progress.feynman_retries[kp_id] = 1
    tx.progress.feynman_explanations[kp_id] = "old explanation"
    tx.touch()


def _evidence_ids(progress: LearningProgress) -> set[str]:
    ids = set(progress.mastery_levels)
    ids.update(progress.qualitative_mastery)
    ids.update(progress.repetition_states)
    ids.update(progress.learner_mastery_overrides)
    ids.update(progress.feynman_retries)
    ids.update(progress.feynman_explanations)
    ids.update(attempt.knowledge_point_id for attempt in progress.quiz_attempts)
    ids.update(record.knowledge_point_id for record in progress.error_records)
    ids.update(task.knowledge_point_id for task in progress.review_queue)
    ids.update(getattr(progress, "deferred_objectives", {}) or {})
    return ids


async def _build(path_id: str, modules: list[dict]) -> dict:
    result = await MasteryBuildTool().execute(
        _mastery_path_id=path_id,
        mode="replace",
        modules=modules,
    )
    assert result.success, result.content
    return json.loads(result.content)


# ── 1. unrelated replace must not inherit positional state ─────────────────


@pytest.mark.asyncio
async def test_replace_unrelated_objective_does_not_inherit_positional_state(path_id):
    first = await _build(
        path_id,
        [{"name": "Logic", "knowledge_points": [{"name": "Truth tables", "type": "memory"}]}],
    )
    old_id = first["map"]["modules"][0]["knowledge_points"][0]["id"]
    store = LearningStore()
    service = LearningService(store)
    store.mutate(
        path_id, lambda tx: _seed_objective_evidence(tx, old_id, first["map"]["modules"][0]["id"])
    )

    rebuilt = await _build(
        path_id,
        [{"name": "Logic", "knowledge_points": [{"name": "Karnaugh maps", "type": "memory"}]}],
    )
    new_kp = rebuilt["map"]["modules"][0]["knowledge_points"][0]
    progress = store.load(path_id)
    assert progress is not None

    assert new_kp["id"] != old_id
    assert new_kp["status"] == "new"
    assert new_kp["mastery"] == 0.0
    assert new_kp["mastery_source"] == ""
    assert old_id not in _evidence_ids(progress)
    assert new_kp["id"] not in progress.mastery_levels
    assert new_kp["id"] not in {a.knowledge_point_id for a in progress.quiz_attempts}
    assert progress.pending_question is None
    assert store.get_active_interaction(path_id) is None

    events = store.list_events(path_id)
    identity = next(
        event.payload.get("identity_map")
        for event in reversed(events)
        if event.payload.get("identity_map")
    )
    assert old_id in identity["dropped"]
    assert new_kp["id"] in identity["minted"]
    assert old_id not in identity["preserved"]


# ── 2. reorder of unchanged objectives keeps evidence ──────────────────────


@pytest.mark.asyncio
async def test_replace_reorder_keeps_evidence_with_the_objective(path_id):
    built = await _build(
        path_id,
        [
            {
                "name": "Logic",
                "knowledge_points": [
                    {"name": "Truth tables", "type": "memory"},
                    {"name": "De Morgan", "type": "memory"},
                ],
            }
        ],
    )
    first_id = built["map"]["modules"][0]["knowledge_points"][0]["id"]
    second_id = built["map"]["modules"][0]["knowledge_points"][1]["id"]
    store = LearningStore()
    store.mutate(
        path_id,
        lambda tx: _seed_objective_evidence(
            tx, first_id, built["map"]["modules"][0]["id"], mastery=0.8
        ),
    )
    store.mutate(
        path_id,
        lambda tx: _seed_objective_evidence(
            tx, second_id, built["map"]["modules"][0]["id"], mastery=0.4
        ),
    )

    rebuilt = await _build(
        path_id,
        [
            {
                "name": "Logic",
                "knowledge_points": [
                    {"name": "De Morgan", "type": "memory"},
                    {"name": "Truth tables", "type": "memory"},
                ],
            }
        ],
    )
    points = rebuilt["map"]["modules"][0]["knowledge_points"]
    progress = store.load(path_id)
    assert progress is not None

    assert [kp["name"] for kp in points] == ["De Morgan", "Truth tables"]
    assert points[0]["id"] == second_id
    assert points[1]["id"] == first_id
    assert progress.mastery_levels[first_id] == 0.8
    assert progress.mastery_levels[second_id] == 0.4
    assert {a.knowledge_point_id for a in progress.quiz_attempts} == {first_id, second_id}


# ── 3. deleting a pending objective abandons the interaction ───────────────


def test_deleting_pending_objective_abandons_question_and_interaction(tmp_path):
    store = LearningStore(root=tmp_path)
    service = LearningService(store)
    first = _kp("kp1", "Keep me")
    doomed = _kp("kp2", "Drop me")
    service.replace_modules_for_path(
        "test", [_module("m1", [first, doomed])], identity_mode="explicit"
    )

    def prepare(tx):
        tx.progress.current_module_id = "m1"
        tx.progress.current_kp_index = 1
        pending = PendingQuestion(
            question_id="q-drop",
            knowledge_point_id="kp2",
            module_id="m1",
            prompt="Explain it",
            expected_answer="Clearly",
        )
        tx.progress.pending_question = pending
        tx.put_interaction(
            MasteryInteraction(
                interaction_id="q-drop",
                path_id="test",
                question=pending,
                session_id="session-1",
            )
        )
        tx.touch()

    store.mutate("test", prepare)
    progress = service.replace_modules_for_path(
        "test",
        [_module("m1", [first])],
        identity_mode="explicit",
        event_type="topic.map_edited",
    )

    assert progress.pending_question is None
    assert store.get_active_interaction("test") is None
    abandoned = store.get_interaction("test", "q-drop")
    assert abandoned is not None
    assert abandoned.status == InteractionStatus.ABANDONED


# ── 4. full replace vs targeted revise ─────────────────────────────────────


@pytest.mark.asyncio
async def test_full_replace_mints_new_id_for_rewritten_content(path_id):
    built = await _build(
        path_id,
        [
            {
                "name": "Logic",
                "objective": "Read a truth table",
                "knowledge_points": [
                    {"name": "Truth tables", "type": "memory"},
                    {"name": "XOR meaning", "type": "concept"},
                ],
            }
        ],
    )
    module = built["map"]["modules"][0]
    tables_id = module["knowledge_points"][0]["id"]
    xor_id = module["knowledge_points"][1]["id"]
    store = LearningStore()
    store.mutate(
        path_id, lambda tx: _seed_objective_evidence(tx, tables_id, module["id"], mastery=0.8)
    )
    store.mutate(
        path_id, lambda tx: _seed_objective_evidence(tx, xor_id, module["id"], mastery=1.0)
    )

    rebuilt = await _build(
        path_id,
        [
            {
                "name": "Logic",
                "objective": "Read a truth table",
                "knowledge_points": [
                    {"name": "Truth tables", "type": "memory"},
                    {"name": "Karnaugh maps", "type": "concept"},
                ],
            }
        ],
    )
    points = rebuilt["map"]["modules"][0]["knowledge_points"]
    progress = store.load(path_id)
    assert progress is not None

    assert points[0]["id"] == tables_id
    assert progress.mastery_levels[tables_id] == 0.8
    assert points[1]["id"] != xor_id
    assert points[1]["name"] == "Karnaugh maps"
    assert points[1]["status"] == "new"
    assert xor_id not in _evidence_ids(progress)


@pytest.mark.asyncio
async def test_targeted_revise_resets_only_the_rewritten_waypoint(path_id):
    built = await _build(
        path_id,
        [
            {
                "name": "Logic",
                "objective": "Read a truth table",
                "knowledge_points": [
                    {"name": "Truth tables", "type": "memory"},
                    {"name": "XOR meaning", "type": "concept"},
                ],
            }
        ],
    )
    module = built["map"]["modules"][0]
    tables_id = module["knowledge_points"][0]["id"]
    xor_id = module["knowledge_points"][1]["id"]
    store = LearningStore()
    store.mutate(
        path_id, lambda tx: _seed_objective_evidence(tx, tables_id, module["id"], mastery=0.8)
    )

    revised = await MasteryReviseTool().execute(
        _mastery_path_id=path_id,
        module_id=module["id"],
        rewrite=[{"knowledge_point_id": xor_id, "name": "Karnaugh maps", "type": "concept"}],
    )
    payload = json.loads(revised.content)
    progress = store.load(path_id)
    assert progress is not None

    assert payload["knowledge_points"][0]["id"] == tables_id
    assert payload["knowledge_points"][1]["id"] != xor_id
    assert progress.mastery_levels[tables_id] == 0.8
    assert xor_id not in _evidence_ids(progress)
    events = store.list_events(path_id)
    last_replace = next(
        event for event in reversed(events) if event.event_type == "path.module_revised"
    )
    assert last_replace.payload["identity_map"]["mode"] == "explicit"


# ── 5. invalid question void / correct ─────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("correction", "accepted"),
    [
        ("  mQa  ", True),
        (" b ", False),
        ("B. MQA", False),
        ("B. B. MQA", False),
        ("B or D", False),
        ("MQA, paging", False),
    ],
)
async def test_repair_shuffled_choice_updates_only_original_bank_entry(
    path_id, tmp_path, monkeypatch, correction, accepted
):
    import random

    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    bank = SQLiteSessionStore(db_path=tmp_path / "chat.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: bank)
    session_id = (await bank.create_session(title="KV Cache"))["id"]
    service = LearningService(LearningStore())
    service.replace_modules_for_path(path_id, [_module("m1", [_kp("kp1", "KV Cache")])])
    with monkeypatch.context() as shuffle:
        shuffle.setattr(random.Random, "shuffle", lambda _, choices: choices.reverse())
        quiz = tool_payload(
            await MasteryQuizTool().execute(
                _mastery_path_id=path_id,
                _session_id=session_id,
                _turn_id="quiz",
                knowledge_point_id="kp1",
                question="Which technique reduces the number of KV heads?",
                question_type="choice",
                options=["A: MQA", "B: paging", "C: quantization", "D: eviction"],
                expected_answer="quantization",
                explanation="MQA shares KV heads.",
            )
        )
    question_id = quiz["question_id"]
    graded = await MasteryGradeTool().execute(
        _mastery_path_id=path_id, _session_id=session_id, _turn_id="grade", answer="D"
    )
    assert graded.success
    assert json.loads(graded.content)["is_correct"] is False
    before = await bank.find_notebook_entry(session_id, question_id, "grade")
    assert before["options"] == {"A": "eviction", "B": "quantization", "C": "paging", "D": "MQA"}
    assert before["correct_answer"] == "B"
    legacy = {**before, "turn_id": "legacy", "correct_answer": "A"}
    await bank.upsert_notebook_entries(session_id, [legacy])
    old_entry = await bank.find_notebook_entry(session_id, question_id, "legacy")
    assert old_entry["correct_answer"] == "A"
    before_version = service.store.load(path_id).version

    repaired = await MasteryRepairQuestionTool().execute(
        _mastery_path_id=path_id,
        _session_id=session_id,
        _turn_id="repair",
        question_id=question_id,
        action="correct",
        expected_answer=correction,
        reason="MQA is the supported answer.",
    )
    progress = service.store.load(path_id)
    stored = service.store.get_interaction(path_id, question_id)
    after = await bank.find_notebook_entry(session_id, question_id, "grade")
    assert repaired.success is accepted, repaired.content
    if accepted:
        assert json.loads(repaired.content)["is_correct"] is True
        assert stored.question.expected_answer == after["correct_answer"] == "D"
        assert after["options"] == before["options"]
        assert after["is_correct"] is progress.quiz_attempts[0].is_correct is True
        assert progress.learning_evidence[-1].result == "correct"
    else:
        assert "full option body" in repaired.content
        assert progress.version == before_version
        assert stored.question.expected_answer == "B"
        assert after == before
    assert (await bank.list_notebook_entries(session_id=session_id))["total"] == 2
    assert await bank.find_notebook_entry(session_id, question_id, "legacy") == old_entry


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario", ["repeated", "letters", "legacy_void", "foreign_void", "delayed"]
)
async def test_repair_projects_the_committed_choice_revision(
    path_id, tmp_path, monkeypatch, scenario
):
    from deeptutor.learning import assessment
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    bank = SQLiteSessionStore(db_path=tmp_path / "chat.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: bank)
    session_id = (await bank.create_session(title="Choice repair"))["id"]
    service = LearningService(LearningStore())
    service.replace_modules_for_path(path_id, [_module("m1", [_kp("kp1", "Choices")])])
    bodies = (
        {"A": "B", "B": "A"}
        if scenario == "letters"
        else {"A": "first body", "B": "second body", "C": "third body"}
    )
    snapshot = {label: label for label in bodies} if scenario.endswith("_void") else bodies
    picked = "B" if scenario == "letters" else "C"
    question = PendingQuestion(
        question_id="q-repair",
        knowledge_point_id="kp1",
        module_id="m1",
        prompt="Which answer matches?",
        question_type="choice",
        expected_answer="A",
        options=[{"label": label, "body": body} for label, body in snapshot.items()],
    )
    service.register_question(path_id, question, session_id=session_id, turn_id="quiz")
    service.grade_interaction(
        path_id,
        question_id=question.question_id,
        answer=picked,
        session_id=session_id,
        turn_id="grade",
    )
    original = assessment.AssessmentRecord(
        session_id=session_id,
        turn_id="grade",
        question_id=question.question_id,
        source="mastery_path",
        question=question.prompt,
        question_type="single_choice",
        options=bodies,
        correct_answer="A",
        user_answer=picked,
        result="incorrect",
        is_correct=False,
        mastery_path_id=path_id,
        knowledge_point_id="kp1",
        material_id="source-material",
        material_title="Original source",
        section_id="section-1",
        section_title="Original section",
        explanation="Original explanation",
    )
    if scenario == "foreign_void":
        original = original.model_copy(update={"source": "deep_question", "mastery_path_id": ""})
    await assessment.record_assessment(original)

    async def repair(body, action="correct"):
        result = await MasteryRepairQuestionTool().execute(
            _mastery_path_id=path_id,
            _session_id=session_id,
            _turn_id="challenge",
            question_id=question.question_id,
            action=action,
            expected_answer=body,
            reason="Verified correction",
        )
        assert result.success, result.content

    async def entry():
        return await bank.find_notebook_entry(session_id, question.question_id, "grade")

    if scenario.endswith("_void"):
        before = await entry()
        await repair("", action="void")
        after = await entry()
        if scenario == "foreign_void":
            assert after == before
        else:
            assert after["result"] == "voided"
            assert after["resolved"] is True
            for field in before.keys() - {"result", "resolved", "is_correct", "updated_at"}:
                assert after[field] == before[field], field
    elif scenario == "letters":
        await repair("`A`")
        assert (await entry())["correct_answer"] == "B"
        assert (await entry())["is_correct"] is True
        await repair("`B`")
        assert (await entry())["correct_answer"] == "A"
        assert (await entry())["is_correct"] is False
    else:
        write = assessment.record_assessment
        receipts = []
        if scenario == "delayed":

            async def capture(record):
                receipts.append(record)

            monkeypatch.setattr(assessment, "record_assessment", capture)
        for body, label, correct in (
            ("second body", "B", False),
            ("third body", "C", True),
            ("first body", "A", False),
        ):
            await repair(body)
            stored = service.store.get_interaction(path_id, question.question_id)
            assert stored.question.expected_answer == label
            assert stored.result["is_correct"] is correct
            if scenario == "repeated":
                assert (await entry())["correct_answer"] == label
                assert (await entry())["is_correct"] is correct
        if scenario == "delayed":
            for receipt in reversed(receipts):
                await write(receipt)
            await write(receipts[-1])
            await write(original.model_copy(update={"attempt_id": "late-ordinary-grade"}))
        assert (await entry())["correct_answer"] == "A"
        assert (await entry())["is_correct"] is False
        attempts = await bank.list_assessment_attempts(session_id, question_id=question.question_id)
        assert len(attempts) == (5 if scenario == "delayed" else 4)
    assert (await bank.list_notebook_entries(session_id=session_id))["total"] == 1


@pytest.mark.parametrize("learner_answer", ["D", "MQA"])
def test_direct_repair_uses_choice_body_and_regrades_learner_answer(tmp_path, learner_answer):
    service = LearningService(LearningStore(root=tmp_path))
    service.replace_modules_for_path("book1", [_module("m1", [_kp("kp1", "KV Cache")])])
    question = PendingQuestion(
        question_id="q-direct",
        knowledge_point_id="kp1",
        module_id="m1",
        prompt="Which technique reduces the number of KV heads?",
        question_type="choice",
        expected_answer="B",
        options=["A: eviction", "B: quantization", "C: paging", "D: MQA"],
    )
    progress, _, _ = service.register_question("book1", question)
    service.grade_and_record(
        progress,
        question_id=question.question_id,
        knowledge_point_id="kp1",
        module_id="m1",
        user_answer=learner_answer,
        expected_answer="B",
        question_type="choice",
    )
    with pytest.raises(MasteryInteractionError, match="full option body"):
        service.repair_question(
            "book1",
            question.question_id,
            action="correct",
            expected_answer="B",
            reason="stale label",
        )
    progress, details = service.repair_question(
        "book1",
        question.question_id,
        action="correct",
        expected_answer="MQA",
        reason="shared heads",
    )
    assert details["expected_answer"] == "D"
    assert progress.pending_question.expected_answer == "D"
    assert progress.quiz_attempts[0].is_correct is True


@pytest.mark.parametrize("options", [[], ["A", "B"], ["A: MQA", "B: M Q A"]])
@pytest.mark.asyncio
async def test_repair_rejects_missing_or_ambiguous_choice_snapshot(tmp_path, options):
    service = LearningService(LearningStore(root=tmp_path))
    service.replace_modules_for_path("book1", [_module("m1", [_kp("kp1", "KV Cache")])])
    question = PendingQuestion(
        question_id="q-legacy",
        knowledge_point_id="kp1",
        module_id="m1",
        question_type="choice",
        expected_answer="B",
        options=options,
    )
    before, _, _ = service.register_question("book1", question)
    with pytest.raises(MasteryInteractionError, match="full option body"):
        await service.repair_question_semantic(
            "book1", question.question_id, action="correct", expected_answer="MQA", reason="MQA"
        )
    assert service.store.load("book1") == before


def test_void_invalid_question_recomputes_mastery_and_review(tmp_path):
    store = LearningStore(root=tmp_path)
    service = LearningService(store)
    kp = _kp("kp1", "Truth tables")
    service.replace_modules_for_path("book1", [_module("m1", [kp])])
    scheduler = SpacedRepetitionScheduler()
    service.grade_and_record(
        store.load("book1"),
        question_id="q-bad",
        knowledge_point_id="kp1",
        module_id="m1",
        user_answer="C",
        expected_answer="B",
        question_type="choice",
        scheduler=scheduler,
    )
    before = store.load("book1")
    assert before is not None
    assert before.quiz_attempts[0].is_correct is False
    assert before.mastery_levels["kp1"] == 0.0
    assert before.error_records

    progress, details = service.repair_question(
        "book1",
        "q-bad",
        action="void",
        reason="answer key pointed at the wrong option",
        scheduler=scheduler,
    )
    assert details["action"] == "void"
    assert progress.quiz_attempts[0].voided is True
    assert progress.mastery_levels.get("kp1", 0.0) == 0.0
    assert all(record.question_id != "q-bad" for record in progress.error_records)
    assert "kp1" not in progress.repetition_states
    assert progress.review_queue == []
    assert next_objective(progress).knowledge_point_id == "kp1"
    assert next_objective(progress).status != "mastered"


def test_void_removes_only_evidence_for_that_question(tmp_path):
    store = LearningStore(root=tmp_path)
    service = LearningService(store)
    service.replace_modules_for_path("book1", [_module("m1", [_kp("kp1", "Truth tables")])])
    scheduler = SpacedRepetitionScheduler()
    for question_id in ("q-keep", "q-void"):
        service.grade_and_record(
            store.load("book1"),
            question_id=question_id,
            knowledge_point_id="kp1",
            module_id="m1",
            user_answer="A",
            expected_answer="B",
            question_type="choice",
            scheduler=scheduler,
        )

    progress, _ = service.repair_question(
        "book1",
        "q-void",
        action="void",
        reason="invalid second question",
        scheduler=scheduler,
    )

    assert [event.question_id for event in progress.learning_evidence] == ["q-keep"]
    assert progress.repetition_states["kp1"].review_count == 1


def test_correct_answer_key_regrades_and_restores_mastery(tmp_path):
    store = LearningStore(root=tmp_path)
    service = LearningService(store)
    kp = _kp("kp1", "Truth tables")
    service.replace_modules_for_path("book1", [_module("m1", [kp])])
    scheduler = SpacedRepetitionScheduler()
    for question_id, answer, expected in (
        ("q1", "C", "B"),
        ("q2", "C", "C"),
        ("q3", "C", "C"),
    ):
        service.grade_and_record(
            store.load("book1"),
            question_id=question_id,
            knowledge_point_id="kp1",
            module_id="m1",
            user_answer=answer,
            expected_answer=expected,
            question_type="choice",
            scheduler=scheduler,
        )
    before = store.load("book1")
    assert before is not None
    assert before.quiz_attempts[0].is_correct is False

    progress, details = service.repair_question(
        "book1",
        "q1",
        action="correct",
        expected_answer="C",
        reason="C was the factually correct option",
        scheduler=scheduler,
    )
    assert details["is_correct"] is True
    assert progress.quiz_attempts[0].is_correct is True
    assert progress.quiz_attempts[0].voided is False
    assert progress.mastery_levels["kp1"] == 1.0
    assert all(
        record.status == "graduated"
        for record in progress.error_records
        if record.question_id == "q1"
    )


@pytest.mark.asyncio
async def test_repair_question_tool_voids_wrong_key_from_question_bank(
    path_id, tmp_path, monkeypatch
):
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    session_store = SQLiteSessionStore(db_path=tmp_path / "chat.db")
    monkeypatch.setattr(
        "deeptutor.services.session.get_sqlite_session_store", lambda: session_store
    )
    session = await session_store.create_session(title="Mastery Session")
    await _build(
        path_id,
        [{"name": "Logic", "knowledge_points": [{"name": "Truth tables", "type": "memory"}]}],
    )
    status = json.loads((await MasteryStatusTool().execute(_mastery_path_id=path_id)).content)
    kp_id = status["next"]["knowledge_point_id"]
    quiz = tool_payload(
        await MasteryQuizTool().execute(
            _mastery_path_id=path_id,
            knowledge_point_id=kp_id,
            question="Which statement is true?",
            expected_answer="B",
            question_type="choice",
            options=[
                {"label": "A", "body": "false claim"},
                {"label": "B", "body": "also false"},
                {"label": "C", "body": "the true statement"},
            ],
        )
    )
    # The card shuffles options at registration (choice questions), so the
    # factually-true statement no longer owns a fixed label. Resolve its
    # rendered label from the persisted card; the registered (wrong) key
    # follows the "also false" body and can never collide with this label.
    truth_label = next(
        option["label"]
        for option in quiz["pending_question"]["options"]
        if option["body"] == "the true statement"
    )
    graded = json.loads(
        (
            await MasteryGradeTool().execute(
                _mastery_path_id=path_id,
                _session_id=session["id"],
                _turn_id="turn_void_1",
                answer=truth_label,
            )
        ).content
    )
    assert graded["is_correct"] is False
    assert (await session_store.list_notebook_entries(is_correct=False))["total"] == 1

    repaired = json.loads(
        (
            await MasteryRepairQuestionTool().execute(
                _mastery_path_id=path_id,
                _session_id=session["id"],
                _turn_id="turn_void_1",
                question_id=quiz["question_id"],
                action="void",
                reason="expected_answer pointed at an incorrect option",
            )
        ).content
    )
    assert repaired["action"] == "void"
    assert repaired["mastered"] is False
    wrong_after = await session_store.list_notebook_entries(is_correct=False)
    assert wrong_after["total"] == 0
    kept = await session_store.list_notebook_entries()
    assert kept["total"] == 1
    assert kept["items"][0]["is_correct"] is False
    assert kept["items"][0]["result"] == "voided"
    attempts = await session_store.list_assessment_attempts(
        session["id"], question_id=quiz["question_id"]
    )
    assert [attempt["result"] for attempt in attempts] == ["incorrect", "voided"]


# ── 6. defer advances without faking mastery ───────────────────────────────


@pytest.mark.asyncio
async def test_defer_advances_route_without_marking_mastered(path_id):
    await _build(
        path_id,
        [
            {
                "name": "Logic",
                "knowledge_points": [
                    {"name": "Truth tables", "type": "memory"},
                    {"name": "De Morgan", "type": "memory"},
                ],
            }
        ],
    )
    status = json.loads((await MasteryStatusTool().execute(_mastery_path_id=path_id)).content)
    first_id = status["next"]["knowledge_point_id"]
    await MasteryQuizTool().execute(
        _mastery_path_id=path_id,
        knowledge_point_id=first_id,
        question="2+2?",
        expected_answer="4",
    )

    deferred = json.loads(
        (await MasteryDeferObjectiveTool().execute(_mastery_path_id=path_id)).content
    )
    progress = LearningStore().load(path_id)
    assert progress is not None
    first = progress.modules[0].knowledge_points[0]
    second = progress.modules[0].knowledge_points[1]

    assert deferred["knowledge_point_id"] == first.id
    assert deferred["next"]["knowledge_point_id"] == second.id
    assert first.id in progress.deferred_objectives
    assert is_mastered(progress, first) is False
    assert is_assessed_mastered(progress, first) is False
    assert first.id not in progress.learner_mastery_overrides
    assert progress.pending_question is None
    assert LearningStore().get_active_interaction(path_id) is None
    summary = deferred["map"]["modules"][0]["knowledge_points"][0]
    assert summary["status"] != "mastered"
    assert summary["deferred"] is True


@pytest.mark.asyncio
async def test_skip_question_stays_on_the_same_objective(path_id):
    await _build(
        path_id,
        [
            {
                "name": "Logic",
                "knowledge_points": [
                    {"name": "Truth tables", "type": "memory"},
                    {"name": "De Morgan", "type": "memory"},
                ],
            }
        ],
    )
    status = json.loads((await MasteryStatusTool().execute(_mastery_path_id=path_id)).content)
    first_id = status["next"]["knowledge_point_id"]
    await MasteryQuizTool().execute(
        _mastery_path_id=path_id,
        knowledge_point_id=first_id,
        question="2+2?",
        expected_answer="4",
    )
    skipped = json.loads(
        (await MasterySkipQuestionTool().execute(_mastery_path_id=path_id)).content
    )
    progress = LearningStore().load(path_id)
    assert progress is not None
    assert skipped["next"]["knowledge_point_id"] == first_id
    assert skipped["instruction"].startswith("The question was abandoned")
    assert "different question" in skipped["instruction"]
    assert is_mastered(progress, progress.modules[0].knowledge_points[0]) is False
    assert not getattr(progress, "deferred_objectives", {})


def test_legacy_quiz_attempt_without_voided_stays_counted():
    attempt = QuizAttempt.model_validate(
        {"question_id": "q1", "knowledge_point_id": "kp1", "is_correct": True}
    )
    assert attempt.voided is False
    progress = LearningProgress(book_id="old")
    progress.modules = [_module("m1", [_kp("kp1", "Legacy")])]
    assert progress.deferred_objectives == {}


def test_semantic_correction_syncs_evidence_verdict_fields(tmp_path):
    """A semantic repair rewrites the verdict itself, so the evidence must follow (#3226).

    The original wrong grading left the learner's explanation, confidence and
    reference answer on the matching evidence event. Once the question is
    corrected through a semantic receipt, the event must carry the corrected
    feedback/confidence instead of the stale ones the detail panel used to show.
    """
    from deeptutor.core.assessment import Verdict
    from deeptutor.learning.lesson_evidence import objective_fingerprint
    from deeptutor.learning.semantic_assessment import fingerprint

    store = LearningStore(root=tmp_path)
    service = LearningService(store)
    kp = _kp("kp1", "Truth tables")
    service.replace_modules_for_path("book1", [_module("m1", [kp])])
    scheduler = SpacedRepetitionScheduler()
    question = PendingQuestion(
        question_id="q-stale",
        knowledge_point_id="kp1",
        module_id="m1",
        prompt="Which option states the answer?",
        question_type="short",
        expected_answer="B",
    )
    interaction = MasteryInteraction(
        interaction_id="q-stale",
        path_id="book1",
        question=question.model_copy(deep=True),
        session_id="session-1",
        user_answer="C",
    )
    store.mutate(
        "book1",
        lambda tx: (
            tx.put_interaction(interaction),
            tx.touch(),
        ),
    )
    service.grade_and_record(
        store.load("book1"),
        question_id="q-stale",
        knowledge_point_id="kp1",
        module_id="m1",
        user_answer="C",
        expected_answer="B",
        question_type="choice",
        scheduler=scheduler,
        session_id="session-1",
    )
    before = store.load("book1")
    assert before is not None
    # The stale evidence records the original wrong verdict.
    assert before.learning_evidence[-1].feedback == ""
    assert before.learning_evidence[-1].confidence is None

    assessment = {
        "state": fingerprint(store.get_interaction("book1", "q-stale").model_dump()),
        "objective": objective_fingerprint(store.load("book1"), "kp1"),
        "question": question.model_copy(deep=True),
        "receipt": Verdict(
            result="correct",
            confidence=0.95,
            feedback="The learner actually named the right rule.",
            reference_answer="The learner's own wording",
        ).receipt(),
    }
    progress, details = service.repair_question(
        "book1",
        "q-stale",
        action="correct",
        expected_answer="C",
        reason="C was the factually correct option",
        scheduler=scheduler,
        _assessment=assessment,
    )
    assert details["is_correct"] is True
    assert details["feedback"] == "The learner actually named the right rule."
    assert progress.quiz_attempts[0].is_correct is True
    # The evidence event now carries the corrected verdict, not the stale one.
    assert progress.learning_evidence[-1].result == "correct"
    assert progress.learning_evidence[-1].feedback == "The learner actually named the right rule."
    assert progress.learning_evidence[-1].confidence == 0.95
    assert progress.learning_evidence[-1].reference_answer == "The learner's own wording"


def test_keyed_correction_without_receipt_clears_stale_verdict_fields(tmp_path):
    """The non-semantic fallback has no receipt, so it must clear stale fields (#3226)."""
    from deeptutor.learning.lesson_evidence import objective_fingerprint
    from deeptutor.learning.semantic_assessment import fingerprint

    store = LearningStore(root=tmp_path)
    service = LearningService(store)
    kp = _kp("kp1", "Truth tables")
    service.replace_modules_for_path("book1", [_module("m1", [kp])])
    scheduler = SpacedRepetitionScheduler()
    question = PendingQuestion(
        question_id="q-clear",
        knowledge_point_id="kp1",
        module_id="m1",
        prompt="Which option states the answer?",
        question_type="choice",
        expected_answer="B",
        source_evidence={},
        options=["A: clause one", "B: clause two"],
    )
    interaction = MasteryInteraction(
        interaction_id="q-clear",
        path_id="book1",
        question=question.model_copy(deep=True),
        session_id="session-1",
        user_answer="A",
        # An older fallback repair left no semantic verdict on the
        # interaction, but the evidence event itself still carries stale
        # verdict-derived fields that a keyed re-grade must clear.
        result={"feedback": "stale explanation"},
    )
    store.mutate(
        "book1",
        lambda tx: (
            tx.put_interaction(interaction),
            tx.touch(),
        ),
    )
    service.grade_and_record(
        store.load("book1"),
        question_id="q-clear",
        knowledge_point_id="kp1",
        module_id="m1",
        user_answer="A",
        expected_answer="B",
        question_type="choice",
        scheduler=scheduler,
        session_id="session-1",
    )
    store.mutate(
        "book1",
        lambda tx: (
            setattr(tx.progress.learning_evidence[-1], "feedback", "stale explanation"),
            setattr(tx.progress.learning_evidence[-1], "confidence", 0.9),
            setattr(tx.progress.learning_evidence[-1], "reference_answer", "B"),
            tx.touch(),
        ),
    )
    assert store.load("book1").learning_evidence[-1].confidence == 0.9

    progress, _ = service.repair_question(
        "book1",
        "q-clear",
        action="correct",
        expected_answer="clause one",
        reason="A was the factually correct option",
        scheduler=scheduler,
    )
    assert progress.quiz_attempts[0].is_correct is True
    # Without a receipt the fallback clears the stale verdict fields.
    assert progress.learning_evidence[-1].confidence is None
    assert progress.learning_evidence[-1].feedback == "A was the factually correct option"
    assert progress.learning_evidence[-1].reference_answer == ""

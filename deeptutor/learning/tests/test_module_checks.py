import json
import time

import pytest

from deeptutor.learning.models import KnowledgePoint, LearningModule, PendingQuestion
from deeptutor.learning.module_checks import (
    ModuleCheckError,
    change_check,
    current_status,
    mark_module_check_help,
    project_check,
    session_has_open_check,
    start_check,
)
from deeptutor.learning.scheduler import SpacedRepetitionScheduler
from deeptutor.learning.service import LearningService, MasteryInteractionError
from deeptutor.learning.storage import LearningStore


@pytest.fixture
def service(tmp_path):
    service = LearningService(LearningStore(root=tmp_path))
    modules = [
        LearningModule(
            id="m",
            name="Database tasks",
            order=0,
            knowledge_points=[
                KnowledgePoint(id="query", name="Queries", type="memory", module_id="m"),
                KnowledgePoint(
                    id="transaction", name="Transactions", type="procedure", module_id="m"
                ),
                KnowledgePoint(id="rollback", name="Rollback", type="concept", module_id="m"),
            ],
        ),
        LearningModule(
            id="later",
            name="Other",
            order=1,
            knowledge_points=[
                KnowledgePoint(id="other", name="Other", type="memory", module_id="later")
            ],
        ),
    ]
    service.replace_modules_for_path("path", modules)
    for point_id in ("query", "transaction", "rollback"):
        service.set_learner_mastery_override("path", point_id, mastered=True)
    return service


def question(qid, point_id, *, assisted=False):
    return PendingQuestion(
        question_id=qid,
        knowledge_point_id=point_id,
        module_id="m",
        question_type="short",
        prompt=f"Inventory scenario: {qid}",
        expected_answer="42",
        assistance_used=assisted,
    )


def view(service, run_id):
    progress = service.store.load("path")
    run = next(run for run in progress.module_checks if run.run_id == run_id)
    return project_check(progress, run)


def test_group_receipts_and_recovery_are_native(service):
    progress, run = start_check(service.store, "path", "m", "request", [])
    assert view(service, run.run_id)["total"] == 3
    _, duplicate = start_check(service.store, "path", "m", "request", [])
    assert duplicate.run_id == run.run_id
    assert not progress.quiz_attempts
    group = PendingQuestion(
        question_id="group",
        knowledge_point_id="query",
        module_id="m",
        question_type="group",
        questions=[question("q1", "query"), question("q2", "transaction", assisted=True)],
    )
    service.register_question("path", group, session_id=run.session_id)
    progress, _, _ = service.grade_interaction(
        "path",
        answer="",
        answers={"q1": "42"},
        question_id="group",
        session_id=run.session_id,
        scheduler=SpacedRepetitionScheduler(),
    )
    assert len(progress.quiz_attempts) == 1
    assert view(service, run.run_id)["independent_correct"] == 1
    assert view(service, run.run_id)["has_pending_question"]
    with pytest.raises(ModuleCheckError, match="pending"):
        change_check(service.store, "path", run.run_id, "pause")
    with pytest.raises(MasteryInteractionError, match="original module check"):
        service.register_question("path", question("other-session", "other"), session_id="other")
    reopened = LearningService(LearningStore(root=service.store.db_path.parent))
    _, interaction, _ = reopened.register_question(
        "path", None, pending_action="resume", resume_question_id="group", session_id=run.session_id
    )
    assert interaction.question.question_id == "group"
    progress, _, _ = reopened.grade_interaction(
        "path",
        answer="",
        answers={"q2": "42"},
        question_id="group",
        session_id=run.session_id,
        scheduler=SpacedRepetitionScheduler(),
    )
    assert len(progress.quiz_attempts) == 2
    assert view(reopened, run.run_id)["criteria"][1]["result"] == "assisted_correct"
    progress, _, replayed = reopened.grade_interaction(
        "path", answer="", answers={"q2": "42"}, question_id="group", session_id=run.session_id
    )
    assert replayed and len(progress.quiz_attempts) == 2
    change_check(reopened.store, "path", run.run_id, "pause")
    assert view(reopened, run.run_id)["status"] == "paused"
    change_check(reopened.store, "path", run.run_id, "resume")
    assert view(reopened, run.run_id)["checked"] == 2


@pytest.mark.asyncio
async def test_qualitative_receipt_is_not_an_independent_transfer_score(service, monkeypatch):
    from deeptutor.learning import semantic_assessment

    async def judge(_config, items):
        return {
            item["question_id"]: semantic_assessment.Verdict(
                result="correct", confidence=0.99, feedback="Explained rollback"
            )
            for item in items
        }

    monkeypatch.setattr(semantic_assessment, "judge_answers", judge)
    _, run = start_check(service.store, "path", "m", "request", ["rollback"])
    progress, _ = await service.assess_qualitative_semantic(
        "path",
        "rollback",
        learner_answer="Rollback undoes uncommitted changes.",
        session_id=run.session_id,
        turn_id="turn",
        config=object(),
    )
    result = view(service, run.run_id)
    assert result["checked"] == 1 and result["qualitative_correct"] == 1
    assert result["independent_correct"] == 0
    criterion = result["criteria"][0]
    assert criterion["receipt_id"] == progress.learning_evidence[-1].evidence_id
    assert not criterion["question_ids"]
    await service.assess_qualitative_semantic(
        "path",
        "rollback",
        learner_answer="Rollback undoes uncommitted changes.",
        session_id=run.session_id,
        turn_id="turn",
        config=object(),
    )
    assert len(service.store.load("path").learning_evidence) == 1


def test_ordinary_assessments_cannot_join_a_check_and_invalidated_receipt_recomputes(service):
    _, run = start_check(service.store, "path", "m", "request", ["query"])
    service.register_question("path", question("ordinary", "query"), session_id="ordinary")
    service.grade_interaction("path", answer="42", question_id="ordinary", session_id="ordinary")
    assert view(service, run.run_id)["checked"] == 0
    with pytest.raises(MasteryInteractionError, match="planned assessment"):
        service.register_question("path", question("outside", "other"), session_id=run.session_id)
    service.register_question("path", question("native", "query"), session_id=run.session_id)
    service.grade_interaction("path", answer="42", question_id="native", session_id=run.session_id)
    assert view(service, run.run_id)["independent_correct"] == 1
    # A superseding legacy row for the same identity invalidates the old result.
    snapshot = service.store.load("path")
    latest = snapshot.quiz_attempts[-1]
    snapshot.quiz_attempts.append(
        latest.model_copy(update={"voided": True, "timestamp": latest.timestamp + 1})
    )
    assert (
        project_check(snapshot, snapshot.module_checks[0])["criteria"][0]["result"] == "invalidated"
    )
    service.repair_question("path", "native", action="void", reason="Invalid answer key")
    assert view(service, run.run_id)["criteria"][0]["result"] == "invalidated"
    assert view(service, run.run_id)["independent_correct"] == 0


def test_module_check_question_answer_and_grade_belong_to_its_session(service):
    _, run = start_check(service.store, "path", "m", "owner", ["query"])
    service.register_question("path", question("ordinary", "query"), session_id="ordinary")
    with pytest.raises(MasteryInteractionError, match="unrelated pending question"):
        service.record_question_answer(
            "path", "42", interaction_id="ordinary", session_id=run.session_id
        )
    with pytest.raises(MasteryInteractionError, match="unrelated pending question"):
        service.grade_interaction(
            "path", answer="42", question_id="ordinary", session_id=run.session_id
        )
    # Ordinary questions remain resumable and gradeable across regular sessions.
    service.grade_interaction("path", answer="42", question_id="ordinary", session_id="study-two")
    assert view(service, run.run_id)["checked"] == 0

    service.register_question("path", question("module", "query"), session_id=run.session_id)
    with pytest.raises(MasteryInteractionError, match="original module check"):
        service.mark_question_awaiting("path", interaction_id="module", session_id="ordinary")
    with pytest.raises(MasteryInteractionError, match="original module check"):
        service.record_question_answer("path", "42", interaction_id="module", session_id="ordinary")
    with pytest.raises(MasteryInteractionError, match="original module check"):
        service.grade_interaction("path", answer="42", question_id="module", session_id="ordinary")
    assert view(service, run.run_id)["has_pending_question"]
    assert view(service, run.run_id)["checked"] == 0
    assert service.store.get_active_interaction("path").session_id == run.session_id

    service.record_question_answer("path", "42", interaction_id="module", session_id=run.session_id)
    progress, _, replayed = service.grade_interaction(
        "path", answer="42", question_id="module", session_id=run.session_id
    )
    assert not replayed and progress.learning_evidence[-1].session_id == run.session_id
    progress, _, replayed = service.grade_interaction(
        "path", answer="42", question_id="module", session_id=run.session_id
    )
    assert replayed and len(progress.quiz_attempts) == 2
    assert view(service, run.run_id)["independent_correct"] == 1

    # An imported receipt written by a different conversation cannot claim a check result.
    foreign_receipt = progress.model_copy(deep=True)
    foreign_receipt.learning_evidence[-1].session_id = "ordinary"
    assert (
        project_check(foreign_receipt, foreign_receipt.module_checks[0])["criteria"][0]["result"]
        == "invalidated"
    )


@pytest.mark.asyncio
async def test_module_check_partial_group_rejects_foreign_semantic_answers(service):
    _, run = start_check(service.store, "path", "m", "group-owner", ["query", "transaction"])
    group = PendingQuestion(
        question_id="group",
        knowledge_point_id="query",
        module_id="m",
        question_type="group",
        questions=[question("first", "query"), question("second", "transaction")],
    )
    service.register_question("path", group, session_id=run.session_id)
    service.grade_interaction(
        "path", answer="", answers={"first": "42"}, question_id="group", session_id=run.session_id
    )
    with pytest.raises(MasteryInteractionError, match="original module check"):
        service.record_question_answer(
            "path", "", answers={"second": "42"}, interaction_id="group", session_id="ordinary"
        )
    with pytest.raises(MasteryInteractionError, match="original module check"):
        await service.grade_interaction_semantic(
            "path", answer="", answers={"second": "42"}, question_id="group", session_id="ordinary"
        )
    assert service.store.get_active_interaction("path").answers == {"first": "42"}
    assert view(service, run.run_id)["checked"] == 1
    progress, _, _ = service.grade_interaction(
        "path", answer="", answers={"second": "42"}, question_id="group", session_id=run.session_id
    )
    assert len(progress.quiz_attempts) == 2
    assert view(service, run.run_id)["independent_correct"] == 2


@pytest.mark.parametrize("hints", [False, True])
def test_latest_legacy_result_respects_visual_assistance(service, hints):
    _, run = start_check(service.store, "path", "m", "legacy", ["query"])
    service.register_question("path", question("q", "query"), session_id=run.session_id)
    service.grade_interaction("path", answer="42", question_id="q", session_id=run.session_id)
    snapshot = service.store.load("path")
    original = snapshot.quiz_attempts[-1]
    latest = original.model_copy(
        update={
            "result": None,
            "timestamp": original.timestamp + 1,
            "visual_context": {"hints_used": 1} if hints else {},
        }
    )
    # Imported history can be stored out of order. The durable question's
    # latest attempt, including old schemas without result, owns the evidence.
    snapshot.quiz_attempts.insert(0, latest)
    check = project_check(snapshot, snapshot.module_checks[0])
    assert check["criteria"][0]["result"] == (
        "assisted_correct" if hints else "independent_correct"
    )
    assert check["independent_correct"] == (0 if hints else 1)


def test_delivered_help_marks_only_unanswered_module_check_items(service):
    _, run = start_check(service.store, "path", "m", "help", ["query", "transaction"])
    group = PendingQuestion(
        question_id="group",
        knowledge_point_id="query",
        module_id="m",
        question_type="group",
        questions=[question("first", "query"), question("second", "transaction")],
    )
    service.register_question("path", group, session_id=run.session_id)
    service.record_question_answer(
        "path", "", answers={"first": "42"}, interaction_id="group", session_id=run.session_id
    )
    for objective in ("query", "transaction"):
        service.store.mutate(
            "path", lambda tx: mark_module_check_help(tx, objective, delivered_at=time.time())
        )
    pending = service.store.load("path").pending_question
    assert [item.assistance_used for item in pending.questions] == [False, True]
    service.grade_interaction(
        "path", answer="", answers={"second": "42"}, question_id="group", session_id=run.session_id
    )
    assert view(service, run.run_id)["independent_correct"] == 1
    assert [row["result"] for row in view(service, run.run_id)["criteria"]] == [
        "independent_correct",
        "assisted_correct",
    ]

    service.register_question("path", question("ordinary-help", "query"), session_id="normal")
    service.store.mutate(
        "path", lambda tx: mark_module_check_help(tx, "query", delivered_at=time.time())
    )
    assert not service.store.load("path").pending_question.assistance_used


def test_module_scope_checks_edits_but_not_order_or_unrelated_path_evidence(service):
    _, run = start_check(service.store, "path", "m", "request", [])

    def reorder(tx):
        tx.progress.modules[0].order = 10
        tx.touch()

    service.store.mutate("path", reorder)
    assert view(service, run.run_id)["status"] == "in_progress"

    def edit(tx):
        tx.progress.modules[0].knowledge_points[0].name = "Changed requirement"
        tx.touch()

    service.store.mutate("path", edit)
    assert current_status(service.store.load("path"), run) == "stale"


@pytest.mark.parametrize("ending", ["finish", "cancel", "stale"])
def test_ended_check_releases_its_conversation_and_keeps_its_results(service, ending):
    _, run = start_check(service.store, "path", "m", "request", ["query", "transaction"])
    service.store.bind_session("path", run.session_id)
    service.register_question("path", question("planned", "query"), session_id=run.session_id)
    service.grade_interaction("path", answer="42", question_id="planned", session_id=run.session_id)
    change_check(service.store, "path", run.run_id, "pause")
    with pytest.raises(MasteryInteractionError, match="Resume"):
        service.register_question("path", question("paused", "query"), session_id=run.session_id)
    assert session_has_open_check(service.store, run.session_id)

    if ending == "stale":

        def edit(tx):
            tx.progress.modules[0].knowledge_points[1].name = "Changed requirement"
            tx.touch()

        service.store.mutate("path", edit)
    else:
        change_check(service.store, "path", run.run_id, ending)
    assert not session_has_open_check(service.store, run.session_id)
    with pytest.raises(ModuleCheckError, match="ended"):
        change_check(service.store, "path", run.run_id, "resume")

    before = view(service, run.run_id)
    # The same conversation keeps working as an ordinary review, including an
    # objective outside the plan and one the check had already covered.
    for qid, point_id in (("later-query", "query"), ("later-transaction", "transaction")):
        service.register_question("path", question(qid, point_id), session_id=run.session_id)
        service.record_question_answer("path", "42", interaction_id=qid, session_id=run.session_id)
        service.grade_interaction("path", answer="42", question_id=qid, session_id=run.session_id)
    after = view(service, run.run_id)
    assert after["status"] == before["status"]
    assert after["criteria"] == before["criteria"]
    assert after["checked"] == 1


@pytest.mark.asyncio
async def test_ended_check_no_longer_limits_the_tutor_tools(service, monkeypatch):
    from deeptutor.capabilities.mastery import tools

    monkeypatch.setattr(tools, "_new_service", lambda: service)
    _, run = start_check(service.store, "path", "m", "request", ["query"])
    kwargs = {"_session_id": run.session_id, "_mastery_session_mode": "review"}

    def refusal(kp_id):
        return tools._review_scope_refusal(kwargs, service.store.load("path"), kp_id)

    assert refusal("query") is None
    assert "active module check plan" in refusal("transaction").content
    change_check(service.store, "path", run.run_id, "pause")
    assert "Resume this module check" in refusal("query").content
    blocked = await tools.MasteryModeTool().execute(_mastery_path_id="path", mode="study", **kwargs)
    assert not blocked.success and "Finish or cancel" in blocked.content

    change_check(service.store, "path", run.run_id, "cancel")
    assert refusal("query") is None
    assert refusal("transaction") is None
    # Ordinary review still refuses an objective that was never mastered.
    assert "not mastered yet" in refusal("other").content
    switched = await tools.MasteryModeTool().execute(
        _mastery_path_id="path", mode="study", **kwargs
    )
    assert "module check" not in switched.content


@pytest.mark.asyncio
async def test_status_is_scoped_to_dedicated_session(service, monkeypatch):
    from deeptutor.capabilities.mastery import tools

    monkeypatch.setattr(tools, "_new_service", lambda: service)
    _, run = start_check(service.store, "path", "m", "request", ["query"])
    status = await tools.MasteryStatusTool().execute(
        _mastery_path_id="path",
        _session_id=run.session_id,
        _mastery_session_mode="review",
        _working_brief=True,
    )
    assert json.loads(status.content)["module_check"]["run_id"] == run.run_id
    ordinary = await tools.MasteryStatusTool().execute(
        _mastery_path_id="path", _session_id="unrelated", _mastery_session_mode="review"
    )
    assert "module_check" not in json.loads(ordinary.content)
    service.register_question("path", question("module", "query"), session_id=run.session_id)
    ordinary = await tools.MasteryStatusTool().execute(
        _mastery_path_id="path", _session_id="unrelated", _mastery_session_mode="review"
    )
    assert (
        "Resume the original module check"
        in json.loads(ordinary.content)["pending_interaction"]["instruction"]
    )
    for tool, arguments in (
        (tools.MasteryModeTool(), {"mode": "study"}),
        (tools.MasterySwitchTool(), {"path_id": "different"}),
        (tools.MasteryLeaveTool(), {}),
    ):
        refusal = await tool.execute(
            _mastery_path_id="path",
            _session_id=run.session_id,
            _mastery_session_mode="review",
            **arguments,
        )
        assert not refusal.success


@pytest.mark.asyncio
async def test_native_teaching_receipt_marks_check_help(service, monkeypatch):
    from deeptutor.capabilities.mastery import tools

    monkeypatch.setattr(tools, "_new_service", lambda: service)
    _, run = start_check(service.store, "path", "m", "teach", ["query"])
    service.register_question("path", question("hinted", "query"), session_id=run.session_id)
    explanation = "The query combines the rows from the two inventory tables."
    result = await tools.MasteryNoteExplainedTool().execute(
        _mastery_path_id="path",
        _session_id=run.session_id,
        _turn_id="help-turn",
        _mastery_session_mode="review",
        knowledge_point_id="query",
        summary=explanation,
        explanation_quote=explanation,
        _teaching_delivery=lambda: {
            "path_id": "path",
            "session_id": run.session_id,
            "turn_id": "help-turn",
            "segments": ((1, time.time(), explanation),),
        },
    )
    assert result.success, result.content
    assert service.store.load("path").pending_question.assistance_used
    service.grade_interaction("path", answer="42", question_id="hinted", session_id=run.session_id)
    assert view(service, run.run_id)["criteria"][0]["result"] == "assisted_correct"


def test_api_starts_idempotent_review_session_and_lists_history(service, tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import mastery_path as api
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    sessions = SQLiteSessionStore(db_path=tmp_path / "sessions.db")
    monkeypatch.setattr(api, "LearningStore", lambda: service.store)
    monkeypatch.setattr("deeptutor.services.session.get_session_store", lambda: sessions)
    app = FastAPI()
    app.include_router(api.router, prefix="/api/mastery-paths")
    with TestClient(app) as client:
        url = "/api/mastery-paths/topics/path/modules/m/checks"
        response = client.post(url, json={"request_id": "request", "objective_ids": ["query"]})
        assert response.status_code == 200, response.text
        first = response.json()
        assert service.store.path_id_for_session(first["session_id"]) == "path"
        assert (
            client.put(
                f"/api/mastery-paths/topics/path/sessions/{first['session_id']}/mode",
                json={"mode": "study"},
            ).status_code
            == 409
        )
        assert (
            client.post(url, json={"request_id": "request", "objective_ids": ["query"]}).json()[
                "run_id"
            ]
            == first["run_id"]
        )
        detail = f"/api/mastery-paths/topics/path/module-checks/{first['run_id']}"
        assert client.get(detail).json()["criteria"][0]["knowledge_point_id"] == "query"
        assert (
            client.post(detail + "/actions", json={"action": "finish"}).json()["status"]
            == "finished"
        )
        mode_url = f"/api/mastery-paths/topics/path/sessions/{first['session_id']}/mode"
        changed = client.put(mode_url, json={"mode": "study"})
        assert changed.status_code == 200, changed.text
        assert (
            client.get("/api/mastery-paths/topics/path/module-checks?module_id=m").json()["total"]
            == 1
        )
        next_response = client.post(url, json={"request_id": "next", "objective_ids": ["query"]})
        assert next_response.status_code == 200, next_response.text
        second = next_response.json()
        summaries = client.get("/api/mastery-paths/topics/path/sessions").json()["sessions"]
        assert {row["session_id"] for row in summaries if row["is_module_check"]} == {
            first["session_id"],
            second["session_id"],
        }
        assert client.get(detail).json()["status"] == "finished"
        assert client.get("/api/mastery-paths/topics/missing/module-checks").status_code == 404

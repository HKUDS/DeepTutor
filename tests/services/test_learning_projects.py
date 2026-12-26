"""Cross-subject planning, grounding, question verification and persistence."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import zipfile

from pydantic import ValidationError
import pytest

from deeptutor.services.learning_projects import planner
from deeptutor.services.learning_projects.models import (
    Check,
    Draft,
    ProgressSnapshot,
    ProjectIntent,
    ProjectRequest,
    Submission,
    TopicProgress,
    validate_links,
)
from deeptutor.services.learning_projects.progress import build_progress_snapshot
from deeptutor.services.learning_projects.review import assess
from deeptutor.services.learning_projects.store import LearningProjectStore, ProjectConflict
from deeptutor.services.workspace.context import workspace_context
from tests.services.workspace.test_data_scope import account as account


def _plan():
    return {
        "title": "A commute map",
        "outcome": "Publish a travel time map",
        "subjects": [
            {"name": "Geography", "starting_point": "Read a scale", "role": "Locate routes"},
            {"name": "Statistics", "starting_point": "Measure times", "role": "Compare routes"},
        ],
        "milestones": [
            {
                "title": title,
                "subjects": ["Geography", "Statistics"],
                "connection": "Group commute times by neighborhood",
                "task": task,
                "criteria": "Include all three locations and explain the comparison",
            }
            for title, task in [
                ("Sample", "Find median travel times for three stations"),
                ("Map", "Plot times for three stations on the same scale"),
            ]
        ],
    }


@pytest.mark.asyncio
async def test_detect_first_then_read_relevant_progress_and_replan(monkeypatch):
    events = []
    snapshots = [
        TopicProgress(
            path_id="hidden",
            name="Statistics",
            assessed=i,
            total=2,
            gaps=["Median", "Sample bias"][i:],
        )
        for i in (0, 1)
    ]

    def progress(query):
        events.append("progress")
        assert "Statistics" in query
        return ProgressSnapshot(topics=[snapshots.pop(0)], tasks=["Do not share (todo)"])

    async def ask(instruction, data, schema):
        events.append(schema.__name__)
        assert "hidden" not in json.dumps(data) and "Do not share" not in json.dumps(data)
        if schema is ProjectIntent:
            assert data == {"goal": "Map the commute"}
            return json.dumps({"subjects": ["Geography", "Statistics"], "product": "A map"})
        if schema is Draft:
            result = _plan()
            if "revision" in data:
                assert data["progress"]["topics"][0]["assessed"] == 1
                assert data["revision"]["remaining"] == 1
                assert data["revision"]["accepted"] == ["Sample"]
                assert data["revision"]["update"] == "Use a smaller data set"
                result["milestones"] = [result["milestones"][1]]
                result["milestones"][0]["task"] = "Map the sample bias in three small neighborhoods"
            else:
                assert data["progress"]["topics"][0]["assessed"] == 0
            return json.dumps(result)
        if schema is planner.Assessments:
            return json.dumps(
                {
                    "checks": [
                        {
                            "question": f"Median of 3, 5, {8 + i}?",
                            "correct": "5",
                            "distractors": ["3", "8"],
                        }
                        for i, _ in enumerate(data["tasks"])
                    ]
                }
            )
        assert schema is planner.Solutions
        assert "correct" not in json.dumps(data)
        return json.dumps(
            {
                "solutions": [
                    next(k for k, v in q["choices"].items() if v == "5") for q in data["problems"]
                ]
            }
        )

    monkeypatch.setattr(planner, "build_progress_snapshot", progress)
    monkeypatch.setattr(planner, "ask_model", ask)
    request = ProjectRequest(prompt="Map the commute")
    state = await planner.plan_project(request)
    assert events[:3] == ["ProjectIntent", "progress", "Draft"]
    assert "Median" in state.project.subjects[1].starting_point
    assert state.project.completed == 0
    first = state.project.milestones[0]

    async def grade(*args):
        return json.dumps({"quote": "3,5,8", "passed": True, "feedback": "Correct."})

    monkeypatch.setattr("deeptutor.services.learning_projects.review.ask_model", grade)
    attempt = await assess(
        state, first.id, Submission(revision=1, answer="5", work="3,5,8 median = 5")
    )
    state.project.attempts.append(attempt)
    revised = await planner.plan_project(request, state, "Use a smaller data set")
    assert revised.project.id == state.project.id
    assert revised.project.completed == 1
    assert revised.project.milestones[0] == first
    assert revised.project.attempts == [attempt]
    assert revised.project.milestones[1].id != state.project.milestones[1].id
    assert "Sample bias" in revised.project.subjects[1].starting_point
    assert revised.project.milestones[1].task.startswith("Map the sample bias")
    assert events.count("ProjectIntent") == 1


@pytest.mark.asyncio
async def test_no_progress_and_no_model_calls_for_opted_out_lab(monkeypatch):
    monkeypatch.setattr(planner, "ask_model", lambda *_: pytest.fail("called a model"))
    monkeypatch.setattr(planner, "build_progress_snapshot", lambda *_: pytest.fail("read history"))
    state = await planner.plan_project(
        ProjectRequest(prompt="Attention", example=True, use_progress=False)
    )
    assert state.project.snapshot == ProgressSnapshot()


@pytest.mark.parametrize("names", [["Geography", "Geography"], ["Geography", "Unknown"]])
def test_rejects_invented_or_duplicate_subjects(names):
    draft = Draft.model_validate(_plan())
    draft.milestones[0].subjects = names
    with pytest.raises(ValueError):
        validate_links(draft.subjects, draft.milestones)


def test_rejects_disconnected_topics_even_when_all_are_used():
    draft = Draft.model_validate(_plan())
    for name in ("Art", "Music"):
        draft.subjects.append(draft.subjects[0].model_copy(update={"name": name}))
    draft.milestones[-1].subjects = ["Art", "Music"]
    with pytest.raises(ValueError, match="Disconnected"):
        validate_links(draft.subjects, draft.milestones)


def test_model_options_are_normalized_without_disclosing_a_solution():
    check = Check.model_validate(
        {
            "question": "Median of 1, 3, 5?\nA. 1\nB. 3\nC. 5\n正确选项：B",
            "correct": "B",
            "distractors": ["A", "C"],
        }
    )
    assert check.question == "Median of 1, 3, 5?" and check.correct == "3"
    assert check.distractors == ["1", "5"]
    with pytest.raises(ValidationError):
        Check(question="2+2? Answer: 4", correct="4", distractors=["2", "3"])


@pytest.mark.asyncio
async def test_ambiguous_checks_retry_only_the_disputed_step(monkeypatch):
    batches = []

    async def ask(instruction, data, schema):
        if schema is planner.Assessments:
            batches.append(len(data["tasks"]))
            return json.dumps(
                {
                    "checks": [
                        {"question": task, "correct": "correct", "distractors": ["one", "two"]}
                        for task in data["tasks"]
                    ]
                }
            )
        answers = [
            next(k for k, v in p["choices"].items() if v == "correct") for p in data["problems"]
        ]
        if len(batches) == 1:
            answers[-1] = "?"
        return json.dumps({"solutions": answers})

    monkeypatch.setattr(planner, "ask_model", ask)
    checks = await planner._questions(Draft.model_validate(_plan()).milestones)
    assert batches == [2, 1] and len(checks) == 2


def test_stale_writes_cannot_overwrite_work(tmp_path):
    store = LearningProjectStore(tmp_path)
    initial = asyncio.run(
        planner.plan_project(ProjectRequest(prompt="Attention", example=True, use_progress=False))
    )
    uid = store.save(initial).project.id
    states = [store.get(uid), store.get(uid)]

    def save(state):
        try:
            return store.save(state, expected_revision=1).project.revision
        except ProjectConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, states))
    assert results.count(2) == results.count(None) == 1
    assert store.get(uid).project.revision == 2


def test_real_workspace_progress_and_portable_project_store(account):
    from deeptutor.learning.models import KnowledgePoint, LearningModule, TopicMetadata
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore
    from deeptutor.services.learning_journal import get_learning_journal_store
    from deeptutor.services.task_board import CreateCard, get_task_board_store
    from deeptutor.services.workspace.data_migration import export_data, export_path, migrate_data

    target = account.create_workspace("新 工作区")["workspace_id"]
    with workspace_context():
        store = LearningStore()
        module = LearningModule(
            id="m",
            name="Code",
            order=0,
            knowledge_points=[
                KnowledgePoint(id=key, name=name, type="concept", module_id="m")
                for key, name in [("a", "Functions"), ("b", "Stable softmax")]
            ],
        )
        LearningService(store).create_topic(
            "topic_py",
            name="Python",
            modules=[module],
            metadata=TopicMetadata(path_id="topic_py", goal="Numerical Python"),
            sources=[],
        )
        with store.transaction("topic_py") as tx:
            tx.progress.qualitative_mastery[tx.progress.modules[0].knowledge_points[0].id] = True
            tx.touch()
        get_learning_journal_store().set_mission(topic="英语", level="Can read abstracts")
        get_learning_journal_store().add_record(title="Unrelated history", insight="private")
        board = get_task_board_store(migrate_legacy=False)
        board.create(CreateCard(title="Python project", note="private"), "")
        board.create(CreateCard(title="Python other workspace"), target)
        snapshot = build_progress_snapshot("English and Python")
        assert snapshot.topics[0].assessed == 1
        assert snapshot.topics[0].gaps == ["Stable softmax"]
        assert snapshot.journal == ["英语 Can read abstracts"]
        assert snapshot.tasks == ["Python project (todo)"]
        assert "private" not in snapshot.model_dump_json()
        request = ProjectRequest(prompt="English and Python", example=True, use_progress=False)
        project = LearningProjectStore().save(asyncio.run(planner.plan_project(request))).project
        result = export_data("", ["learning_projects"])
        with zipfile.ZipFile(export_path(result["id"])) as archive:
            assert "learning_projects/projects.sqlite3" in archive.namelist()
    with workspace_context(target):
        assert LearningProjectStore().summaries() == []
        assert not build_progress_snapshot("Python").topics
    migrate_data("", target, ["learning_projects"])
    with workspace_context(target):
        assert LearningProjectStore().get(project.id).project == project


@pytest.mark.asyncio
async def test_review_unwraps_fenced_json_and_rejects_malicious_output_linearly(monkeypatch):
    import time

    state = await planner.plan_project(
        ProjectRequest(prompt="Attention", example=True, use_progress=False)
    )
    state.project.example = False
    step = state.project.milestones[0]
    submission = Submission(
        revision=1,
        work="actual work with evidence",
        answer=state.answer_keys[step.id],
    )

    async def valid_fenced(*_):
        return '```json\n{"passed": true, "quote": "actual work", "feedback": "Good."}\n```'

    monkeypatch.setattr("deeptutor.services.learning_projects.review.ask_model", valid_fenced)
    attempt = await assess(state, step.id, submission)
    assert attempt.passed is True and attempt.feedback == "Good."

    for payload in [
        "```" + " " * 50000 + "x",
        "```" + " " * 50000 + "```",
        json.dumps({"passed": True, "quote": "INJECTED", "feedback": "ok"}),
        json.dumps({"passed": "true", "quote": "actual work", "feedback": "ok"}),
        json.dumps({"passed": True, "quote": "actual work", "feedback": "ok", "extra": 1}),
    ]:

        async def bad(*_, _payload=payload):
            return _payload

        monkeypatch.setattr("deeptutor.services.learning_projects.review.ask_model", bad)
        started = time.monotonic()
        with pytest.raises(planner.ModelUnavailable):
            await assess(state, step.id, submission)
        assert time.monotonic() - started < 1.0

"""End-to-end HTTP contract of Projects, including model and revision failures."""

from __future__ import annotations

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import learning_projects as routes
from deeptutor.services.learning_projects import planner, review
from deeptutor.services.learning_projects.models import ProgressSnapshot
from deeptutor.services.learning_projects.store import LearningProjectStore

API = "/api/learning-projects"


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = tmp_path / "工作区 with spaces" / "学习项目"
    monkeypatch.setattr(routes, "LearningProjectStore", lambda: LearningProjectStore(root))
    monkeypatch.setattr(planner, "build_progress_snapshot", lambda _: ProgressSnapshot())
    app = FastAPI()
    app.include_router(routes.router, prefix=API)
    with TestClient(app) as test_client:
        yield test_client


def _create(client):
    response = client.post(API, json={"prompt": "Python、英语、高数和深度学习", "example": True})
    assert response.status_code == 201, response.text
    return response.json()


def _submit(client, project, work, answer, index=0):
    step = project["milestones"][index]
    return client.post(
        f"{API}/{project['id']}/milestones/{step['id']}/submit",
        json={"answer": answer, "work": work, "revision": project["revision"]},
    )


def test_offline_example_checks_results_and_transfer_before_awarding_credit(client):
    project = _create(client)
    url = f"{API}/{project['id']}"
    assert "answer_keys" not in project
    assert "correct" not in project["milestones"][0]
    summary = client.get(API).json()[0]
    assert summary["completed"] == 0 and summary["total"] == 4
    assert not {"prompt", "snapshot", "attempts"} & summary.keys()
    assert client.patch(url, json={"revision": 1, "status": "done"}).status_code == 422
    assert _submit(client, project, " ", "4").status_code == 422
    assert _submit(client, project, "scale normalize", "42").status_code == 422
    assert _submit(client, project, "0.5 0.25 -0.25", "0.16", 1).status_code == 409
    for work, answer in [("done", "4"), ("scale normalize", "8")]:
        project = _submit(client, project, work, answer).json()
        assert project["attempts"][-1]["passed"] is False
        assert client.get(API).json()[0]["completed"] == 0
    for index, (work, answer) in enumerate(
        [
            ("Scale Normalize", "4"),
            ("0.5，0.25，-0.25", "0.16"),
            ("0.25 0.75 5", "6"),
            ("4.00 4 5", "保持不变"),
        ]
    ):
        old = project
        response = _submit(client, project, work, answer, index)
        assert response.status_code == 200, response.text
        project = response.json()
        assert project["attempts"][-1]["passed"] is True
        assert _submit(client, old, work, answer, index).status_code == 409
        assert _submit(client, project, work, answer, index).status_code == 409
        assert client.get(API).json()[0]["completed"] == index + 1
    assert client.get(url).json() == project
    assert len(project["attempts"]) == 6
    assert client.post(url + "/replan", json={"revision": project["revision"]}).status_code == 409


def test_archive_restore_replan_and_stale_revisions(client):
    initial = _create(client)
    project = _submit(client, initial, "scale normalize", "4").json()
    url = f"{API}/{project['id']}"
    assert client.post(url + "/replan", json={"revision": 1}).status_code == 409
    updated = client.post(url + "/replan", json={"revision": 2, "use_progress": False}).json()
    assert updated["created_at"] == initial["created_at"]
    assert updated["attempts"] == project["attempts"]
    assert updated["milestones"][0] == project["milestones"][0]
    assert updated["milestones"][1]["id"] != project["milestones"][1]["id"]
    assert updated["revision"] == 3
    assert client.patch(url, json={"revision": 2, "archived": True}).status_code == 409
    archived = client.patch(url, json={"revision": 3, "archived": True}).json()
    assert client.get(API).json() == []
    assert client.get(API, params={"archived": True}).json()[0]["id"] == initial["id"]
    assert _submit(client, archived, "0.5 0.25 -0.25", "0.16", 1).status_code == 409
    assert client.post(url + "/replan", json={"revision": 4}).status_code == 409
    assert client.patch(url, json={"revision": 4, "archived": False}).status_code == 200
    assert client.get(API).json()[0]["completed"] == 1


def test_input_validation_and_missing_resources(client):
    for prompt in ["", " \n ", "a" * 4001]:
        assert client.post(API, json={"prompt": prompt}).status_code == 422
    assert client.get(API + "/abc").status_code == 422
    assert client.get(API + "/" + "9" * 32).status_code == 404
    assert client.post(API, json={"prompt": "project", "completed": 9}).status_code == 422
    assert client.get(API).json() == []


@pytest.mark.parametrize(
    "error, status",
    [
        (planner.InvalidPlan, 422),
        (planner.ModelUnavailable, 503),
        (PermissionError, 403),
    ],
)
def test_failed_generation_writes_nothing_and_does_not_disclose_errors(
    client, monkeypatch, error, status
):
    async def fail(*args, **kwargs):
        raise error("private detail")

    monkeypatch.setattr(planner, "ask_model", fail)
    response = client.post(API, json={"prompt": "Geography and statistics"})
    assert response.status_code == status
    assert "private detail" not in response.text
    assert client.get(API).json() == []


def test_rubric_requires_a_verbatim_quote_and_strict_verdict(client, monkeypatch):
    from deeptutor.services.learning_projects.example import attention_example
    from deeptutor.services.learning_projects.models import ProjectRequest

    async def generate(request: ProjectRequest):
        snapshot = ProgressSnapshot()
        draft, checks = attention_example(snapshot, "test", None)
        return planner._assemble(request, draft, checks, snapshot, None, "")

    monkeypatch.setattr(routes, "plan_project", generate)
    project = client.post(API, json={"prompt": "English and attention"}).json()
    work = "Scale then normalize the scores."
    verdict = {"passed": True, "feedback": "Good reasoning.", "quote": "wrong quote"}

    async def judge(instruction, data, schema):
        assert data["work"] == work
        assert "choices" not in data["assignment"]
        return json.dumps(verdict)

    monkeypatch.setattr(review, "ask_model", judge)
    assert _submit(client, project, work, "4").status_code == 503
    verdict.update(quote="Scale then normalize", passed="false")
    assert _submit(client, project, work, "4").status_code == 503
    assert client.get(f"{API}/{project['id']}").json()["attempts"] == []
    verdict.update(passed=False, feedback="Show the scaling factor.")
    result = _submit(client, project, work, "4").json()
    assert result["attempts"][0]["passed"] is False
    verdict.update(passed=True, feedback="Correct scaling.")
    assert _submit(client, result, work, "4").json()["attempts"][1]["passed"] is True
    assert client.get(API).json()[0]["completed"] == 1

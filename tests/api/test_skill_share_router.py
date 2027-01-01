"""The share routes: what the page gets, and who may use them."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import skills
from deeptutor.services.feedback.account import FeedbackAccount
from deeptutor.services.skill.service import SkillService

CARD = {"name": "Quiz", "summary": "A quiz.", "category": "academics", "license": "MIT"}


@pytest.fixture
def client(tmp_path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("DEEPTUTOR_FEEDBACK_GITHUB_CLIENT_ID", "Iv1.test")
    service = SkillService(root=tmp_path / "library", builtin_root=None)
    service.create("note-quiz", "Turn notes into a quiz.", "# Quiz")
    monkeypatch.setattr(skills, "get_skill_service", lambda: service)
    monkeypatch.setattr(skills, "get_feedback_account", lambda: FeedbackAccount(tmp_path / "me"))
    app = FastAPI()
    app.include_router(skills.router, prefix="/api/skills")
    return TestClient(app)


def test_the_review_needs_no_connection(client: TestClient) -> None:
    review = client.get("/api/skills/note-quiz/share")
    assert review.status_code == 200
    assert review.json()["files"] == ["SKILL.md"]
    assert client.get("/api/skills/missing/share").status_code == 404
    assert client.get("/api/skills/Bad_Name/share").status_code == 400


def test_sharing_needs_a_connected_account(client: TestClient) -> None:
    refused = client.post("/api/skills/note-quiz/share", json=CARD)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error_code"] == "github_reconnect"
    assert client.post("/api/skills/note-quiz/share", json={**CARD, "name": ""}).status_code == 422


@pytest.mark.parametrize("path", ["/api/skills/x/share", "/api/skills/x/share/suggest"])
def test_a_learning_account_has_no_way_in(path: str) -> None:
    from deeptutor.api.routers.auth import _learning_surface_for_path

    assert _learning_surface_for_path(path, "POST", route_path=None) not in {
        "books",
        "chat",
        "reading",
        "learning",
    }

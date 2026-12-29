"""The feedback routes: what the page gets."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import feedback
from deeptutor.services.feedback import FiledIssue
from deeptutor.services.feedback.account import FeedbackAccount, FeedbackError


@pytest.fixture
def client(tmp_path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("DEEPTUTOR_FEEDBACK_GITHUB_CLIENT_ID", "Iv1.test")
    monkeypatch.setattr(feedback, "get_feedback_account", lambda: FeedbackAccount(tmp_path))
    app = FastAPI()
    app.include_router(feedback.router, prefix="/api/feedback")
    return TestClient(app)


def test_status_is_never_cached(client: TestClient) -> None:
    response = client.get("/api/feedback/github")
    assert response.json()["state"] == "disconnected"
    assert response.headers["cache-control"] == "no-store"
    assert client.delete("/api/feedback/github").json()["state"] == "disconnected"


def test_preview_needs_no_connection(client: TestClient) -> None:
    response = client.post("/api/feedback/preview", json={"kind": "bug", "content": "It spins."})
    assert response.status_code == 200
    assert response.json()["title"] == "It spins"
    assert (
        client.post("/api/feedback/preview", json={"kind": "x", "content": "a"}).status_code == 422
    )
    assert (
        client.post("/api/feedback/preview", json={"kind": "bug", "content": ""}).status_code == 422
    )


def test_filing_answers_with_the_issue_or_an_explained_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = {"kind": "bug", "content": "It spins."}
    refused = client.post("/api/feedback/issues", json=draft)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error_code"] == "github_reconnect"

    async def filed(_draft, _account) -> FiledIssue:
        return FiledIssue(number=42, url="https://github.com/HKUDS/DeepTutor/issues/42")

    monkeypatch.setattr(feedback, "file_issue", filed)
    created = client.post("/api/feedback/issues", json=draft)
    assert (created.status_code, created.json()["number"]) == (201, 42)

    async def unconfirmed(_draft, _account) -> FiledIssue:
        raise FeedbackError("github_unconfirmed", "GitHub did not confirm the issue.")

    monkeypatch.setattr(feedback, "file_issue", unconfirmed)
    assert client.post("/api/feedback/issues", json=draft).status_code == 502

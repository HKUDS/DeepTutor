"""Public prerequisite check operations respect path and activity ownership."""

import asyncio
from unittest.mock import AsyncMock

from deeptutor.learning.models import (
    KnowledgePoint,
    LearningModule,
    LearningProgress,
    PendingQuestion,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.learning.tests.test_api_endpoints import app, client
from deeptutor.services.session import SQLiteSessionStore


def test_prerequisite_api_retries_conflicts_and_session_ownership(app, client, monkeypatch):  # noqa: F811 - imported pytest fixtures
    store = LearningStore(root=app.state.learning_root)
    store.save(
        LearningProgress(
            book_id="path",
            modules=[
                LearningModule(
                    id="m",
                    name="Module",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(
                            id="a", name="A", type="memory", module_id="m", prerequisite_ids=["b"]
                        ),
                        KnowledgePoint(id="b", name="B", type="memory", module_id="m"),
                    ],
                )
            ],
        )
    )
    store.bind_session("path", "first")
    store.bind_session("path", "second")
    store.bind_session("path", "review")
    store.bind_session("path", "missing")
    store.bind_session("path", "wrong-workspace")
    store.save(LearningProgress(book_id="other"))
    store.bind_session("other", "foreign")
    sessions = SQLiteSessionStore(app.state.learning_root / "sessions.db")
    other_workspace = SQLiteSessionStore(app.state.learning_root / "other-workspace.db")
    monkeypatch.setattr("deeptutor.services.session.get_session_store", lambda: sessions)

    async def create_sessions():
        for session_id, preferences in [
            ("first", {"mastery_session_mode": "study"}),
            ("second", {}),  # Older sessions default to Study.
            ("review", {"mastery_session_mode": "review"}),
            ("foreign", {"mastery_session_mode": "study"}),
        ]:
            await sessions.create_session(session_id=session_id)
            await sessions.update_session_preferences(session_id, preferences)
        await other_workspace.create_session(session_id="wrong-workspace")

    asyncio.run(create_sessions())
    before = store.load("path").version
    cancel = AsyncMock()
    monkeypatch.setattr("deeptutor.api.routers.mastery_path._cancel_active_learning_turn", cancel)
    prefix = "/api/mastery-paths/topics/path"
    candidates = client.get(f"{prefix}/prerequisite-candidates?origin_id=a")
    assert candidates.status_code == 200
    assert candidates.json()["candidates"][0]["reason"] == "unassessed"
    assert store.load("path").version == before

    data = {
        "action": "start",
        "request_id": "check1",
        "expected_revision": before,
        "origin_id": "a",
        "prerequisite_id": "b",
        "session_id": "first",
    }
    for session_id, status in [
        ("", 422),
        ("foreign", 404),
        ("missing", 404),
        ("wrong-workspace", 404),
        ("review", 409),
    ]:
        assert (
            client.post(
                f"{prefix}/prerequisite-check", json={**data, "session_id": session_id}
            ).status_code
            == status
        )
    assert (
        client.post(
            f"{prefix}/prerequisite-check",
            json={key: value for key, value in data.items() if key != "session_id"},
        ).status_code
        == 422
    )
    assert store.load("path").version == before
    store.acquire_path_lease("path", "first", "active-turn", bind_session=False)
    response = client.post(f"{prefix}/prerequisite-check", json=data)
    assert response.status_code == 409
    cancel.assert_not_awaited()
    assert store.get_path_lease("path").turn_id == "active-turn"
    store.release_path_lease("path", turn_id="active-turn")

    response = client.post(f"{prefix}/prerequisite-check", json=data)
    assert response.status_code == 200, response.text
    started = response.json()
    assert started["next"]["knowledge_point_id"] == "a"
    assert started["prerequisite_check"]["focus_id"] == "b"
    assert (
        client.post(f"{prefix}/prerequisite-check", json=data).json()["path_revision"]
        == started["path_revision"]
    )
    service = LearningService(store)
    service.register_question(
        "path",
        PendingQuestion(
            question_id="check-question", knowledge_point_id="b", expected_answer="yes"
        ),
        session_id="first",
        mastery_mode="study",
    )
    progress, _, _ = service.grade_interaction(
        "path", question_id="check-question", answer="yes", session_id="first", mastery_mode="study"
    )
    assert client.get(prefix).json()["prerequisite_check"]["latest_result"]["result"] == "correct"
    resume_data = {
        "action": "resume",
        "request_id": "resume",
        "expected_revision": progress.version,
        "check_id": started["prerequisite_check"]["check_id"],
        "session_id": "second",
    }
    assert (
        client.post(
            f"{prefix}/prerequisite-check", json={**resume_data, "session_id": "review"}
        ).status_code
        == 409
    )
    resumed = client.post(f"{prefix}/prerequisite-check", json=resume_data)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["prerequisite_check"]["check_session_id"] == "second"
    return_data = {
        "action": "return",
        "request_id": "return",
        "expected_revision": resumed.json()["path_revision"],
        "check_id": started["prerequisite_check"]["check_id"],
        "session_id": "second",
    }
    assert (
        client.post(
            f"{prefix}/prerequisite-check", json={**return_data, "session_id": ""}
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{prefix}/prerequisite-check", json={**return_data, "session_id": "review"}
        ).status_code
        == 409
    )
    returned = client.post(f"{prefix}/prerequisite-check", json=return_data)
    assert returned.status_code == 200, returned.text
    cancelled = client.post(
        f"{prefix}/prerequisite-check",
        json={
            **return_data,
            "action": "cancel",
            "request_id": "cancel",
            "expected_revision": returned.json()["path_revision"],
            "session_id": "review",
        },
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["prerequisite_check"] is None
    assert len(store.load("path").quiz_attempts) == 1
    cancel.assert_not_awaited()

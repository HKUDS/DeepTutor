"""Public prerequisite check operations respect path and activity ownership."""

from unittest.mock import AsyncMock

from deeptutor.learning.models import KnowledgePoint, LearningModule, LearningProgress
from deeptutor.learning.storage import LearningStore
from deeptutor.learning.tests.test_api_endpoints import app, client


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
    store.save(LearningProgress(book_id="other"))
    store.bind_session("other", "foreign")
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
    assert (
        client.post(
            f"{prefix}/prerequisite-check", json={**data, "session_id": "foreign"}
        ).status_code
        == 404
    )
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
    resumed = client.post(
        f"{prefix}/prerequisite-check",
        json={
            "action": "resume",
            "request_id": "resume",
            "expected_revision": started["path_revision"],
            "check_id": "check1",
            "session_id": "second",
        },
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["prerequisite_check"]["check_session_id"] == "second"
    cancel.assert_not_awaited()

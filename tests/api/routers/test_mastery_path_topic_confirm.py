"""The confirm route accepts a caller-authored route past the generation cap.

``POST /api/mastery-paths/topics`` passes ``objective_cap=None`` to
``materialize_modules`` (#2663): a confirm payload is caller-authored, so the
per-region waypoint limit that keeps model output navigable must not reject a
real curriculum on save. The learning-layer tests pin that argument; this one
pins the wiring, which a future edit could drop while every unit test stays
green.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import mastery_path
from deeptutor.services.path_service import PathService

TOPICS_URL = "/api/mastery-paths/topics"

#: Real curricula run ~24 waypoints per region (#2636); ten is enough to prove
#: the route is no longer clamped at the generation limit of seven.
WAYPOINTS = 10


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    PathService.reset_instance()
    app = FastAPI()
    app.include_router(mastery_path.router, prefix="/api/mastery-paths")
    with TestClient(app) as test_client:
        yield test_client
    PathService.reset_instance()


def test_confirm_topic_keeps_a_region_beyond_the_generation_cap(client: TestClient) -> None:
    points = [
        {"id": f"topic_m0_kp{index}", "name": f"Objective {index}", "type": "concept"}
        for index in range(WAYPOINTS)
    ]
    response = client.post(
        TOPICS_URL,
        json={
            "name": "Semester curriculum",
            "goal": "Cover the whole semester",
            "modules": [{"id": "topic_m0", "name": "Region topic_m0", "knowledge_points": points}],
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    modules = payload["map"]["modules"]
    assert len(modules) == 1
    assert payload["map"]["counts"]["total"] == WAYPOINTS
    assert [point["name"] for point in modules[0]["knowledge_points"]] == [
        f"Objective {index}" for index in range(WAYPOINTS)
    ]

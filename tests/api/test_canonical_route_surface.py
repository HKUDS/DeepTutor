from types import SimpleNamespace

import pytest

from deeptutor.api.main import app, health_live, health_ready
from tests.api.route_introspection import iter_effective_route_paths


def test_only_canonical_transport_and_resource_routes_are_registered() -> None:
    paths = set(iter_effective_route_paths(app))

    required = {
        "/api/books",
        "/api/documents",
        "/api/knowledge-bases",
        "/api/mastery-paths/topics",
        "/api/notebooks",
        "/api/personas",
        "/api/sessions",
        "/api/system/runtime",
        "/files/attachments/{session_id}/{attachment_id}/{filename:path}",
        "/files/outputs/{output_path:path}",
        "/ws",
        "/ws/books",
    }
    assert required <= paths

    retired_prefixes = (
        "/api/v1",
        "/api/attachments",
        "/api/book",
        "/api/chat",
        "/api/co_writer",
        "/api/knowledge",
        "/api/learning",
        "/api/notebook",
        "/api/outputs",
    )
    assert not {
        path
        for path in paths
        if any(path == prefix or path.startswith(prefix + "/") for prefix in retired_prefixes)
    }
    assert "/api/system/runtime-topology" not in paths


class _Coordinator:
    def __init__(self, healthy: bool) -> None:
        self.healthy = healthy

    async def health(self) -> bool:
        return self.healthy


@pytest.mark.asyncio
async def test_health_endpoints_distinguish_liveness_and_readiness() -> None:
    assert await health_live() == {"status": "alive"}
    state = SimpleNamespace(ready=False)
    request = SimpleNamespace(app=SimpleNamespace(state=state), headers={})

    not_started = await health_ready(request)
    assert not_started.status_code == 503

    state.ready = True
    state.application_container = SimpleNamespace(coordinator=_Coordinator(False))
    unavailable = await health_ready(request)
    assert unavailable.status_code == 503

    state.application_container.coordinator = _Coordinator(True)
    assert await health_ready(request) == {"status": "ready"}


@pytest.mark.asyncio
async def test_desktop_readiness_includes_identity_when_coordinator_is_unavailable(monkeypatch):
    from deeptutor.api import chatgpt_plan_origin

    monkeypatch.setattr(chatgpt_plan_origin, "desktop_ready_proof", lambda challenge: "fixture")
    state = SimpleNamespace(
        ready=True, application_container=SimpleNamespace(coordinator=_Coordinator(False))
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=state), headers={"x-deeptutor-ready-challenge": "fixture"}
    )
    response = await health_ready(request)
    assert response.status_code == 503
    assert response.headers["x-deeptutor-ready-proof"] == "fixture"

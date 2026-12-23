"""HTTP permissions for deployment-wide RAG settings and active models."""

import importlib
from types import SimpleNamespace

import pytest

from deeptutor.multi_user import learning_access
import deeptutor.services.config as config
from deeptutor.services.config.model_catalog import ModelCatalogService
from deeptutor.services.config.runtime_settings import RuntimeSettingsService

fastapi = pytest.importorskip("fastapi")
TestClient = pytest.importorskip("fastapi.testclient").TestClient


@pytest.fixture(
    params=[("anonymous", 401), ("user", 403), ("learner", 403), ("admin", 200), ("local", 200)],
    ids=["anonymous", "user", "learner", "admin", "local"],
)
def pipeline_client(request, monkeypatch):
    from deeptutor.api.routers.knowledge import router

    account, expected = request.param
    auth = importlib.import_module("deeptutor.api.routers.auth")
    monkeypatch.setattr(auth, "AUTH_ENABLED", account != "local")
    policy = {"allowed_surfaces": ["reading"]} if account == "learner" else None
    monkeypatch.setattr(learning_access, "current_learning_policy", lambda: policy)
    app = fastapi.FastAPI()
    app.include_router(
        router, prefix="/api", dependencies=[fastapi.Depends(auth.require_learning_surface)]
    )
    if account not in {"anonymous", "local"}:
        role = "admin" if account == "admin" else "user"
        app.dependency_overrides[auth.require_auth] = lambda: SimpleNamespace(role=role)
    with TestClient(app) as client:
        yield client, expected


@pytest.mark.parametrize(
    "engine, field, value",
    [
        ("lightrag", "top_k", 31),
        ("llamaindex", "top_k", 31),
        ("graphrag", "community_level", 4),
        ("pageindex", "api_key", "test-secret"),
        ("ima", "api_key", "test-secret"),
        ("lightrag-server", "api_key", "test-secret"),
    ],
)
def test_shared_pipeline_settings_require_admin(
    monkeypatch, tmp_path, pipeline_client, engine, field, value
):
    client, expected = pipeline_client
    service = RuntimeSettingsService(tmp_path, process_env={})
    monkeypatch.setattr(config, "get_runtime_settings_service", lambda: service)
    load = getattr(service, "load_" + engine.replace("-", "_"))
    before = load()
    url = f"/api/knowledge-bases/rag-pipelines/{engine}/config"
    response = client.put(url, json={field: value})
    assert response.status_code == expected
    if expected == 200:
        assert load()[field] == value
        if field == "api_key":
            assert value not in response.text
            read = client.get(url)
            assert read.status_code == 200
            assert value not in read.text
    else:
        assert load() == before


def test_shared_active_model_requires_admin(monkeypatch, tmp_path, pipeline_client):
    client, expected = pipeline_client
    catalog = ModelCatalogService(tmp_path / "model_catalog.json")
    monkeypatch.setattr(config, "get_model_catalog_service", lambda: catalog)
    models = [{"id": name, "model": name} for name in ("first", "second")]
    llm = {
        "profiles": [{"id": "profile", "models": models}],
        "active_profile_id": "profile",
        "active_model_id": "first",
    }
    catalog.save({"services": {"llm": llm}})
    response = client.put(
        "/api/knowledge-bases/rag-pipelines/active-model",
        json={"kind": "llm", "profile_id": "profile", "model_id": "second"},
    )
    assert response.status_code == expected
    active = catalog.load()["services"]["llm"]["active_model_id"]
    assert active == ("second" if expected == 200 else "first")

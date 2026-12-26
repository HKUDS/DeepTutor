"""API round-trip tests for GET/PUT /api/settings/chat-auto per-mode preferences."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.config.runtime_settings import RuntimeSettingsService


def _client(tmp_path, monkeypatch) -> TestClient:
    service = RuntimeSettingsService(settings_dir=tmp_path / "user" / "settings")
    monkeypatch.setattr(
        settings_router, "get_runtime_settings_service", lambda: service
    )
    monkeypatch.setattr(
        "deeptutor.services.config.runtime_settings.get_runtime_settings_service",
        lambda: service,
    )
    monkeypatch.setattr(
        "deeptutor.services.config.runtime_settings.load_system_settings",
        service.load_system,
    )
    app = FastAPI()
    app.include_router(settings_router.router, prefix="/api/settings")
    return TestClient(app)


def test_get_and_put_chat_auto_per_mode_preferences(tmp_path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)

    initial = client.get("/api/settings/chat-auto")
    assert initial.status_code == 200
    body = initial.json()
    assert body["settings"]["capability_routing_enabled"] is True
    assert body["settings"]["capability_routing_semantic_enabled"] is True
    assert body["settings"]["capability_routing_modes"]["deep_question"] == {
        "enabled": True,
        "require_confirm": False,
    }
    assert body["settings"]["capability_routing_modes"]["deep_research"] == {
        "enabled": True,
        "require_confirm": True,
    }
    modes_by_cap = {item["capability"]: item for item in body["modes"]}
    assert modes_by_cap["deep_solve"]["supports_background"] is False
    assert modes_by_cap["deep_question"]["supports_background"] is True
    assert modes_by_cap["audio_overview"]["prerequisite_hint"]

    updated = client.put(
        "/api/settings/chat-auto",
        json={
            "capability_routing_enabled": True,
            "capability_routing_modes": {
                "deep_question": {"enabled": False, "require_confirm": True},
                "deep_research": {"enabled": True, "require_confirm": False},
                "chat": {"enabled": False, "require_confirm": True},
                "mastery_path": {"enabled": True, "require_confirm": False},
            },
        },
    )
    assert updated.status_code == 200
    saved = updated.json()["settings"]
    assert saved["capability_routing_enabled"] is True
    assert saved["capability_routing_modes"]["deep_question"] == {
        "enabled": False,
        "require_confirm": True,
    }
    assert saved["capability_routing_modes"]["deep_research"] == {
        "enabled": True,
        "require_confirm": False,
    }
    assert "chat" not in saved["capability_routing_modes"]
    assert "mastery_path" not in saved["capability_routing_modes"]

    reloaded = client.get("/api/settings/chat-auto")
    assert reloaded.status_code == 200
    assert reloaded.json()["settings"]["capability_routing_modes"] == saved[
        "capability_routing_modes"
    ]

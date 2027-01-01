"""PUT /api/settings/mineru must preserve omitted fields (partial merge)."""

from __future__ import annotations

import pytest

from deeptutor.api.routers import settings as settings_router
from deeptutor.services.config.runtime_settings import RuntimeSettingsService


def _service(monkeypatch: pytest.MonkeyPatch, tmp_path) -> RuntimeSettingsService:
    service = RuntimeSettingsService(tmp_path / "settings", process_env={})
    monkeypatch.setattr(settings_router, "_require_settings_admin", lambda: None)
    monkeypatch.setattr(settings_router, "get_runtime_settings_service", lambda: service)
    return service


@pytest.mark.asyncio
async def test_partial_update_preserves_unspecified_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    service = _service(monkeypatch, tmp_path)
    service.save_mineru(
        {
            "mode": "cloud",
            "api_base_url": "https://mineru.example.com/api",
            "api_token": "keep-token",
            "local_cli_path": "/opt/mineru/bin/mineru",
            "model_download_source": "modelscope",
            "model_download_endpoint": "https://mirror.example.com",
            "model_version": "vlm",
            "language": "zh",
            "enable_formula": False,
            "enable_table": False,
            "is_ocr": True,
            "allow_local_model_download": True,
        }
    )

    response = await settings_router.update_mineru_settings(
        settings_router.MinerUSettingsUpdate(language="en")
    )
    saved = service.load_mineru()

    assert saved["language"] == "en"
    assert saved["mode"] == "cloud"
    assert saved["api_base_url"] == "https://mineru.example.com/api"
    assert saved["api_token"] == "keep-token"
    assert saved["local_cli_path"] == "/opt/mineru/bin/mineru"
    assert saved["model_download_source"] == "modelscope"
    assert saved["model_download_endpoint"] == "https://mirror.example.com"
    assert saved["model_version"] == "vlm"
    assert saved["enable_formula"] is False
    assert saved["enable_table"] is False
    assert saved["is_ocr"] is True
    assert saved["allow_local_model_download"] is True
    assert response["settings"]["mode"] == "cloud"
    assert response["api_token_set"] is True


@pytest.mark.asyncio
async def test_explicit_fields_still_override_including_false_and_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    service = _service(monkeypatch, tmp_path)
    service.save_mineru(
        {
            "mode": "cloud",
            "enable_formula": True,
            "api_token": "old-token",
        }
    )

    await settings_router.update_mineru_settings(
        settings_router.MinerUSettingsUpdate(
            mode="local",
            enable_formula=False,
            api_token="",
        )
    )
    saved = service.load_mineru()

    assert saved["mode"] == "local"
    assert saved["enable_formula"] is False
    assert saved["api_token"] == ""


@pytest.mark.asyncio
async def test_backend_only_update_uses_the_persisted_mode(monkeypatch, tmp_path) -> None:
    service = _service(monkeypatch, tmp_path)
    service.save_mineru({"mode": "cloud", "model_version": "pipeline"})

    await settings_router.update_mineru_settings(
        settings_router.MinerUSettingsUpdate(model_version="vlm")
    )
    assert service.load_mineru()["model_version"] == "vlm"

    with pytest.raises(settings_router.HTTPException) as error:
        await settings_router.update_mineru_settings(
            settings_router.MinerUSettingsUpdate(model_version="hybrid-engine")
        )
    assert error.value.status_code == 422
    assert service.load_mineru()["model_version"] == "vlm"

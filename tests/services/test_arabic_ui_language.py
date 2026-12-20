"""Arabic remains a persisted interface choice independently of reply language."""

from __future__ import annotations

import json

import pytest

from deeptutor.services.config.launch_settings import load_launch_settings
from deeptutor.services.settings import interface_settings


@pytest.mark.parametrize("alias", ["ar", "AR", " ar-SA ", "ar_EG", "Arabic", "العربية"])
def test_arabic_saved_preference_survives_service_and_launcher(monkeypatch, tmp_path, alias):
    settings_dir = tmp_path / "data" / "user" / "settings"
    settings_dir.mkdir(parents=True)
    settings_file = settings_dir / "interface.json"
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)
    for key in ("BACKEND_PORT", "FRONTEND_PORT", "UI_LANGUAGE", "LANGUAGE"):
        monkeypatch.delenv(key, raising=False)

    interface_settings.update_ui_settings({"language": alias, "response_language": "ja"})

    assert interface_settings.get_ui_language() == "ar"
    assert interface_settings.get_response_language() == "ja"
    assert load_launch_settings(tmp_path).language == "ar"
    assert json.loads(settings_file.read_text())["response_language"] == "ja"


def test_switching_back_from_arabic_keeps_reply_preference(monkeypatch, tmp_path):
    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)
    for language in ("ar", "en", "zh-tw", "ko", "ar"):
        interface_settings.update_ui_settings({"language": language, "response_language": "ar"})
        assert interface_settings.get_ui_language() == language
        assert interface_settings.get_response_language() == "ar"


@pytest.mark.asyncio
async def test_arabic_api_setting_roundtrip(monkeypatch, tmp_path):
    from deeptutor.api.routers import settings as router

    settings_file = tmp_path / "interface.json"
    monkeypatch.setattr(router, "_settings_file", lambda: settings_file)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: settings_file)
    for language in ("ar", "en", "zh", "ar"):
        result = await router.update_ui_settings(
            router.UISettingsUpdate(language=language, response_language="ja")
        )
        assert result["language"] == language
        assert (await router.get_ui_settings())["language"] == language
        assert interface_settings.get_ui_language() == language
        assert interface_settings.get_response_language() == "ja"
    assert router.LanguageUpdate(language="ar").language == "ar"

"""One backend locale contract for settings and process startup."""

from typing import get_args

import pytest

from deeptutor.core.interface_languages import (
    SUPPORTED_UI_LANGUAGES,
    UiLanguage,
    normalize_ui_language,
)
from deeptutor.services.config.launch_settings import _normalize_language as launch_language
from deeptutor.services.settings.interface_settings import _normalize_language, resolve_languages


@pytest.mark.parametrize("code", SUPPORTED_UI_LANGUAGES)
def test_registry_and_both_backend_normalizers_agree(code):
    assert code in get_args(UiLanguage)
    assert normalize_ui_language(code) == _normalize_language(code) == launch_language(code) == code


@pytest.mark.parametrize(
    "raw,expected",
    [
        (" ZH_TW ", "zh-tw"),
        ("zh-Hant", "zh-tw"),
        ("zh-Hant-TW", "zh-tw"),
        ("zh-HK", "zh-tw"),
        ("traditional chinese", "zh-tw"),
        ("繁體中文", "zh-tw"),
        ("zh-CN", "zh"),
        ("zh-Hans", "zh"),
        ("ko-KR", "ko"),
        (" AR ", "ar"),
        ("ar-SA", "ar"),
        ("ar_EG", "ar"),
        ("Arabic", "ar"),
        ("العربية", "ar"),
        ("korean", "ko"),
        ("한국어", "ko"),
        ("français", "fr"),
        ("deutsch", "de"),
        ("ua", "uk"),
        ("jp", "ja"),
    ],
)
def test_region_and_name_aliases_survive_startup(raw, expected):
    assert (
        normalize_ui_language(raw) == _normalize_language(raw) == launch_language(raw) == expected
    )


@pytest.mark.parametrize("raw", [None, 12, "", "xx", "unsupported"])
def test_callers_keep_distinct_fallback_policies(raw):
    assert launch_language(raw) is None
    assert _normalize_language(raw, "fr") == "fr"
    assert _normalize_language(raw, "unsupported") == "en"


@pytest.mark.parametrize("code", SUPPORTED_UI_LANGUAGES)
def test_legacy_migration_and_explicit_reply_preference_remain_separate(code):
    assert resolve_languages({"language": code}) == {"language": code, "response_language": code}
    assert resolve_languages({"language": code, "response_language": "ja"}) == {
        "language": code,
        "response_language": "ja",
    }


@pytest.mark.parametrize("code", ["es", "es-ES", "Spanish"])
def test_unshipped_interface_languages_are_not_activated(code):
    assert normalize_ui_language(code) is None
    assert launch_language(code) is None
    assert _normalize_language(code) == "en"


@pytest.mark.parametrize("code", ["es"])
def test_output_only_languages_remain_valid_reply_preferences(code):
    assert code not in SUPPORTED_UI_LANGUAGES
    assert resolve_languages({"language": "ko", "response_language": code}) == {
        "language": "ko",
        "response_language": code,
    }

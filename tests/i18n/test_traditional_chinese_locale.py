"""Traditional Chinese (zh-tw) is wired through every UI, CLI, desktop, and backend seam."""

from __future__ import annotations

from collections import Counter
import json
import pathlib
import re

import pytest

from deeptutor.api.routers.quiz_judge import (
    _JUDGE_SYSTEM_PROMPTS,
    SUPPORTED_JUDGE_LANGUAGES,
)
from deeptutor.book.export import _LABELS as EXPORT_LABELS
from deeptutor.book.export import _labels as resolve_export_labels
from deeptutor.book.language import _explicit_language
from deeptutor.book.overview_copy import _COPY as OVERVIEW_COPY
from deeptutor.book.overview_copy import REQUIRED_KEYS, overview_copy
from deeptutor.core.response_languages import SUPPORTED_RESPONSE_LANGUAGES
from deeptutor.runtime.banner import LABELS as BANNER_LABELS
from deeptutor.runtime.banner import _pick_language as _banner_language
from deeptutor.services.config.launch_settings import (
    _normalize_language as _launch_language,
)
from deeptutor.services.config.settings_spec import (
    _LANGUAGE_CHOICES,
    _RESPONSE_LANGUAGE_CHOICES,
)
from deeptutor.services.partners.runtime import _THINKING_NOTICES
from deeptutor.services.prompt.language import language_directive, language_label
from deeptutor.services.settings.interface_settings import (
    _normalize_language,
    _normalize_response_language,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
WEB = REPO_ROOT / "web"
DESKTOP = REPO_ROOT / "apps" / "desktop"


def _catalog(locale: str, namespace: str = "app") -> dict[str, str]:
    return json.loads((WEB / f"locales/{locale}/{namespace}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "raw",
    [
        "zh-tw",
        "ZH-TW",
        " zh_tw ",
        "zh-Hant",
        "zh-Hant-TW",
        "zh-HK",
        "zh-MO",
        "traditional chinese",
        "Traditional Chinese",
        "繁體中文",
    ],
)
def test_normalizers_preserve_traditional_chinese(raw: str) -> None:
    assert _normalize_language(raw) == "zh-tw"
    assert _launch_language(raw) == "zh-tw"


@pytest.mark.parametrize("raw", ["zh-tw", "zh-TW", "zh_TW", "zh-Hant", "Traditional Chinese"])
def test_reply_language_accepts_traditional_chinese(raw: str) -> None:
    assert _normalize_response_language(raw) == "zh-tw"


def test_traditional_chinese_is_supported_in_settings_and_prompts() -> None:
    assert "zh-tw" in SUPPORTED_RESPONSE_LANGUAGES
    assert ("zh-tw", "繁體中文") in {(code, label) for code, label, _ in _LANGUAGE_CHOICES}
    assert ("zh-tw", "繁體中文") in {(code, label) for code, label, _ in _RESPONSE_LANGUAGE_CHOICES}
    assert language_label("zh-tw") == "繁體中文"
    assert "繁體中文" in language_directive("zh-tw")
    assert "zh-tw" in _THINKING_NOTICES


def test_judge_speaks_traditional_chinese() -> None:
    assert SUPPORTED_JUDGE_LANGUAGES == frozenset(_JUDGE_SYSTEM_PROMPTS)
    assert "zh-tw" in SUPPORTED_JUDGE_LANGUAGES
    assert "繁體中文" in _JUDGE_SYSTEM_PROMPTS["zh-tw"]


@pytest.mark.parametrize(
    "intent",
    [
        "請用繁體中文寫一本關於微積分的書",
        "用繁体中文写一本光学教材",
        "Write a book on optics in Traditional Chinese",
    ],
)
def test_book_honours_explicit_traditional_chinese_request(intent: str) -> None:
    assert _explicit_language(intent) == "zh-tw"


def test_book_overview_and_export_copy_support_traditional_chinese() -> None:
    assert REQUIRED_KEYS <= set(OVERVIEW_COPY["zh-tw"])
    assert overview_copy("zh-tw") is OVERVIEW_COPY["zh-tw"]
    assert overview_copy("zh-Hant-TW") is OVERVIEW_COPY["zh-tw"]
    assert set(EXPORT_LABELS["zh-tw"]) == set(EXPORT_LABELS["en"])
    assert resolve_export_labels("zh-tw") is EXPORT_LABELS["zh-tw"]
    assert resolve_export_labels("zh_TW") is EXPORT_LABELS["zh-tw"]


@pytest.mark.parametrize("raw", ["zh-tw", "zh-TW", "zh_TW", "zh-Hant", "zh-HK", "繁體中文"])
def test_cli_banner_supports_traditional_chinese(raw: str) -> None:
    assert _banner_language(raw) == "zh-tw"
    assert set(BANNER_LABELS["zh-tw"]) == set(BANNER_LABELS["en"])
    pattern = re.compile(r"\{[^{}]*\}")
    for key, english in BANNER_LABELS["en"].items():
        assert Counter(pattern.findall(BANNER_LABELS["zh-tw"][key])) == Counter(
            pattern.findall(english)
        ), key


@pytest.mark.parametrize("raw", ["zh-tw", "zh-TW", "zh_TW", "zh-Hant", "zh-HK", "繁體中文"])
def test_backend_messages_select_traditional_chinese(raw: str) -> None:
    from deeptutor.services.i18n import _MESSAGES, _parse_language, t

    assert _parse_language(raw) == "zh-tw"
    assert t("api.partner_already_exists", language=raw, name="Ada") == "夥伴 'Ada' 已存在"
    assert set(_MESSAGES["zh-tw"]) == set(_MESSAGES["en"])
    pattern = re.compile(r"\{[^{}]*\}")
    for key, english in _MESSAGES["en"].items():
        assert Counter(pattern.findall(_MESSAGES["zh-tw"][key])) == Counter(
            pattern.findall(english)
        ), key


def test_web_traditional_chinese_catalog_and_taiwan_terminology() -> None:
    en, zh_tw = _catalog("en"), _catalog("zh-tw")
    assert set(en) == set(zh_tw)
    pattern = re.compile(r"\{\{[^}]+\}\}")
    mismatches = [
        key
        for key in en
        if Counter(pattern.findall(en[key])) != Counter(pattern.findall(zh_tw[key]))
    ]
    assert mismatches == []

    # Guard against common OpenCC s2twp artifacts and mainland variants.
    joined = "\n".join(zh_tw.values()) + "\n" + "\n".join(_catalog("zh-tw", "common").values())
    for disallowed in (
        "許可權",
        "賬號",
        "賬戶",
        "回撥",
        "自定義",
        "閘道器",
        "例項",
        "只讀",
        "憑據",
    ):
        assert disallowed not in joined, f"Unexpected OpenCC/mainland term remaining: {disallowed}"


def test_every_locale_can_name_traditional_chinese() -> None:
    for path in (WEB / "locales").glob("*/app.json"):
        assert _catalog(path.parent.name)["language.chinese_traditional"] == "繁體中文"


def test_frontend_and_desktop_register_traditional_chinese() -> None:
    languages = (WEB / "i18n/languages.ts").read_text(encoding="utf-8")
    assert '{ code: "zh-tw", labelKey: "language.chinese_traditional" }' in languages
    init = (WEB / "i18n/init.ts").read_text(encoding="utf-8")
    assert "@/locales/zh-tw/app.json" in init
    datetime = (WEB / "lib/datetime.ts").read_text(encoding="utf-8")
    assert '"zh-TW"' in datetime
    desktop_i18n = (DESKTOP / "src/i18n.mjs").read_text(encoding="utf-8")
    assert "'zh-tw': zhTw" in desktop_i18n
    desktop_main = (DESKTOP / "src/main.mjs").read_text(encoding="utf-8")
    assert "{ code: 'zh-tw', label: '繁體中文' }" in desktop_main

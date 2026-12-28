"""Russian is a first-class interface language across every seam a locale passes through."""

from __future__ import annotations

import json
import pathlib
import re

import pytest

from deeptutor.api.routers.quiz_judge import _JUDGE_SYSTEM_PROMPTS, SUPPORTED_JUDGE_LANGUAGES
from deeptutor.book.export import _labels
from deeptutor.book.overview_copy import overview_copy
from deeptutor.core.interface_languages import SUPPORTED_UI_LANGUAGES, normalize_ui_language
from deeptutor.runtime.banner import LABELS, labels_for
from deeptutor.services.config.settings_spec import _LANGUAGE_CHOICES
from deeptutor.services.i18n import _MESSAGES, t
from deeptutor.services.settings.interface_settings import _normalize_language

WEB = pathlib.Path(__file__).resolve().parents[2] / "web"
PLACEHOLDER_RE = re.compile(r"\{\{[^}]+\}\}")


def _catalog(locale: str) -> dict[str, str]:
    return json.loads((WEB / f"locales/{locale}/app.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("raw", ["ru", "RU", " ru ", "ru-RU", "ru_RU", "russian", "Русский"])
def test_normalizers_accept_russian_spellings(raw: str) -> None:
    assert _normalize_language(raw) == "ru"
    assert normalize_ui_language(raw) == "ru"


def test_settings_offers_russian() -> None:
    assert "ru" in SUPPORTED_UI_LANGUAGES
    assert "ru" in {code for code, _label, _desc in _LANGUAGE_CHOICES}


def test_backend_messages_and_banner_are_fully_translated() -> None:
    assert set(_MESSAGES["ru"]) == set(_MESSAGES["en"])
    assert (
        t("api.partner_not_running", language="ru-RU") == _MESSAGES["ru"]["api.partner_not_running"]
    )
    assert set(LABELS["ru"]) == set(LABELS["en"])
    assert labels_for("ru") is LABELS["ru"]


def test_judge_book_overview_and_export_speak_russian() -> None:
    assert "ru" in SUPPORTED_JUDGE_LANGUAGES
    assert "на русском" in _JUDGE_SYSTEM_PROMPTS["ru"]
    assert set(overview_copy("ru")) == set(overview_copy("en"))
    assert overview_copy("ru") is not overview_copy("en")
    assert set(_labels("ru")) == set(_labels("en"))
    assert _labels("ru") is not _labels("en")


def test_web_catalog_covers_english_with_russian_plurals() -> None:
    en, ru = _catalog("en"), _catalog("ru")
    assert set(en) <= set(ru)
    extra = set(ru) - set(en)
    assert extra and all(key.endswith(("_few", "_many")) for key in extra)
    for key in extra:
        base = key.rsplit("_", 1)[0]
        assert {f"{base}_one", f"{base}_few", f"{base}_many", f"{base}_other"} <= set(ru)


def test_web_catalog_keeps_interpolation_placeholders() -> None:
    en, ru = _catalog("en"), _catalog("ru")
    mismatches = [
        key
        for key in set(en) & set(ru)
        if set(PLACEHOLDER_RE.findall(en[key])) != set(PLACEHOLDER_RE.findall(ru[key]))
    ]
    assert mismatches == []


def test_web_catalog_uses_formal_address_and_glossary() -> None:
    ru = _catalog("ru")
    assert ru["language.russian"] == "Русский"
    assert ru["Knowledge Base"] == "База знаний"
    informal = re.compile(
        r"(?<![А-Яа-яЁё])(ты|тебя|тебе|твой|твоя|твои|твоё|тобой)(?![А-Яа-яЁё])", re.IGNORECASE
    )
    # Interface copy addresses the user as «вы»; only partner-to-partner speech may say «ты».
    peer_speech = {"Here is the point I just made: “{{excerpt}}”. What is your take on it?"}
    assert [k for k, v in ru.items() if informal.search(v) and k not in peer_speech] == []


def test_every_web_catalog_names_russian() -> None:
    for catalog in sorted((WEB / "locales").glob("*/app.json")):
        assert json.loads(catalog.read_text(encoding="utf-8"))["language.russian"] == "Русский", (
            catalog
        )
    languages = (WEB / "i18n/languages.ts").read_text(encoding="utf-8")
    assert '{ code: "ru", labelKey: "language.russian" }' in languages

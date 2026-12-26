"""Spanish interface locale integration tests."""

from __future__ import annotations

from collections import Counter
import json
import pathlib
import re
import string

import pytest

from deeptutor.api.routers.quiz_judge import (
    SUPPORTED_JUDGE_LANGUAGES,
    _build_judge_user_prompt,
)
from deeptutor.book.export import _LABELS as _BOOK_EXPORT_LABELS
from deeptutor.book.export import _labels as _book_export_labels
from deeptutor.book.overview_copy import _COPY as _BOOK_OVERVIEW_COPY
from deeptutor.book.overview_copy import missing_languages, overview_copy
from deeptutor.i18n.metadata_i18n import _CAPABILITY_DESCRIPTIONS, _TOOL_DESCRIPTIONS
from deeptutor.runtime.banner import LABELS as _BANNER_LABELS
from deeptutor.runtime.banner import _pick_language as _pick_banner_language
from deeptutor.services.config.launch_settings import _normalize_language as _launch_language
from deeptutor.services.config.settings_spec import _LANGUAGE_CHOICES
from deeptutor.services.i18n import _parse_language as _parse_backend_language
from deeptutor.services.i18n import t as backend_t
from deeptutor.services.settings.interface_settings import _normalize_language

ROOT = pathlib.Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
DESKTOP = ROOT / "apps" / "desktop"


def _catalog(locale: str) -> dict[str, str]:
    return json.loads((WEB / f"locales/{locale}/app.json").read_text(encoding="utf-8"))


def _format_fields(text: str) -> set[str]:
    return {
        field_name
        for _, field_name, _, _ in string.Formatter().parse(text)
        if field_name is not None
    }


@pytest.mark.parametrize(
    "raw",
    ["es", "ES", " es ", "es-ES", "es_ES", "spanish", "español", "espanol"],
)
def test_normalizer_accepts_spanish_spellings(raw: str) -> None:
    assert _normalize_language(raw) == "es"
    assert _launch_language(raw) == "es"
    assert _pick_banner_language(raw) == "es"
    assert _parse_backend_language(raw) == "es"


def test_settings_offers_spanish() -> None:
    assert ("es", "Español") in {(code, label) for code, label, _ in _LANGUAGE_CHOICES}


def test_web_locale_covers_every_english_key() -> None:
    en, es = _catalog("en"), _catalog("es")
    assert set(en) <= set(es)
    assert all(key.endswith("_many") for key in set(es) - set(en))


def test_web_locale_keeps_interpolation_placeholders() -> None:
    en, es = _catalog("en"), _catalog("es")
    pattern = re.compile(r"\{\{[^}]+\}\}")
    mismatches = [
        key for key in en if Counter(pattern.findall(en[key])) != Counter(pattern.findall(es[key]))
    ]
    assert mismatches == []


def test_every_locale_can_name_spanish() -> None:
    for path in (WEB / "locales").glob("*/app.json"):
        assert _catalog(path.parent.name)["language.spanish"]


def test_frontend_registers_spanish() -> None:
    languages = (WEB / "i18n/languages.ts").read_text(encoding="utf-8")
    assert '{ code: "es", labelKey: "language.spanish" }' in languages
    assert 'code === "spanish"' in languages

    init = (WEB / "i18n/init.ts").read_text(encoding="utf-8")
    assert "@/locales/es/app.json" in init

    desktop_main = (DESKTOP / "src/main.mjs").read_text(encoding="utf-8")
    assert "{ code: 'es', label: 'Español' }" in desktop_main


def test_cli_banner_covers_spanish_with_matching_placeholders() -> None:
    en, es = _BANNER_LABELS["en"], _BANNER_LABELS["es"]
    assert es.keys() == en.keys()
    for key, source in en.items():
        assert _format_fields(es[key]) == _format_fields(source), key


def test_book_overview_and_export_support_spanish() -> None:
    assert overview_copy("es") is _BOOK_OVERVIEW_COPY["es"]
    assert overview_copy("es-ES") is _BOOK_OVERVIEW_COPY["es"]
    assert "es" not in missing_languages(["es"])

    en, es = _BOOK_EXPORT_LABELS["en"], _BOOK_EXPORT_LABELS["es"]
    assert _book_export_labels("es") is es
    assert _book_export_labels("es-ES") is es
    assert es.keys() == en.keys()
    for key, source in en.items():
        assert _format_fields(es[key]) == _format_fields(source), key


def test_quiz_judge_and_metadata_support_spanish() -> None:
    assert "es" in SUPPORTED_JUDGE_LANGUAGES
    prompt = _build_judge_user_prompt(
        language="es",
        question="¿Cuánto es 2 + 2?",
        question_type="short_answer",
        options=None,
        correct_answer="4",
        explanation="Suma básica.",
        user_answer="4",
        has_image=False,
    )
    assert "Respuesta del estudiante:" in prompt
    assert backend_t("api.partner_not_found", language="es") == "No se ha encontrado el compañero"
    for name, values in _CAPABILITY_DESCRIPTIONS.items():
        assert values.get("es"), f"capability {name} missing es description"
    for name, values in _TOOL_DESCRIPTIONS.items():
        assert values.get("es"), f"tool {name} missing es description"

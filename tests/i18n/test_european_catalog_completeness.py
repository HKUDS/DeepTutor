"""Completeness and regression checks for European web locale catalogs.

Guards the eight European first-class locales (``de``, ``pl``, ``uk``, ``fr``,
``it``, ``hu``, ``tr``, ``ru``) against missing keys, stale non-plural entries,
missing CLDR plural forms, placeholder multiplicity drift, and recent English
copy left verbatim in localized catalogs.
"""

from __future__ import annotations

from collections import Counter
import json
import pathlib
import re

import pytest

WEB = pathlib.Path(__file__).resolve().parents[2] / "web"
LOCALES_DIR = WEB / "locales"
PLACEHOLDER_RE = re.compile(r"\{\{[^}]+\}\}")
PLURAL_SUFFIX_RE = re.compile(r"_(zero|one|two|few|many|other)$")

EUROPEAN_LOCALES = ("de", "pl", "uk", "fr", "it", "hu", "tr", "ru")
LOCALES_WITH_COMMON = ("de", "fr", "it", "tr")

EXTRA_PLURAL_SUFFIXES: dict[str, tuple[str, ...]] = {
    "de": (),
    "hu": (),
    "tr": (),
    "fr": ("many",),
    "it": ("many",),
    "pl": ("few", "many"),
    "uk": ("few", "many"),
    "ru": ("few", "many"),
}

SHARED_RECENT_KEYS = (
    "Docling enrichments",
    "Recognize formulas",
    "Classify pictures",
    "Describe pictures with Docling",
    "Proposed book edits",
    "Book edit",
    "Apply reviewed edit",
    "Undo book edit",
    "Edit book structure",
    "Rename chapter",
    "Add section",
    "Learning objective",
    "Preview edit",
    "Edit failed",
    "Conversation IDs (optional)",
)

DE_PL_UK_RECENT_KEYS = (
    "navigation.categories",
    "navigation.createLearning",
    "Ask Dito",
    "Conversation notes",
    "Output files",
    "Clean render files",
    "Learning text",
    "Learning text size",
    "Learning line spacing",
    "Reset learning text",
)


def _load(locale: str, filename: str = "app.json") -> dict[str, str]:
    return json.loads((LOCALES_DIR / locale / filename).read_text(encoding="utf-8"))


def _placeholders(text: str) -> Counter[str]:
    return Counter(PLACEHOLDER_RE.findall(text))


def _plural_bases(english: dict[str, str]) -> list[str]:
    bases = set()
    for key in english:
        match = re.match(r"^(.*)_(one|other)$", key)
        if match:
            bases.add(match.group(1))
    return sorted(bases)


@pytest.mark.parametrize("locale", EUROPEAN_LOCALES)
def test_european_catalogs_cover_english_without_stale_keys(locale: str) -> None:
    en = _load("en")
    localized = _load(locale)

    assert set(en) <= set(localized)

    allowed_suffixes = tuple(f"_{suffix}" for suffix in EXTRA_PLURAL_SUFFIXES[locale])
    extras = set(localized) - set(en)
    if not allowed_suffixes:
        assert extras == set()
    else:
        unexpected = sorted(key for key in extras if not key.endswith(allowed_suffixes))
        assert unexpected == []


@pytest.mark.parametrize("locale", EUROPEAN_LOCALES)
def test_european_catalogs_include_required_plural_forms(locale: str) -> None:
    en = _load("en")
    localized = _load(locale)
    missing = [
        f"{base}_{suffix}"
        for base in _plural_bases(en)
        for suffix in EXTRA_PLURAL_SUFFIXES[locale]
        if f"{base}_{suffix}" not in localized
    ]
    assert missing == []


@pytest.mark.parametrize("locale", EUROPEAN_LOCALES)
def test_european_catalogs_preserve_placeholder_multiplicity(locale: str) -> None:
    en = _load("en")
    localized = _load(locale)
    mismatches = [key for key in en if _placeholders(en[key]) != _placeholders(localized[key])]
    assert mismatches == []

    plural_mismatches = []
    for key, value in localized.items():
        if key in en or not PLURAL_SUFFIX_RE.search(key):
            continue
        other_key = PLURAL_SUFFIX_RE.sub("_other", key)
        if other_key in en and _placeholders(en[other_key]) != _placeholders(value):
            plural_mismatches.append(key)
    assert plural_mismatches == []


@pytest.mark.parametrize("locale", LOCALES_WITH_COMMON)
def test_european_common_catalogs_match_english_keys_and_placeholders(locale: str) -> None:
    en = _load("en", "common.json")
    localized = _load(locale, "common.json")
    assert set(localized) == set(en)
    mismatches = [key for key in en if _placeholders(en[key]) != _placeholders(localized[key])]
    assert mismatches == []


@pytest.mark.parametrize("locale", EUROPEAN_LOCALES)
def test_shared_recent_features_are_translated(locale: str) -> None:
    en = _load("en")
    localized = _load(locale)
    untranslated = [key for key in SHARED_RECENT_KEYS if localized[key] == en[key]]
    assert untranslated == []


@pytest.mark.parametrize("locale", ("de", "pl", "uk"))
def test_de_pl_uk_backfilled_feature_groups_are_translated(locale: str) -> None:
    en = _load("en")
    localized = _load(locale)
    untranslated = [key for key in DE_PL_UK_RECENT_KEYS if localized[key] == en[key]]
    assert untranslated == []


def test_targeted_locale_fixes_stay_translated() -> None:
    fr = _load("fr")
    assert fr["Comment"] == "Commentaire"

    it = _load("it")
    en = _load("en")
    for key in (
        "Start with a probe and test out if you already know it",
        "Learn this knowledge point before checking understanding",
        "Practice until you reliably clear the mastery gate",
    ):
        assert it[key] != en[key]

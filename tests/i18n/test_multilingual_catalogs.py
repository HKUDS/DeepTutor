"""Catalog preparation for zh-tw and missing zh/ja/vi translations.

Picker/loader/desktop registration is owned by the frontend integration PR.
These tests intentionally validate the catalogs independently of registration.
"""

from collections import Counter
import json
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[2] / "web" / "locales"
PLACEHOLDERS = re.compile(r"\{\{[^}]+\}\}")


def catalog(locale, namespace="app"):
    return json.loads((ROOT / locale / f"{namespace}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("locale", ["zh", "ja", "vi", "zh-tw"])
def test_app_catalog_keeps_every_english_key_and_placeholder(locale):
    source, translated = catalog("en"), catalog(locale)
    assert source.keys() <= translated.keys()
    for key, value in source.items():
        # Legacy English plural suffix; Chinese has no corresponding suffix.
        if key == "s" and locale in {"zh", "zh-tw"}:
            assert translated[key] == ""
        else:
            assert isinstance(translated[key], str) and translated[key].strip(), key
        assert Counter(PLACEHOLDERS.findall(value)) == Counter(
            PLACEHOLDERS.findall(translated[key])
        ), key


@pytest.mark.parametrize("namespace", ["app", "common"])
def test_traditional_catalog_mirrors_source_without_translating_keys(namespace):
    source, translated = catalog("zh", namespace), catalog("zh-tw", namespace)
    assert source.keys() == translated.keys()
    for key, value in source.items():
        assert Counter(PLACEHOLDERS.findall(value)) == Counter(
            PLACEHOLDERS.findall(translated[key])
        ), key


def test_traditional_core_copy_uses_traditional_characters():
    translated = catalog("zh-tw")
    assert translated["Settings"] == "設定"
    assert translated["Workspace"] == "工作區"
    assert translated["Task"] == "任務"
    for key in ["Claude Code", "Codex", "GeoGebra", "https://example.com"]:
        assert translated[key] == catalog("zh")[key]


@pytest.mark.parametrize("locale", ["ja", "vi"])
@pytest.mark.parametrize(
    "key",
    [
        "Recognize formulas",
        "Classify pictures",
        "Proposed book edits",
        "Book changed; request a new proposal.",
        "Edit book structure",
        "Rename chapter",
        "Add section",
        "Learning objective",
        "Conversation IDs (optional)",
    ],
)
def test_recent_feature_copy_is_translated(locale, key):
    assert catalog(locale)[key] != catalog("en")[key]

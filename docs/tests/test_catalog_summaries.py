"""Contribution checks for the two public catalogs."""

import hashlib
import json
from pathlib import Path
import runpy

import pytest

ROOT = Path(__file__).resolve().parents[2]
validate = runpy.run_path(str(ROOT / "scripts/catalog_summaries.py"))["validate_summary"]


@pytest.mark.parametrize("field", ["summary_zh", "summaryZh"])
def test_english_with_optional_translations(field):
    card = {"summary": "Practice fractions with visual exercises."}
    validate(card, field)
    validate({**card, field: "图解分数", "summaries": {"fr": "Les fractions"}}, field)
    with pytest.raises(ValueError, match="only one"):
        validate({**card, field: "分数", "summaries": {"zh": "图解分数"}}, field)


@pytest.mark.parametrize("text", [None, "", "  ", "复习数学课程", "https://example.org"])
def test_translation_alone_cannot_replace_default(text):
    with pytest.raises(ValueError, match="English"):
        validate({"summary": text, "summaries": {"zh": "学习"}}, "summaryZh")


@pytest.mark.parametrize("values", [[], {"fr": " "}, {"root": "Study"}, {"ja": 2}])
def test_translation_schema(values):
    with pytest.raises(ValueError, match="summaries"):
        validate(
            {"summary": "Practice fractions with visual exercises.", "summaries": values},
            "summary_zh",
        )


def test_detect_non_english_latin_script(monkeypatch):
    pytest.importorskip("fast_langdetect")
    monkeypatch.setenv("CHECK_CATALOG_LANGUAGE", "1")
    with pytest.raises(ValueError, match="English"):
        validate(
            {"summary": "Aprende a resolver problemas de matemáticas paso a paso."}, "summaryZh"
        )


def test_archived_translation_cannot_apply_to_new_version(tmp_path, monkeypatch):
    monkeypatch.setenv("EDUHUB_CATALOG_ROOT", str(tmp_path))
    module = runpy.run_path(str(ROOT / "scripts/validate_eduhub.py"))
    key = "Alice/lesson"
    folder = Path("eduhub/skills") / key
    card = {"version": "1.0.0", "summary": "中文简介"}
    module["LEGACY_SUMMARIES"][key] = {
        "version": card["version"],
        "sourceHash": hashlib.sha256(card["summary"].encode()).hexdigest(),
        "summary": "Practice fractions with visual exercises.",
        "locale": "zh",
    }
    target = tmp_path / folder
    target.mkdir(parents=True)

    def rejected(data):
        (target / "eduhub.json").write_text(json.dumps(data), encoding="utf-8")
        return any("English" in msg for msg in module["validate_skill_dir"](target))

    assert not rejected(card)
    assert rejected({**card, "version": "2.0.0"})
    assert rejected({**card, "summary": "修改过的中文简介"})

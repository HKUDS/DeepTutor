"""Agent Skills spec conformance: DeepTutor reads foreign skills and writes portable ones."""

from __future__ import annotations

from pathlib import Path

import pytest

from deeptutor.services.skill.service import InvalidSkillNameError, SkillService
from deeptutor.services.skill.spec import (
    FrontmatterError,
    is_valid_name,
    normalize_frontmatter,
    read_always,
    read_requires,
    read_tags,
    split_frontmatter,
    validate_frontmatter,
)


@pytest.fixture
def svc(tmp_path: Path) -> SkillService:
    return SkillService(root=tmp_path / "skills", builtin_root=None)


@pytest.mark.parametrize(
    "name,ok",
    [
        ("pdf-processing", True),
        ("a", True),
        ("x" * 64, True),
        ("x" * 65, False),
        ("PDF", False),
        ("-pdf", False),
        ("pdf-", False),
        ("pdf--tools", False),
        ("pdf_tools", False),
        ("", False),
    ],
)
def test_name_rules(name: str, ok: bool) -> None:
    assert is_valid_name(name) is ok


def test_validate_frontmatter_reports_each_violation() -> None:
    errors = validate_frontmatter(
        {
            "name": "Tutor",
            "description": "x" * 1025,
            "tags": ["a"],
            "compatibility": "",
            "allowed-tools": ["Read"],
            "metadata": {"version": 1},
        },
        dir_name="tutor",
    )
    joined = "\n".join(errors)
    for needle in (
        "'tags'",
        "`name`",
        "`description`",
        "`compatibility`",
        "allowed-tools",
        "`metadata`",
    ):
        assert needle in joined


def test_validate_frontmatter_checks_directory_match() -> None:
    meta = {"name": "tutor", "description": "d"}
    assert validate_frontmatter(meta, dir_name="tutor") == []
    assert "directory" in validate_frontmatter(meta, dir_name="other")[0]


def test_split_frontmatter_requires_a_mapping() -> None:
    with pytest.raises(FrontmatterError):
        split_frontmatter("# no header\n")
    with pytest.raises(FrontmatterError):
        split_frontmatter("---\n- a list\n---\nbody")
    meta, body = split_frontmatter("﻿---\r\nname: a\r\ndescription: b\r\n---\r\nbody")
    assert meta == {"name": "a", "description": "b"} and body == "body"


def test_normalize_moves_extensions_into_string_metadata() -> None:
    legacy = {
        "name": "Old Name",
        "description": "Does things",
        "tags": ["study", "math"],
        "always": True,
        "requires": {"bins": ["git"], "env": ["TOKEN"], "sandbox": True},
        "version": "1.0.0",
        "metadata": {"openclaw": {"emoji": "x"}},
        "allowed-tools": ["Read", "Bash(git:*)"],
        "license": "MIT",
    }
    out = normalize_frontmatter(legacy, name="old-name")
    assert validate_frontmatter(out, dir_name="old-name") == []
    assert out["allowed-tools"] == "Read Bash(git:*)"
    assert out["metadata"]["version"] == "1.0.0"
    assert out["metadata"]["openclaw"] == '{"emoji": "x"}'
    # DeepTutor semantics survive the move
    assert read_tags(out) == ["study", "math"]
    assert read_always(out) is True
    assert read_requires(out) == {"bins": ["git"], "env": ["TOKEN"], "sandbox": "shell"}
    assert read_always(normalize_frontmatter(legacy, name="old-name", always=False)) is False


def test_normalize_clips_overlong_spec_values() -> None:
    out = normalize_frontmatter({"description": "d" * 2000, "compatibility": "c" * 900}, name="x")
    assert validate_frontmatter(out) == []


def test_create_writes_portable_skill(svc: SkillService) -> None:
    svc.create("my-skill", "Use for X", "# Body", tags=["tool"])
    meta, body = split_frontmatter((svc.root / "my-skill" / "SKILL.md").read_text())
    assert validate_frontmatter(meta, dir_name="my-skill") == []
    assert meta["metadata"] == {"tags": "tool"}
    assert body.strip() == "# Body"
    assert svc.get_detail("my-skill").tags == ["tool"]


def test_create_and_rename_reject_non_spec_names(svc: SkillService) -> None:
    with pytest.raises(InvalidSkillNameError):
        svc.create("bad--name", "d", "body")
    svc.create("good", "d", "body")
    with pytest.raises(InvalidSkillNameError):
        svc.update("good", rename_to="bad-")


def test_foreign_skill_dropped_in_is_used_as_is(svc: SkillService) -> None:
    # A skill authored for another agent (Claude, Codex, …) works unchanged.
    skill_dir = svc.root / "pdf-processing"
    skill_dir.mkdir(parents=True)
    text = (
        "---\nname: pdf-processing\ndescription: Extract PDF text. Use for PDFs.\n"
        "license: Apache-2.0\nallowed-tools: Bash(pdftotext:*) Read\n"
        'metadata:\n  author: example-org\n  version: "1.0"\n---\n\n# PDF\n'
    )
    (skill_dir / "SKILL.md").write_text(text)
    [entry] = svc.summary_entries()
    assert entry.name == "pdf-processing" and entry.available and not entry.always
    assert entry.description == "Extract PDF text. Use for PDFs."


def test_legacy_skill_is_read_then_migrated_on_save(svc: SkillService) -> None:
    skill_dir = svc.root / "legacy"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: legacy\ndescription: d\ntags: [style]\nalways: true\n---\n\nRule\n"
    )
    assert svc.get_detail("legacy").tags == ["style"]
    assert [e.always for e in svc.summary_entries()] == [True]

    svc.update("legacy", description="new")
    meta, _ = split_frontmatter((skill_dir / "SKILL.md").read_text())
    assert validate_frontmatter(meta, dir_name="legacy") == []
    assert meta["description"] == "new"
    assert read_tags(meta) == ["style"] and read_always(meta)


def test_builtin_skills_comply_with_the_spec() -> None:
    from deeptutor.services.skill.service import BUILTIN_SKILLS_ROOT

    for skill_dir in sorted(p for p in BUILTIN_SKILLS_ROOT.iterdir() if p.is_dir()):
        meta, _ = split_frontmatter((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
        assert validate_frontmatter(meta, dir_name=skill_dir.name) == [], skill_dir.name

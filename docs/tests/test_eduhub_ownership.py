"""Permission matrix for independently submitted changes to a PR-backed catalog."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest

VALIDATOR = Path(__file__).resolve().parents[2] / "scripts" / "validate_eduhub.py"
ALICE_DIR = "eduhub/skills/Alice/algebra"
ALICE_SKILL = f"{ALICE_DIR}/eduhub.json"
ALICE_SKILL_MD = f"{ALICE_DIR}/SKILL.md"
BIANCA_DIR = "eduhub/skills/Bianca/geometry"
BIANCA_SKILL = f"{BIANCA_DIR}/eduhub.json"
MAINTAINERS = "eduhub/MAINTAINERS.json"


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def write(repo: Path, name: str, row: dict) -> None:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(row), encoding="utf-8")


def write_text(repo: Path, name: str, text: str) -> None:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def skill_md(slug: str, body: str = "Practice.", extra: str = "") -> str:
    return (
        f"---\nname: {slug}\ndescription: Practice {slug}. Use for drills.\n{extra}---\n\n{body}\n"
    )


def add_skill(repo: Path, folder: str, card: dict) -> None:
    write(repo, f"{folder}/eduhub.json", card)
    write_text(repo, f"{folder}/SKILL.md", skill_md(folder.rsplit("/", 1)[1]))


def skill(owner: str, owner_id: int, slug: str) -> dict:
    return {
        "owner": owner,
        "owner_id": owner_id,
        "name": slug.title(),
        "summary": "A study exercise",
        "category": "academics",
        "tags": [],
        "version": "1.0.0",
        "license": "MIT",
        "collaborators": [],
    }


@pytest.fixture
def catalog(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "fixture@localhost")
    git(tmp_path, "config", "user.name", "Fixture")
    write(tmp_path, MAINTAINERS, {"maintainers": ["Mara"]})
    add_skill(tmp_path, ALICE_DIR, {**skill("Alice", 11, "algebra"), "collaborators": ["Cara"]})
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base catalog")
    return tmp_path


def verify(repo: Path, author: str, author_id: int) -> subprocess.CompletedProcess:
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "catalog update")
    return subprocess.run(
        [
            sys.executable,
            "-I",
            str(VALIDATOR),
            "--check-pr-ownership",
            "--base-ref",
            base,
            "--author-login",
            author,
            "--author-id",
            str(author_id),
        ],
        env={**os.environ, "EDUHUB_CATALOG_ROOT": str(repo)},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "author,uid,allowed", [("Alice", 11, True), ("Cara", 33, True), ("Bianca", 22, False)]
)
def test_record_update(catalog, author, uid, allowed):
    path = catalog / ALICE_SKILL
    entry = json.loads(path.read_bytes())
    write(catalog, ALICE_SKILL, {**entry, "summary": "Updated exercise"})
    result = verify(catalog, author, uid)
    assert (result.returncode == 0) == allowed, result.stderr


@pytest.mark.parametrize("author,uid,allowed", [("Bianca", 22, True), ("Alice", 11, False)])
def test_new_record_uses_authenticated_publisher(catalog, author, uid, allowed):
    add_skill(catalog, BIANCA_DIR, skill("Bianca", 22, "geometry"))
    result = verify(catalog, author, uid)
    assert (result.returncode == 0) == allowed, result.stderr


@pytest.mark.parametrize("change", ["delete", "delegate"])
def test_collaborator_cannot_remove_or_delegate_a_record(catalog, change):
    path = catalog / ALICE_SKILL
    if change == "delete":
        shutil.rmtree(catalog / ALICE_DIR)
    else:
        entry = json.loads(path.read_bytes())
        write(catalog, ALICE_SKILL, {**entry, "collaborators": ["Cara", "Bianca"]})
    result = verify(catalog, "Cara", 33)
    assert result.returncode == 1
    assert ALICE_DIR in result.stderr


def test_moving_a_record_checks_source_and_destination(catalog):
    shutil.rmtree(catalog / ALICE_DIR)
    add_skill(catalog, BIANCA_DIR, skill("Bianca", 22, "geometry"))
    result = verify(catalog, "Bianca", 22)
    assert result.returncode == 1
    assert ALICE_DIR in result.stderr


@pytest.mark.parametrize("author,uid,allowed", [("Mara", 44, True), ("Bianca", 22, False)])
def test_protected_data_uses_base_permissions(catalog, author, uid, allowed):
    write(catalog, MAINTAINERS, {"maintainers": ["Mara", "Bianca"]})
    target = catalog / "eduhub/packages/Alice/algebra/1.0.0.zip"
    target.parent.mkdir(parents=True)
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr(
            "SKILL.md", "---\nname: algebra\ndescription: Practice algebra\n---\nPractice."
        )
    entry = json.loads((catalog / ALICE_SKILL).read_bytes())
    write(
        catalog,
        ALICE_SKILL,
        {
            **entry,
            # The folder is served as a new version beside the original archive.
            "version": "1.0.1",
            "registry_release": {
                "version": "1.0.0",
                "slug": "algebra",
                "owner": "Alice",
                "bundled": True,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                "versions": ["1.0.0"],
                "dist_tags": {"latest": "1.0.0"},
            },
        },
    )
    result = verify(catalog, author, uid)
    assert (result.returncode == 0) == allowed, result.stderr
    if not allowed:
        assert MAINTAINERS in result.stderr and target.name in result.stderr


@pytest.mark.parametrize(
    "author,uid,allowed", [("Alice", 11, True), ("Cara", 33, True), ("Bianca", 22, False)]
)
def test_skill_files_follow_the_record_permissions(catalog, author, uid, allowed):
    write_text(catalog, ALICE_SKILL_MD, skill_md("algebra", body="Harder practice."))
    write_text(catalog, f"{ALICE_DIR}/references/drills.md", "# Drills\n")
    result = verify(catalog, author, uid)
    assert (result.returncode == 0) == allowed, result.stderr


def test_files_outside_a_skill_folder_are_rejected(catalog):
    write_text(catalog, "eduhub/skills/Bianca/notes.md", "loose file")
    result = verify(catalog, "Bianca", 22)
    assert result.returncode == 1
    assert "eduhub/skills/<owner>/<skill-name>/" in result.stderr


def test_a_skill_folder_needs_a_catalog_card(catalog):
    write_text(catalog, f"{BIANCA_DIR}/SKILL.md", skill_md("geometry"))
    result = verify(catalog, "Bianca", 22)
    assert result.returncode == 1
    assert "eduhub.json" in result.stderr


@pytest.mark.parametrize(
    "text,needle",
    [
        (skill_md("algebra", extra="tags: [math]\n"), "unexpected frontmatter field"),
        (skill_md("geometry"), "must match the skill directory name"),
        ("# No frontmatter\n", "frontmatter"),
        (skill_md("algebra", body=""), "empty"),
    ],
)
def test_skill_md_must_follow_the_agent_skills_spec(catalog, text, needle):
    write_text(catalog, ALICE_SKILL_MD, text)
    result = verify(catalog, "Alice", 11)
    assert result.returncode == 1
    assert needle in result.stderr


def test_retired_json_fields_are_rejected(catalog):
    entry = json.loads((catalog / ALICE_SKILL).read_bytes())
    write(catalog, ALICE_SKILL, {**entry, "skill_markdown": "# Practice"})
    result = verify(catalog, "Alice", 11)
    assert result.returncode == 1
    assert "skill_markdown" in result.stderr


def test_unsupported_support_files_are_rejected(catalog):
    target = catalog / ALICE_DIR / "assets" / "tool.exe"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"MZ")
    result = verify(catalog, "Alice", 11)
    assert result.returncode == 1
    assert "tool.exe" in result.stderr


def add_lesson(repo, category="stem"):
    folder = repo / "eduhub/interactives/Alice/wave-lab"
    shutil.copytree(VALIDATOR.parents[1] / "eduhub/interactives/HKUDS/wave-lab", folder)
    card = json.loads((folder / "eduhub.json").read_bytes())
    card.update(owner="Alice", owner_id=11, category=category)
    write(repo, str(folder / "eduhub.json"), card)
    return folder


@pytest.mark.parametrize("category", ["stem", "arts-design", "humanities-social", "other"])
def test_lesson_categories(catalog, category):
    add_lesson(catalog, category)
    result = verify(catalog, "Alice", 11)
    assert result.returncode == 0, result.stderr


def test_lesson_subject_is_a_tag(catalog):
    add_lesson(catalog, "math")
    assert "put subjects in tags" in verify(catalog, "Alice", 11).stderr


def test_lesson_html_cannot_be_replaced_by_another_user(catalog):
    folder = add_lesson(catalog)
    assert verify(catalog, "Alice", 11).returncode == 0
    (folder / "index.html").write_text("<!doctype html><html>Changed</html>")
    assert "owner or collaborator" in verify(catalog, "Bianca", 22).stderr


@pytest.mark.parametrize("change", ["remote", "preview", "extra", "link"])
def test_lesson_packaging(catalog, change):
    folder = add_lesson(catalog)
    if change == "remote":
        (folder / "index.html").write_text(
            '<!doctype html><html><script src="https://example.org/lib.js"></script></html>'
        )
    elif change == "preview":
        (folder / "preview.webp").write_bytes(b"not an image")
    elif change == "extra":
        (folder / "extra.js").write_text("example")
    else:
        (folder / "index.html").unlink()
        (folder / "index.html").symlink_to("eduhub.json")
    result = verify(catalog, "Alice", 11)
    assert result.returncode == 1
    assert "eduhub/interactives/Alice/wave-lab" in result.stderr

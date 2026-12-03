from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import grant_lesson as gl  # noqa: E402


@dataclass
class _Material:
    material_id: str


@dataclass
class _Tab:
    material: _Material


@dataclass
class _Workspace:
    workspace_id: str
    title: str
    tabs: list[_Tab] = field(default_factory=list)


def _ws(title: str, *ids: str) -> _Workspace:
    return _Workspace(f"rw_{title}", title, [_Tab(_Material(i)) for i in ids])


def test_folder_ids_follow_tab_order() -> None:
    workspaces = [_ws("四年级·Q11", "a"), _ws("四年级·Q10", "e2", "e1")]
    assert gl.folder_material_ids(workspaces, "四年级·Q10") == ["e2", "e1"]


@pytest.mark.parametrize(
    ("workspaces", "message"),
    [
        ([], "import_videos"),
        ([_ws("四年级·Q10", "a"), _ws("四年级·Q10", "b")], "重复"),
        ([_ws("四年级·Q10")], "空的"),
    ],
)
def test_folder_problems_are_explained(workspaces: list[_Workspace], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        gl.folder_material_ids(workspaces, "四年级·Q10")


def test_merged_ids_keep_old_grants_and_skip_duplicates() -> None:
    assert gl.merged_ids(["q11a", "q11b", "q11a"], ["q10a", "q11b", "q10a"]) == [
        "q11a",
        "q11b",
        "q10a",
    ]


def test_with_reading_ids_returns_a_new_grant() -> None:
    grant = {
        "user_id": "u1",
        "learning_policy": {
            "chat": {"x": 1},
            "reading": {"allow_upload": False, "material_ids": ["a"]},
        },
    }
    updated = gl.with_reading_ids(grant, ["b", "a"])
    assert updated["learning_policy"]["reading"] == {
        "allow_upload": False,
        "material_ids": ["a", "b"],
    }
    assert updated["learning_policy"]["chat"] == {"x": 1}
    assert grant["learning_policy"]["reading"]["material_ids"] == ["a"]  # original untouched


def test_with_reading_ids_handles_missing_policy() -> None:
    updated = gl.with_reading_ids({"user_id": "u1"}, ["a"])
    assert updated["learning_policy"]["reading"]["material_ids"] == ["a"]


class _Catalog:
    def __init__(self, known: set[str]) -> None:
        self.known = set(known)
        self.registered: list[str] = []

    def get_material(self, material_id: str) -> object | None:
        return object() if material_id in self.known else None

    def register_manifest(self, manifest: _Material) -> None:
        self.known.add(manifest.material_id)
        self.registered.append(manifest.material_id)


def test_register_staged_adds_only_unknown_materials() -> None:
    catalog = _Catalog({"old"})
    added = gl.register_staged(catalog, [_Material("old"), _Material("new1"), _Material("new2")])
    assert added == 2 and catalog.registered == ["new1", "new2"]
    assert gl.register_staged(catalog, [_Material("new1")]) == 0


@pytest.mark.parametrize(
    ("folder", "title"),
    [
        ("四年级·Q10相遇问题II", "Q10相遇问题II"),
        ("Q10相遇问题II", "Q10相遇问题II"),
        ("四年级· Q9 ", "Q9"),
    ],
)
def test_lesson_title_drops_grade(folder: str, title: str) -> None:
    assert gl.lesson_title(folder) == title


def test_main_reports_errors_in_chinese(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(folder: str, username: str) -> int:
        raise ValueError(f"资料库里没有文件夹「{folder}」")

    monkeypatch.setattr(gl, "run", fail)
    monkeypatch.setattr(sys, "argv", ["grant_lesson.py", "--folder", " 四年级·Q9 "])
    assert gl.main() == 2
    assert "错误：资料库里没有文件夹「四年级·Q9」" in capsys.readouterr().err

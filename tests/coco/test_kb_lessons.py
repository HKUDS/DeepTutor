"""Mirroring a lesson into its knowledge-base folder touches only that folder."""

from __future__ import annotations

from pathlib import Path

import pytest

from deeptutor.coco.kb_lessons import (
    lesson_dirs,
    lesson_documents,
    report_line,
    sync_folder,
)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def lesson(tmp_path: Path) -> Path:
    root = tmp_path / "lessons" / "Q11平均数II"
    write(root / "notes" / "Q11平均数II-第1集-基础.md", "一")
    write(root / "materials" / "Q11平均数II-教师版.md", "教师")
    write(root / "materials" / "核对" / "核对清单.md", "不导入")
    write(root / "timeline" / "x.json", "{}")
    return root


def test_lesson_documents_are_notes_and_materials_only(lesson: Path):
    assert [p.name for p in lesson_documents(lesson)] == [
        "Q11平均数II-教师版.md",
        "Q11平均数II-第1集-基础.md",
    ]


def test_lesson_dirs_skips_folders_without_documents(lesson: Path):
    write(lesson.parent / "空讲" / "timeline" / "a.json", "{}")
    assert [d.name for d in lesson_dirs(lesson.parent)] == ["Q11平均数II"]


def test_first_sync_moves_loose_copies_into_the_folder(tmp_path: Path, lesson: Path):
    raw = tmp_path / "raw"
    write(raw / "Q11平均数II-教师版.md", "教师")  # left by the old flat import
    write(raw / "网页上传.pdf", "keep")
    change = sync_folder(raw, "Q11平均数II", lesson_documents(lesson))
    assert change.added == ("Q11平均数II-教师版.md", "Q11平均数II-第1集-基础.md")
    assert change.moved_from_top == ("Q11平均数II-教师版.md",)
    assert sorted(p.name for p in raw.iterdir()) == ["Q11平均数II", "网页上传.pdf"]
    assert (raw / "Q11平均数II" / "Q11平均数II-教师版.md").read_text(encoding="utf-8") == "教师"


def test_resync_reports_changes_and_removes_stale_files(tmp_path: Path, lesson: Path):
    raw = tmp_path / "raw"
    write(raw / "Q10相遇问题II" / "Q10-第1集.md", "other lesson")
    sync_folder(raw, "Q11平均数II", lesson_documents(lesson))
    write(lesson / "notes" / "Q11平均数II-第1集-基础.md", "一（改）")
    (lesson / "materials" / "Q11平均数II-教师版.md").unlink()
    write(lesson / "notes" / "Q11平均数II-第2集-新.md", "二")

    change = sync_folder(raw, "Q11平均数II", lesson_documents(lesson))
    assert change.added == ("Q11平均数II-第2集-新.md",)
    assert change.changed == ("Q11平均数II-第1集-基础.md",)
    assert change.removed == ("Q11平均数II-教师版.md",)
    assert change.touched
    assert (raw / "Q10相遇问题II" / "Q10-第1集.md").read_text(encoding="utf-8") == "other lesson"
    assert report_line(change) == "Q11平均数II：新增 1，改动 1，删除 1，未变 0"


def test_unchanged_sync_touches_nothing(tmp_path: Path, lesson: Path):
    raw = tmp_path / "raw"
    sync_folder(raw, "Q11平均数II", lesson_documents(lesson))
    again = sync_folder(raw, "Q11平均数II", lesson_documents(lesson))
    assert not again.touched
    assert len(again.unchanged) == 2


@pytest.mark.parametrize("bad", ["", "..", "a/b", "a\\b", "a\tb", "a:b"])
def test_bad_folder_names_are_rejected(tmp_path: Path, bad: str):
    with pytest.raises(ValueError):
        sync_folder(tmp_path / "raw", bad, [])


def test_duplicate_file_names_are_rejected(tmp_path: Path):
    a = write(tmp_path / "a" / "same.md", "1")
    b = write(tmp_path / "b" / "same.md", "2")
    with pytest.raises(ValueError, match="重名"):
        sync_folder(tmp_path / "raw", "L", [a, b])


def test_old_versions_keeps_the_newest_two_per_model():
    from deeptutor.coco.kb_lessons import old_versions

    def v(n: int, sig: str = "s1", ready: bool = True, layout: str = "flat") -> dict:
        return {
            "storage_path": f"/kb/version-{n}",
            "signature": sig,
            "ready": ready,
            "layout": layout,
        }

    versions = [v(6), v(5, ready=False), v(4), v(3, sig="other"), v(2), v(1), v(0, layout="legacy")]
    assert [p.name for p in old_versions(versions)] == ["version-2", "version-1"]


def test_hand_placed_files_are_left_alone(tmp_path: Path, lesson: Path):
    raw = tmp_path / "raw"
    write(raw / "Q11平均数II-教师版.md", "手工改过")  # differs from the lesson's copy
    write(raw / "Q11平均数II" / "妈妈的笔记.md", "keep")
    write(raw / "Q11平均数II" / "扫描.pdf", "keep")
    change = sync_folder(raw, "Q11平均数II", lesson_documents(lesson))
    assert change.moved_from_top == () and change.left_at_top == ("Q11平均数II-教师版.md",)
    assert (raw / "Q11平均数II-教师版.md").is_file()
    assert (raw / "Q11平均数II" / "妈妈的笔记.md").is_file()
    assert (raw / "Q11平均数II" / "扫描.pdf").is_file()
    assert change.removed == ()
    assert "同名但内容不同" in report_line(change)

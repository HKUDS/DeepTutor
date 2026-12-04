"""Step icons: done / failed / stale / pending from runs and files."""

from __future__ import annotations

import os
from pathlib import Path

from deeptutor.coco.lesson_steps import Library, load_runs, record_run, step_states


def write(path: Path, text: str = "x", mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def states(tmp_path: Path, runs: dict) -> dict[str, str]:
    result = step_states(
        "四年级-Q11平均数II",
        tmp_path / "lesson" / "Q11平均数II",
        tmp_path / "raw" / "Q11平均数II",
        tmp_path / "练习题" / "Q11平均数II-课后练习.csv",
        runs,
    )
    return {step: entry["state"] for step, entry in result.items()}


def test_nothing_done_yet(tmp_path: Path):
    assert set(states(tmp_path, {}).values()) == {"pending"}


def test_files_left_by_earlier_runs_count_as_done(tmp_path: Path):
    lesson = tmp_path / "lesson" / "Q11平均数II"
    write(lesson / "notes" / "Q11平均数II-第1集.md", "一")
    write(lesson / "materials" / "Q11平均数II-教师版.md", "教")
    write(tmp_path / "raw" / "Q11平均数II" / "Q11平均数II-第1集.md", "一")
    write(tmp_path / "raw" / "Q11平均数II" / "Q11平均数II-教师版.md", "教")
    write(tmp_path / "练习题" / "Q11平均数II-课后练习.csv", mtime=2e9)
    got = states(tmp_path, {})
    assert got == {
        "notes": "done",
        "teacher": "done",
        "kb": "done",
        "videos": "pending",
        "grant": "pending",
        "practice": "done",
    }
    write(lesson / "notes" / "Q11平均数II-第1集.md", "一（改）")
    assert states(tmp_path, {})["kb"] == "stale"


def test_videos_and_grant_follow_the_library(tmp_path: Path):
    lesson = tmp_path / "lesson" / "Q11平均数II"

    def with_library(folders, granted, runs=None, rendered=2):
        result = step_states(
            "四年级-Q11平均数II",
            lesson,
            tmp_path / "raw" / "Q11平均数II",
            tmp_path / "x.csv",
            runs or {},
            folder="四年级·Q11平均数II",
            learner="coco",
            rendered=rendered,
            library=Library(folders, granted),
        )
        return result["videos"]["state"], result["grant"]["state"]

    folder = {"四年级·Q11平均数II": ["m1", "m2"]}
    assert with_library({}, {"coco": set()}) == ("pending", "pending")
    assert with_library(folder, {"coco": {"m1", "m2", "other"}}) == ("done", "done")
    assert with_library(folder, {"coco": {"m1"}}) == ("done", "stale")
    assert with_library(folder, {"coco": set()}, rendered=3) == ("stale", "pending")
    failed = {"四年级-Q11平均数II": {"grant": {"state": "failed", "at": 1.0}}}
    assert with_library(folder, {"coco": {"m1", "m2"}}, failed) == ("done", "failed")
    recorded = {"四年级-Q11平均数II": {"videos": {"state": "done", "at": 2000.0}}}
    assert with_library(None, None, recorded) == ("done", "pending")  # library unreadable
    write(lesson / "timeline" / "a.json", "{}", mtime=2500.0)  # notes rebuilt after import
    assert with_library(None, None, recorded)[0] == "stale"


def test_record_run_round_trips(tmp_path: Path):
    path = tmp_path / "runs.json"
    record_run("四年级-Q11平均数II", "kb", True, 100.0, path)
    record_run("四年级-Q11平均数II", "notes", False, 200.0, path)
    assert load_runs(path) == {
        "四年级-Q11平均数II": {
            "kb": {"state": "done", "at": 100.0},
            "notes": {"state": "failed", "at": 200.0},
        }
    }

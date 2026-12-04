"""Lesson import page: lesson discovery, step commands and job running."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

import pytest

from deeptutor.coco import lesson_import as li
from deeptutor.coco import lesson_options as lo


def touch(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def runs_file(tmp_path: Path, monkeypatch) -> Path:
    from deeptutor.coco import lesson_steps

    path = tmp_path / "runs.json"
    monkeypatch.setattr(lesson_steps, "runs_path", lambda: path)
    # Lesson notes, materials and KB folders live under REPO_ROOT/data: point
    # it at a temp folder so no test can read or write the real lessons.
    (tmp_path / "repo").mkdir()
    monkeypatch.setattr(li, "REPO_ROOT", tmp_path / "repo")
    monkeypatch.setattr(lo, "REPO_ROOT", tmp_path / "repo")
    return path


@pytest.fixture
def douyin(tmp_path: Path) -> li.Settings:
    root = tmp_path / "douYinGZ"
    src = root / "剧情主题" / "四年级-Q10相遇问题II"
    touch(src / "讲解总表-第1集-平均速度.md")
    touch(src / "教师版png" / "p1.png")
    touch(src / "知识卡1.png")
    (root / "剧情主题" / "日常其他").mkdir()
    (root / "配音" / "行程问题II-第1集-平均速度-v1").mkdir(parents=True)
    (root / "配音" / "平均数II-第1集-基础-v1").mkdir(parents=True)
    touch(root / "配音" / "平均数II-第1集-基础-v1_对白表.csv")
    return lo.Settings(root)


def test_parse_lesson_rejects_paths():
    assert li.parse_lesson("四年级-Q11平均数II") == li.Lesson("四年级", "Q11平均数II")
    for bad in ["日常其他", "四年级-../x", "四年级-a/b"]:
        with pytest.raises(ValueError):
            li.parse_lesson(bad)


def test_lecture_numbers():
    assert [
        lo.lecture_number(n) for n in ["Q05长方形数表", "08加乘原理综合", "X0910追及", "复习"]
    ] == [
        5,
        8,
        910,
        None,
    ]


def test_defaults_follow_the_douyin_layout(douyin: li.Settings):
    root = douyin.douyin_root
    q11 = lo.default_options(douyin, li.Lesson("四年级", "Q11平均数II"))
    assert q11.voice == "平均数II" and q11.skip_missing_voice and q11.learner == "coco"
    assert q11.video_dir == str(root / "remotion" / "out" / "四年级-Q11平均数II")
    assert q11.tsx_dir == str(root / "remotion" / "src" / "l11")
    assert q11.folder == "四年级·Q11平均数II"
    assert lo.default_options(douyin, li.Lesson("四年级", "Q10相遇问题II")).voice == ""


def test_only_changed_options_are_saved(douyin: li.Settings, tmp_path: Path):
    path = tmp_path / "s.json"
    path.write_text(
        json.dumps({"voices": {"四年级-Q05长方形数表": "长方形数表"}}), encoding="utf-8"
    )
    q10 = li.Lesson("四年级", "Q10相遇问题II")
    changed = lo.options_from(lo.default_options(douyin, q10), {"voice": "行程问题II", "x": 1})
    lo.save_lesson_options(douyin, q10, changed, path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["lessons"]["四年级-Q10相遇问题II"] == {"voice": "行程问题II"}
    assert saved["lessons"]["四年级-Q05长方形数表"] == {"voice": "长方形数表"}  # migrated
    reloaded = lo.load_settings(path)
    assert lo.effective_options(reloaded, q10).voice == "行程问题II"
    lo.save_lesson_options(douyin, q10, lo.default_options(douyin, q10), path)
    assert "四年级-Q10相遇问题II" not in json.loads(path.read_text(encoding="utf-8"))["lessons"]


def test_options_are_validated(douyin: li.Settings, tmp_path: Path):
    q10 = li.Lesson("四年级", "Q10相遇问题II")
    base = lo.default_options(douyin, q10)
    lo.validate_options(q10, base, ["coco"])
    bad = [
        {"source_dir": "相对/路径"},
        {"source_dir": str(tmp_path)},  # folder name is not the lesson
        {"voice_root": str(tmp_path / "没有")},
        {"folder": "a/b"},
        {"card_patterns": "..\*.png"},
        {"learner": "nobody"},
    ]
    for change in bad:
        with pytest.raises(ValueError):
            lo.validate_options(q10, lo.options_from(base, change), ["coco"])


def test_global_settings_need_a_material_root(douyin: li.Settings, tmp_path: Path):
    path = tmp_path / "s.json"
    with pytest.raises(ValueError):
        lo.save_global(str(tmp_path), "", path)
    saved = lo.save_global(str(douyin.douyin_root), "", path)
    assert saved.douyin_root == douyin.douyin_root


def test_browse_lists_only_folders(douyin: li.Settings):
    listing = lo.browse(str(douyin.douyin_root))
    names = [Path(d).name for d in listing["dirs"]]
    assert names == ["剧情主题", "配音"] and listing["parent"]
    assert lo.browse("")["dirs"]
    with pytest.raises(ValueError):
        lo.browse("relative")


def test_list_lessons_uses_each_lessons_options(douyin: li.Settings):
    (row,) = li.list_lessons(douyin, "nokb")
    assert row["key"] == "四年级-Q10相遇问题II"
    assert row["sheets"] == 1 and row["has_teacher_png"] and row["has_card_png"]
    assert row["options"]["folder"] == "四年级·Q10相遇问题II"
    assert li.all_voices(douyin) == ["平均数II", "行程问题II"]


def test_step_commands_pass_the_options(douyin: li.Settings, tmp_path: Path):
    lesson = li.Lesson("四年级", "Q10相遇问题II")
    options = lo.options_from(
        lo.default_options(douyin, lesson),
        {"voice": "行程问题II", "learner": "妹妹", "folder": "第10讲", "video_dir": str(tmp_path)},
    )
    (notes,) = li.step_commands("notes", lesson, options, "kb")
    assert notes[3].endswith("build_lesson_notes.py")
    assert (
        "--skip-missing-voice" in notes and notes[notes.index("--voice-name") + 1] == "行程问题II"
    )
    assert notes[notes.index("--video-dir") + 1] == str(tmp_path)
    teacher = li.step_commands("teacher", lesson, options, "kb", force=True)
    assert [c[c.index("--title") + 1] for c in teacher] == [
        "Q10相遇问题II-教师版",
        "Q10相遇问题II-知识卡",
    ]
    assert all(c[-1] == "--force" for c in teacher)
    (kb,) = li.step_commands("kb", lesson, options, "四年级数学思维")
    assert kb[-2:] == ["--lesson", "Q10相遇问题II"]
    (videos,) = li.step_commands("videos", lesson, options, "kb")
    assert videos[-2:] == ["--folder", "第10讲"]
    (grant,) = li.step_commands("grant", lesson, options, "kb")
    assert grant[-4:] == ["--folder", "第10讲", "--user", "妹妹"]
    with pytest.raises(ValueError):
        li.step_commands("rm", lesson, options, "kb")


def test_a_job_streams_output_and_reports_failure(douyin: li.Settings, runs_file: Path):
    lesson = li.Lesson("四年级", "Q10相遇问题II")
    ok = [sys.executable, "-X", "utf8", "-c", "print('第一行'); print('✓ 完成')"]
    bad = [sys.executable, "-X", "utf8", "-c", "import sys; print('坏了'); sys.exit(3)"]
    never = [sys.executable, "-X", "utf8", "-c", "print('不该运行')"]

    async def run_both():
        first = li.start_job(lesson, "notes", [ok], douyin)
        with pytest.raises(li.JobBusy):
            li.start_job(lesson, "kb", [ok], douyin)
        while first.state == "running":
            await asyncio.sleep(0.05)
        second = li.start_job(lesson, "kb", [bad, never], douyin)
        while second.state == "running":
            await asyncio.sleep(0.05)
        return first, second

    first, second = asyncio.run(run_both())
    runs = json.loads(runs_file.read_text(encoding="utf-8"))["四年级-Q10相遇问题II"]
    assert runs["notes"]["state"] == "done" and runs["kb"]["state"] == "failed"
    assert first.state == "done" and first.lines[1:] == ["第一行", "✓ 完成"]
    assert second.state == "failed" and "坏了" in second.lines
    assert not any("不该运行" in line for line in second.lines)
    assert second.view(since=len(second.lines))["lines"] == []


def test_trimmed_log_keeps_absolute_positions(monkeypatch):
    monkeypatch.setattr(li, "MAX_LOG_LINES", 3)
    job = li.Job("j", "四年级-Q11平均数II", "kb")
    for n in range(5):
        job.add(str(n))
    assert job.view(0)["lines"] == ["2", "3", "4"] and job.view(0)["next"] == 5
    assert job.view(4)["lines"] == ["4"]
    job.add("5")
    assert job.view(5)["lines"] == ["5"]


def test_progress_bars_without_newlines_are_split(douyin: li.Settings):
    lesson = li.Lesson("四年级", "Q11平均数II")
    noisy = [
        sys.executable,
        "-X",
        "utf8",
        "-c",
        "import sys; sys.stdout.write('x' * 200000 + ' 3.1it/s]\\r' * 2 + 'done\\n')",
    ]

    async def run():
        job = li.start_job(lesson, "kb", [noisy], douyin, "kb")
        while job.state == "running":
            await asyncio.sleep(0.05)
        return job

    job = asyncio.run(run())
    assert job.state == "done" and job.lines[-1] == "done"


def test_merged_lecture_with_wrong_grade(tmp_path: Path):
    """三年级-X0203三角形 is really grade 4, merges two lectures in sub-folders."""
    root = tmp_path / "douYinGZ"
    src = root / "剧情主题" / "三年级-X0203三角形"
    for part in ["02三角形I", "03三角形II"]:
        touch(src / part / "教师版png" / "p1.png")
        touch(src / part / "知识卡-1.png")
    touch(src / "宣传片-方案-v1.md")
    (root / "配音").mkdir(parents=True)
    (root / "remotion" / "src" / "l0203").mkdir(parents=True)
    settings = lo.Settings(root)
    lesson = li.parse_lesson("三年级-X0203三角形")

    defaults = lo.default_options(settings, lesson)
    assert defaults.tsx_dir.endswith("l0203")
    assert lo.split_list(defaults.teacher_dir) == [
        str(src / "02三角形I" / "教师版png"),
        str(src / "03三角形II" / "教师版png"),
    ]
    assert len(lo.card_images(defaults)) == 2

    fixed = lo.apply_changes(settings, lesson, defaults, {**asdict(defaults), "grade": "四年级"})
    assert fixed.folder == "四年级·X0203三角形"
    lo.validate_options(lesson, fixed, ["coco"])
    path = tmp_path / "s.json"
    lo.save_lesson_options(settings, lesson, fixed, path)
    saved = json.loads(path.read_text(encoding="utf-8"))["lessons"]["三年级-X0203三角形"]
    assert saved == {"grade": "四年级"}  # the folder name follows the grade by default
    effective = lo.effective_options(lo.Settings(root, lessons={lesson.key: saved}), lesson)
    assert effective.folder == "四年级·X0203三角形"

    (notes,) = li.step_commands("notes", lesson, effective, "kb")
    assert notes[notes.index("--grade") + 1] == "四年级"
    (kb,) = li.step_commands("kb", lesson, effective, "kb")
    assert kb[kb.index("--lessons-root") + 1].endswith("四年级")
    (teacher, cards) = li.step_commands("teacher", lesson, effective, "kb")
    assert teacher.count("--source") == 1 and len(cards[cards.index("--source") + 1 :]) > 2
    assert str(li.notes_dir(lesson, "四年级")).endswith("四年级" + os.sep + "X0203三角形")


def test_lesson_with_only_a_textbook(tmp_path: Path):
    """四年级-Q03数形结合: 教材版png only — no 教师版, no video."""
    root = tmp_path / "douYinGZ"
    src = root / "剧情主题" / "四年级-Q03数形结合"
    touch(src / "教材版png" / "p07.png")
    (root / "配音").mkdir(parents=True)
    settings = lo.Settings(root)
    lesson = li.parse_lesson("四年级-Q03数形结合")
    options = lo.default_options(settings, lesson)
    assert options.textbook_dir == str(src / "教材版png")

    (textbook,) = li.step_commands("teacher", lesson, options, "kb")
    assert textbook[textbook.index("--title") + 1] == "Q03数形结合-教材版"
    assert not li.has_video(options)
    (row,) = li.list_lessons(settings, "kb")
    assert row["has_video"] is False and row["has_textbook"] is True
    assert {s: row["steps"][s]["state"] for s in ("notes", "videos", "grant")} == {
        "notes": "skip",
        "videos": "skip",
        "grant": "skip",
    }

    # With a 教师版 the 教材 is left out by default (same problems, no answers).
    touch(src / "教师版png" / "p1.png")
    assert lo.default_options(settings, lesson).textbook_dir == ""


def test_material_lists_take_files_and_folders(tmp_path: Path):
    pdf = touch(tmp_path / "教材.pdf")
    folder = tmp_path / "图"
    folder.mkdir()
    notes = touch(tmp_path / "说明.txt")
    value = ";".join([str(pdf), str(folder), str(notes), str(tmp_path / "没有.pdf")])
    assert lo.material_sources(value) == [str(pdf), str(folder)]
    listing = lo.browse(str(tmp_path), files=True)
    assert [Path(f).name for f in listing["files"]] == ["教材.pdf"]
    assert lo.browse(str(tmp_path))["files"] == []


def test_each_textbook_item_gets_its_own_document(tmp_path: Path):
    """Q03: 教材版png first; 练习册.pdf and 拓展题 added later only add new files."""
    root = tmp_path / "douYinGZ"
    src = root / "剧情主题" / "四年级-Q03数形结合"
    touch(src / "教材版png" / "p07.png")
    pdf = touch(src / "第3讲-数形结合-练习册.pdf")
    touch(src / "要导入-拓展题png" / "e1.png")
    (root / "配音").mkdir(parents=True)
    lesson = li.parse_lesson("四年级-Q03数形结合")
    first = lo.default_options(lo.Settings(root), lesson)
    textbook = ";".join([first.textbook_dir, str(pdf), str(src / "要导入-拓展题png")])
    later = lo.options_from(first, {"textbook_dir": textbook})

    commands = li.step_commands("teacher", lesson, later, "kb")
    titles = [c[c.index("--title") + 1] for c in commands]
    assert titles == ["Q03数形结合-教材版", "Q03数形结合-练习册", "Q03数形结合-拓展题"]
    assert all(c[-1] == "--skip-existing" for c in commands)
    assert li.expected_materials(lesson, later) == [f"{t}.md" for t in titles]

    settings = lo.Settings(root, lessons={lesson.key: {"textbook_dir": textbook}})
    materials = li.notes_dir(lesson) / "materials"
    assert str(materials).startswith(str(tmp_path))  # never the real data folder
    touch(materials / "Q03数形结合-教材版.md")
    (row,) = li.list_lessons(settings, "kb")
    assert row["steps"]["teacher"]["state"] == "stale"  # two new items wait
    for name in ("练习册", "拓展题"):
        touch(materials / f"Q03数形结合-{name}.md")
    (row,) = li.list_lessons(settings, "kb")
    assert row["steps"]["teacher"]["state"] == "done"


def test_practice_comes_from_the_teacher_edition_or_a_workbook(tmp_path: Path):
    root = tmp_path / "douYinGZ"
    src = root / "剧情主题" / "四年级-Q03数形结合"
    touch(src / "教材版png" / "p07.png")
    pdf = touch(src / "第3讲-数形结合-练习册.pdf")
    (root / "配音").mkdir(parents=True)
    lesson = li.parse_lesson("四年级-Q03数形结合")
    options = lo.default_options(lo.Settings(root), lesson)
    with pytest.raises(ValueError, match="练习题来源"):
        li.step_commands("practice", lesson, options, "kb")  # 教材版 only: nothing to practise

    workbook = lo.options_from(options, {"textbook_dir": f"{options.textbook_dir};{pdf}"})
    assert li.practice_sources(workbook) == ["练习册"]  # automatic
    (cmd,) = li.step_commands("practice", lesson, workbook, "kb")
    assert cmd[cmd.index("--from") + 1 :] == ["练习册"]

    chosen = lo.options_from(workbook, {"practice_from": "练习册;拓展题"})
    assert li.practice_sources(chosen) == ["练习册", "拓展题"]
    touch(src / "教师版png" / "p1.png")
    teacher = lo.default_options(lo.Settings(root), lesson)
    assert li.practice_sources(teacher) == ["教师版"]

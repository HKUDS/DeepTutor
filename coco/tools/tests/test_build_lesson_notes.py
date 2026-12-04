from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_lesson_notes as bln  # noqa: E402

SHEET = (
    "# 第2集\n## 本集讲法\n先写人数。\n## 画图规格\n坐标\n"
    "| 段 | 人物 | 对白 | 同步画面 |\n|---|---|---|---|\n"
    "| C01 | 爸爸 | 暂停，先画图。 | 画平均线 |\n"
    "| C01 | 女儿 | 对！ | 第一段的对 |\n"
    "| C02 | 女儿 | 对！ | 第二段的对 |\n"
    "## 算式复核\n12×57＝684\n- 清单1–5：略\n"
)


def _timing(clips: dict[str, list[str]]) -> dict:
    return {
        clip: {
            "duration": 5,
            "lines": [
                {
                    "line": i + 1,
                    "speaker": "dad",
                    "name": "爸爸",
                    "text": t,
                    "start": 0.3 + i,
                    "end": 0.9 + i,
                }
                for i, t in enumerate(texts)
            ],
        }
        for clip, texts in clips.items()
    }


def make_lesson(
    tmp_path: Path,
    *,
    tsx: str | None = "<PromoEpisode ep={ep}/>",
    timing_versions: dict[int, dict] | None = None,
    bom: bool = False,
) -> Path:
    root = tmp_path / "douYinGZ"
    lesson = root / "剧情主题" / "四年级-Q11平均数II"
    lesson.mkdir(parents=True)
    encoding = "utf-8-sig" if bom else "utf-8"
    (lesson / "讲解总表-第2集-移多补少-v1.md").write_text(SHEET, encoding=encoding)
    versions = timing_versions or {1: _timing({"C01": ["暂停，先画图。", "对！"], "C02": ["对！"]})}
    for version, timing in versions.items():
        voice = root / "配音" / f"平均数II-第2集-移多补少-v{version}"
        voice.mkdir(parents=True)
        (voice / "timing.json").write_text(
            json.dumps(timing, ensure_ascii=False), encoding=encoding
        )
    if tsx is not None:
        src = root / "remotion" / "src" / "l11"
        src.mkdir(parents=True)
        (src / "Ep2.tsx").write_text(tsx, encoding="utf-8")
    return lesson


def run(lesson: Path, out_root: Path) -> int:
    return bln.main(["--lesson-dir", str(lesson), "--out-root", str(out_root)])


def note_text(out_root: Path) -> str:
    return (
        out_root / "四年级" / "Q11平均数II" / "notes" / "Q11平均数II-第2集-移多补少.md"
    ).read_text(encoding="utf-8")


# ------------------------------------------------------------------- units


def test_normalize_strips_punctuation_and_speaker_tag() -> None:
    assert bln.normalize("爸爸：暂停，先画图！") == "暂停先画图"


def test_clean_markdown_drops_links_and_anim_codes() -> None:
    assert bln.clean_markdown("[任务单](a.md) 标题遮罩 R#9/MP#005") == "任务单 标题遮罩"
    assert bln.clean_markdown("![图](x.png) 保留MR#5") == "图 保留MR#5"


def test_fmt_time_and_js_round() -> None:
    assert bln.fmt_time(275.5) == "4:35"
    assert bln.fmt_time(9.2) == "0:09"
    assert bln.js_round(2.5) == 3 and bln.js_round(3.5) == 4  # not banker's rounding


def test_latest_version_uses_given_label() -> None:
    dirs = [Path("a-v1"), Path("a-v10"), Path("a-v2")]
    assert bln.latest_version(dirs, label=lambda p: p.name) == Path("a-v10")
    assert bln.latest_version([]) is None


def test_clip_sort_key_is_natural() -> None:
    assert sorted(["C10", "C2", "C1"], key=bln.clip_sort_key) == ["C1", "C2", "C10"]


def test_episode_frames_matches_rendered_episode_two() -> None:
    # 讲解总表 第2集 records 8265 frames for clips totalling 271 s (PromoEpisode).
    assert bln.episode_frames([13, 48, 38, 54, 71, 47], "promo") == 8265


def test_clip_offsets_account_for_cover_and_fades() -> None:
    offsets = bln.clip_offsets([13, 48], "promo")
    assert offsets[0] == pytest.approx((75 - 10) / 30)
    assert offsets[1] == pytest.approx((65 + 390 - 10) / 30)
    assert bln.clip_offsets([10], "fade")[0] == pytest.approx((45 - 10) / 30)


def test_series_wrapper_plays_clips_back_to_back() -> None:
    # l910/kit <Episode>: 1.5 s cover, then clips in a <Series> with no overlap.
    assert bln.clip_offsets([13, 48], "series") == pytest.approx([45 / 30, (45 + 390) / 30])
    assert bln.episode_frames([13, 48], "series") == 45 + 390 + 1440


def test_episode_wrapper_detects_jsx_usage_only(tmp_path: Path) -> None:
    tsx = tmp_path / "Ep.tsx"
    tsx.write_text(
        "import {PromoEpisode} from 'x';\nexport const A=()=> <FadeEpisode ep={e}/>;",
        encoding="utf-8",
    )
    assert bln.episode_wrapper(tsx) == "fade"
    tsx.write_text("export const A=()=> <PromoEpisode ep={e}/>;", encoding="utf-8")
    assert bln.episode_wrapper(tsx) == "promo"
    tsx.write_text("import {Episode} from '../l910/kit';\n<Episode ep={e}/>", encoding="utf-8")
    assert bln.episode_wrapper(tsx) == "series"
    tsx.write_text("export const A=()=> <div/>;", encoding="utf-8")
    assert bln.episode_wrapper(tsx) is None
    assert bln.episode_wrapper(None) is None


def test_table_rows_handles_indent_and_escaped_pipes() -> None:
    rows = bln.table_rows("  | C01 | 爸爸 | a \\| b | 画面 |\n|---|---|\n")
    assert rows == [["C01", "爸爸", "a | b", "画面"]]


def test_find_visual_matches_exact_and_fuzzy_rows() -> None:
    rows = bln.table_rows(
        "| C02 | 爸爸 | 暂停，先画图。哪边缺零件？ | 留空缺口和问号 R#61 |\n"
        "| 1 | 爸爸：今天只练一件事，把题里的数画到纸上。 | 滑入格纸 |\n"
    )
    assert bln.find_visual("暂停，先画图。哪边缺零件？", rows) == "留空缺口和问号"
    assert bln.find_visual("今天只练一件事，把题里的数画到纸上", rows) == "滑入格纸"
    assert bln.find_visual("完全无关的一句话", rows) == ""


def test_find_visual_rejects_empty_and_prefers_same_clip() -> None:
    rows = bln.table_rows(SHEET)
    assert bln.find_visual("……", rows) == ""
    assert bln.find_visual("对！", rows, "C02") == "第二段的对"
    assert bln.find_visual("对！", rows, "C01") == "第一段的对"


def test_find_visual_ignores_short_header_cells_inside_long_lines() -> None:
    rows = bln.table_rows("| 段 | 对白行 | 画面、动作与揭晓顺序 |\n|---|---|---|\n")
    assert bln.find_visual("不是慢的那段只飞了一小时。", rows) == ""


def test_kept_sections_keeps_teaching_and_drops_production() -> None:
    md = "# T\n## 本集讲法\n要点\n## 画图坐标与动画执行\nx=1\n## 数学复核\n- 验算\n- 清单1–5：略\n## 进度\n略\n"
    sections = bln.kept_sections(md)
    assert [s.splitlines()[0] for s in sections] == ["## 本集讲法", "## 数学复核"]
    assert "清单" not in sections[1] and "- 验算" in sections[1]


def test_kept_sections_keeps_q10_template_teaching_sections() -> None:
    md = (
        "## 沉淀和复盘\n略\n## 原题、答案、老师方法\n| Exp3 | 240 |\n## 线段图\n图\n"
        "## 第 2 步 分镜（16:9）\n略\n## 算式链（自查第 12 条）\n60×4\n## 交稿自查\n略\n"
        "## 二、全讲主线\n一招\n## 三、母题要点\n表\n## 四、分集\n表\n## 六、记录\n略\n"
    )
    headings = [s.splitlines()[0] for s in bln.kept_sections(md)]
    assert headings == [
        "## 原题、答案、老师方法",
        "## 线段图",
        "## 算式链（自查第 12 条）",
        "## 二、全讲主线",
        "## 三、母题要点",
        "## 四、分集",
    ]


Q10_PER_CLIP = (
    "## 第 2 步 分镜（16:9）\n"
    "| 段 | 对白行 | 画面、动作与揭晓顺序 |\n|---|---|---|\n"
    "| C01 开场 | 1–3 | 标题「第1集」 |\n"
    "| C02 Warm Up | 1–6 | 线段图 100 千米。第 3 句：算式卡 12.5。第 4–5 句：打叉。第 2 句后停 1 秒 |\n"
    "## Remotion 动画计划\n### C02\n| 1 | 不应读到 |\n"
)
Q10_PER_LINE = (
    "## 第 2 步 分镜（逐句）\n### C01 开场\n| 行 | 画面 |\n|---|---|\n"
    "| 1 | 标题 |\n| 2 | — |\n### C02 拓展 1\n| 句 | 画面 |\n|---|---|\n| 1 | 题目卡 |\n"
)


def test_line_visuals_splits_per_clip_rows_by_sentence() -> None:
    visuals = bln.line_visuals(Q10_PER_CLIP)
    assert visuals[("C01", 1)] == "标题「第1集」"
    assert visuals[("C02", 1)] == "线段图 100 千米。"
    assert visuals[("C02", 3)] == "算式卡 12.5。"
    assert visuals[("C02", 4)] == visuals[("C02", 5)] == "打叉。第 2 句后停 1 秒"
    assert ("C02", 2) not in visuals


def test_line_visuals_reads_per_line_tables_under_clip_headings() -> None:
    visuals = bln.line_visuals(Q10_PER_LINE)
    assert visuals == {("C01", 1): "标题", ("C02", 1): "题目卡"}


def test_lesson_identity() -> None:
    assert bln.lesson_identity(Path("四年级-Q11平均数II")) == (
        "四年级",
        "Q11平均数II",
        "平均数II",
        11,
    )
    with pytest.raises(ValueError):
        bln.lesson_identity(Path("随便的目录"))


def test_lesson_identity_accepts_other_lecture_codes() -> None:
    assert bln.lesson_identity(Path("四年级-08加乘原理综合")) == (
        "四年级",
        "08加乘原理综合",
        "加乘原理综合",
        8,
    )
    assert bln.lesson_identity(Path("四年级-X04乘除法数字谜"))[1:] == (
        "X04乘除法数字谜",
        "乘除法数字谜",
        4,
    )
    # Two lectures in one: the Remotion project is l910.
    assert bln.lesson_identity(Path("四年级-X0910相遇追及问题"))[3] == 910
    with pytest.raises(ValueError):
        bln.lesson_identity(Path("四年级-加乘原理"))


# -------------------------------------------------------------- end to end


def test_main_builds_notes_end_to_end(tmp_path: Path) -> None:
    out_root = tmp_path / "out"
    assert run(make_lesson(tmp_path), out_root) == 0
    note = note_text(out_root)
    assert "⏸ 停下来想 · 爸爸：暂停，先画图。" in note
    assert "画面：画平均线" in note
    assert "## 本集讲法" in note and "## 算式复核" in note
    assert "坐标" not in note and "清单" not in note
    assert "**0:02**" in note  # 65/30 + 0.3 s
    timeline = out_root / "四年级" / "Q11平均数II" / "timeline" / "Q11平均数II-第2集-移多补少.json"
    assert json.loads(timeline.read_text(encoding="utf-8"))["absolute_times"] is True


def test_main_uses_latest_timing_version(tmp_path: Path) -> None:
    lesson = make_lesson(
        tmp_path,
        timing_versions={
            1: _timing({"C01": ["旧的一句台词内容"]}),
            2: _timing({"C01": ["新的一句台词内容"]}),
        },
    )
    out_root = tmp_path / "out"
    assert run(lesson, out_root) == 0
    note = note_text(out_root)
    assert "新的一句台词内容" in note and "旧的一句台词内容" not in note


def test_main_reads_bom_files(tmp_path: Path) -> None:
    out_root = tmp_path / "out"
    assert run(make_lesson(tmp_path, bom=True), out_root) == 0
    assert "画面：画平均线" in note_text(out_root)


def test_main_series_wrapper_uses_absolute_times(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_root = tmp_path / "out"
    assert run(make_lesson(tmp_path, tsx="<Episode ep={ep}/>"), out_root) == 0
    assert "片头1.5秒·无过渡" in capsys.readouterr().out
    assert "**0:01**" in note_text(out_root)  # 45/30 + 0.3 s


def test_main_falls_back_to_per_clip_storyboard(tmp_path: Path) -> None:
    lesson = make_lesson(tmp_path)
    (lesson / "讲解总表-第2集-移多补少-v1.md").write_text(
        "## 第 2 步 分镜（16:9）\n| 段 | 对白行 | 画面 |\n|---|---|---|\n"
        "| C01 开场 | 1–2 | 题目卡。第 2 句：打勾 |\n",
        encoding="utf-8",
    )
    out_root = tmp_path / "out"
    assert run(lesson, out_root) == 0
    note = note_text(out_root)
    assert "画面：题目卡。" in note and "画面：打勾" in note


def test_main_without_remotion_uses_relative_times(tmp_path: Path) -> None:
    out_root = tmp_path / "out"
    assert run(make_lesson(tmp_path, tsx=None), out_root) == 0
    note = note_text(out_root)
    assert "段内相对时间" in note and "**0:00**" in note


def test_main_removes_stale_outputs(tmp_path: Path) -> None:
    out_root = tmp_path / "out"
    stale = out_root / "四年级" / "Q11平均数II" / "notes" / "Q11平均数II-第2集-旧标题.md"
    stale.parent.mkdir(parents=True)
    stale.write_text("old", encoding="utf-8")
    assert run(make_lesson(tmp_path), out_root) == 0
    assert not stale.exists()


def test_main_missing_timing_fails_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lesson = make_lesson(tmp_path)
    for f in (lesson.parent.parent / "配音").rglob("timing.json"):
        f.unlink()
    out_root = tmp_path / "out"
    assert run(lesson, out_root) == 2
    assert "缺少配音 timing.json" in capsys.readouterr().err
    assert not out_root.exists()


def test_main_voice_name_overrides_folder_name(tmp_path: Path) -> None:
    """Q10 lives in 四年级-Q10相遇问题II but its voice folders say 行程问题II."""
    lesson = make_lesson(tmp_path)
    voice_root = lesson.parent.parent / "配音"
    (voice_root / "平均数II-第2集-移多补少-v1").rename(voice_root / "行程问题II-第2集-移多补少-v1")
    out_root = tmp_path / "out"
    assert run(lesson, out_root) == 2
    args = ["--lesson-dir", str(lesson), "--out-root", str(out_root), "--voice-name", "行程问题II"]
    assert bln.main(args) == 0
    assert "画面：画平均线" in note_text(out_root)


def test_main_rejects_bad_directory(tmp_path: Path) -> None:
    assert run(tmp_path / "不存在", tmp_path / "out") == 2
    bad = tmp_path / "随便的目录"
    bad.mkdir()
    assert run(bad, tmp_path / "out") == 2


def test_pause_cue_detection() -> None:
    assert bln._PAUSE_RE.search("先暂停，在草稿纸上画三列。")
    assert bln._PAUSE_RE.search("六十分是摊平得到的。暂停，先画图。")
    assert not bln._PAUSE_RE.search("这次不用暂停，直接说。")
    assert not bln._PAUSE_RE.search("别暂停，接着看。")


# ------------------------------------------------------------- extra videos


def test_plain_series_reads_its_cover_length(tmp_path: Path) -> None:
    tsx = tmp_path / "L8.tsx"
    tsx.write_text(
        "const COVER_FRAMES = Math.round(2 * G_FPS);\n<Series><Series.Sequence/></Series>",
        encoding="utf-8",
    )
    layout = bln.episode_wrapper(tsx)
    assert bln.layout_spec(layout).label == "片头2秒·无过渡"
    assert bln.clip_offsets([10, 20], layout) == pytest.approx([2.0, 12.0])
    tsx.write_text("<Series><Series.Sequence/></Series>", encoding="utf-8")
    assert bln.clip_offsets([10, 20], bln.episode_wrapper(tsx)) == pytest.approx([0.0, 10.0])


def add_extra_video(lesson: Path, title: str = "基础篇") -> dict:
    root = lesson.parent.parent
    (lesson / f"分镜脚本-{title}.md").write_text("## 怎么讲\n先分类。\n", encoding="utf-8")
    voice = root / "配音" / f"平均数II-{title}"
    voice.mkdir(parents=True)
    (voice / "timing.json").write_text(
        json.dumps(_timing({"C01": ["这一讲讲分类。"]}), ensure_ascii=False), encoding="utf-8"
    )
    out = root / "remotion" / "out" / "旧版"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{title}.mp4").write_bytes(b"x")
    src = root / "remotion" / "src" / "old"
    src.mkdir(parents=True, exist_ok=True)
    (src / f"{title}.tsx").write_text("<Series></Series>", encoding="utf-8")
    return {
        "标题": title,
        "讲解稿": f"分镜脚本-{title}.md",
        "配音": f"平均数II-{title}",
        "成片": f"旧版/{title}.mp4",
        "动画工程": f"old/{title}.tsx",
    }


def write_manifest(lesson: Path, items: list[dict]) -> None:
    (lesson / bln.EXTRA_MANIFEST).write_text(
        json.dumps({"视频": items}, ensure_ascii=False), encoding="utf-8"
    )


def test_extra_videos_are_built_first_and_named_by_title(tmp_path: Path) -> None:
    lesson = make_lesson(tmp_path)
    write_manifest(lesson, [add_extra_video(lesson)])
    out_root = tmp_path / "out"
    assert run(lesson, out_root) == 0
    folder = out_root / "四年级" / "Q11平均数II"
    note = (folder / "notes" / "Q11平均数II-基础篇.md").read_text(encoding="utf-8")
    assert note.startswith("# Q11平均数II · 基础篇（教学版）") and "第901集" not in note
    timelines = {
        p.stem: json.loads(p.read_text(encoding="utf-8"))
        for p in (folder / "timeline").glob("*.json")
    }
    extra, numbered = timelines["Q11平均数II-基础篇"], timelines["Q11平均数II-第2集-移多补少"]
    assert (extra["order"], extra["display"], extra["absolute_times"]) == (1, "基础篇.mp4", True)
    assert Path(extra["video"]).is_absolute()
    assert (numbered["order"], numbered["display"]) == (3, "第2集-移多补少.mp4")


def test_bad_extra_entries_stop_before_writing(tmp_path: Path) -> None:
    lesson = make_lesson(tmp_path)
    entry = add_extra_video(lesson)
    out_root = tmp_path / "out"
    write_manifest(lesson, [entry, dict(entry)])
    assert run(lesson, out_root) == 2  # duplicate title
    write_manifest(lesson, [{**entry, "成片": "旧版/没有.mp4"}])
    assert run(lesson, out_root) == 2
    write_manifest(lesson, [{**entry, "配音": ""}])
    assert run(lesson, out_root) == 2
    assert not out_root.exists()


def test_unvoiced_episodes_can_be_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Q05: 第1–6集 voiced, 第7集 not yet — build the voiced ones."""
    lesson = make_lesson(tmp_path)
    (lesson / "讲解总表-第7集-回顾总结-v1.md").write_text(SHEET, encoding="utf-8")
    out_root = tmp_path / "out"
    assert run(lesson, out_root) == 2
    args = ["--lesson-dir", str(lesson), "--out-root", str(out_root), "--skip-missing-voice"]
    assert bln.main(args) == 0
    assert "跳过第7集-回顾总结：还没有配音" in capsys.readouterr().out
    notes = sorted(p.name for p in (out_root / "四年级" / "Q11平均数II" / "notes").iterdir())
    assert notes == ["Q11平均数II-第2集-移多补少.md"]


def test_voice_video_and_animation_folders_can_be_moved(tmp_path: Path) -> None:
    lesson = make_lesson(tmp_path)
    root = lesson.parent.parent
    voices, src = tmp_path / "别处配音", tmp_path / "别处动画"
    (root / "配音").rename(voices)
    (root / "remotion" / "src" / "l11").rename(src)
    out_root = tmp_path / "out"
    assert run(lesson, out_root) == 2
    args = [
        "--lesson-dir", str(lesson), "--out-root", str(out_root),
        "--voice-root", str(voices), "--tsx-dir", str(src), "--video-dir", str(tmp_path / "片"),
    ]  # fmt: skip
    assert bln.main(args) == 0
    timeline = json.loads(
        next((out_root / "四年级" / "Q11平均数II" / "timeline").glob("*.json")).read_text(
            encoding="utf-8"
        )
    )
    assert timeline["absolute_times"] is True  # found Ep2.tsx in the moved folder


def test_grade_override_and_merged_lecture_names(tmp_path: Path) -> None:
    """X0203: code l0203, videos named 第2-3讲-…, folder grade written wrong."""
    lesson = make_lesson(tmp_path)
    root = lesson.parent.parent
    merged = lesson.with_name("三年级-X0203三角形")
    lesson.rename(merged)
    voice = root / "配音"
    (voice / "平均数II-第2集-移多补少-v1").rename(voice / "三角形-第2集-移多补少-v1")
    (root / "remotion" / "src" / "l11").rename(root / "remotion" / "src" / "l0203")
    out_dir = root / "remotion" / "out" / "三年级-X0203三角形"
    out_dir.mkdir(parents=True)
    (out_dir / "第2-3讲-三角形-第2集-移多补少-v1.mp4").write_bytes(b"")
    out_root = tmp_path / "out"
    args = ["--lesson-dir", str(merged), "--out-root", str(out_root), "--grade", "四年级"]
    assert bln.main(args) == 0
    folder = out_root / "四年级" / "X0203三角形"
    timeline = json.loads(next((folder / "timeline").glob("*.json")).read_text(encoding="utf-8"))
    assert (
        timeline["absolute_times"] is True
        and timeline["video"] == "第2-3讲-三角形-第2集-移多补少-v1.mp4"
    )
    note = next((folder / "notes").glob("*.md")).read_text(encoding="utf-8")
    assert "四年级" in note and "三年级" not in note

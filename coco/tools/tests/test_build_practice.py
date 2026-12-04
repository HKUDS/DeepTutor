from __future__ import annotations

import csv
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_practice as bp  # noqa: E402

DOC = """# Q10相遇问题II-教师版

## Exploration1 第1题

> 出处：x 第3页

**题目**

例题不该进练习

**答案**

1

## 知识点：课后练习

| 标题 | 对应例题 | 备注 |
| --- | --- | --- |
| Practice 1 | Exploration 1 | |
| Challenge 1 | Exploration 5 | |

## Practice 第1题

> 出处：Q10相遇问题II-教师版 第13页

**题目**

小明骑车的平均速度是 ______ 千米/时．

**答案**

36

**解析**

总路程÷总时间．
72 ÷ 2 = 36

<!-- 原件：p14.png -->
## Practice 第2题

**题目**

如图，求平均速度．

图：甲地到乙地上坡6千米

**答案**

（1）甲 5 千米/时
（2）乙 3 千米/时

**解析**

> 整理注：原书把单位写成了米，按千米理解。

见图．

## Challenge 第1题

**题目**

难题

**答案**

48

## Practice 第3题

**题目**

没有答案的题
"""


def _write(tmp_path: Path, text: str = DOC) -> Path:
    lesson = tmp_path / "四年级" / "Q10相遇问题II"
    (lesson / "materials").mkdir(parents=True)
    (lesson / "materials" / "Q10相遇问题II-教师版.md").write_text(text, encoding="utf-8")
    return lesson


def test_extracts_only_after_class_sections_in_order(tmp_path: Path) -> None:
    result = bp.extract(DOC, "Q10相遇问题II")
    assert [q.label for q in result.questions] == [
        "Practice 第1题",
        "Practice 第2题",
        "Challenge 第1题",
    ]
    first = result.questions[0]
    assert first.question == "小明骑车的平均速度是 ______ 千米/时．"
    assert first.answer == "36"
    assert first.explanation == "对应例题：Exploration1\n总路程÷总时间．\n72 ÷ 2 = 36"


def test_comments_and_source_lines_are_dropped_but_notes_kept() -> None:
    second = bp.extract(DOC, "Q10相遇问题II").questions[1]
    assert "原件" not in second.question and "出处" not in second.question
    assert "图：甲地到乙地上坡6千米" in second.question
    assert second.explanation.startswith("整理注：原书把单位写成了米")


def test_types_difficulty_and_tags() -> None:
    p1, p2, c1 = bp.extract(DOC, "Q10相遇问题II").questions
    assert (p1.kind, p1.difficulty) == ("填空", "中")
    assert p2.kind == "简答"  # multi-line answer
    assert c1.difficulty == "难"
    # One tag per question, the lesson: the bank's tag bar stays short.
    assert {p1.tags, p2.tags, c1.tags} == {("Q10相遇问题II",)}


def test_matching_example_goes_into_the_explanation() -> None:
    p1, p2, c1 = bp.extract(DOC, "Q10相遇问题II").questions
    assert p1.explanation.startswith("对应例题：Exploration1\n")
    assert c1.explanation.startswith("对应例题：Exploration5")
    assert "对应例题" not in p2.explanation  # not in the table


def test_missing_answer_is_reported_not_written() -> None:
    result = bp.extract(DOC, "Q10相遇问题II")
    assert any("Practice 第3题" in p and "答案" in p for p in result.problems)


def test_figure_without_description_is_a_warning() -> None:
    doc = "## Practice 第1题\n\n**题目**\n\n如图，求面积．\n\n**答案**\n\n12\n"
    result = bp.extract(doc, "Q")
    assert len(result.questions) == 1
    assert any("如图" in p for p in result.problems)


def test_main_writes_importable_csv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from deeptutor.services.practice.importing import preview

    lesson = _write(tmp_path)
    out_dir = tmp_path / "练习题"
    monkeypatch.setattr(sys, "argv", ["x", "--lesson-dir", str(lesson), "--out-dir", str(out_dir)])
    assert bp.main() == 0
    path = out_dir / "Q10相遇问题II-课后练习.csv"
    data = path.read_bytes()
    assert data.startswith("﻿".encode())  # Excel opens the Chinese correctly
    parsed = preview(data, path.name)
    assert parsed["errors"] == []
    assert [q["question_type"] for q in parsed["questions"]] == [
        "fill_blank",
        "short_answer",
        "fill_blank",
    ]
    with path.open(encoding="utf-8-sig", newline="") as handle:
        assert next(csv.reader(handle)) == list(bp.HEADER)


def test_main_errors_without_teacher_edition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lesson = tmp_path / "四年级" / "Q9"
    lesson.mkdir(parents=True)
    monkeypatch.setattr(sys, "argv", ["x", "--lesson-dir", str(lesson), "--out-dir", str(tmp_path)])
    assert bp.main() == 2


def test_sections_option_selects_other_parts() -> None:
    result = bp.extract(DOC, "Q", sections=("Exploration",))
    assert [q.label for q in result.questions] == ["Exploration1 第1题"]


CHOICE = """## Practice 第7题

**题目**

操场一圈是 ______ 米．

A. 300　　B. 350　　C. 400　　D. 450

**答案**

C．

<!-- 原件：p16.png -->
解析：100 × 4 = 400（米）

所以一圈是 400 米
"""


def test_choice_question_gets_options_and_answer_letter() -> None:
    (q,) = bp.extract(CHOICE, "Q10").questions
    assert q.kind == "单选" and q.answer == "C"
    assert q.options == ("300", "350", "400", "450")
    assert q.question == "操场一圈是 ______ 米．"


def test_explanation_written_inside_the_answer_moves_to_explanation() -> None:
    (q,) = bp.extract(CHOICE, "Q10").questions
    assert q.explanation == "100 × 4 = 400（米）\n所以一圈是 400 米"


def test_option_like_text_without_letter_answer_stays_fill_blank() -> None:
    doc = "## Practice 第1题\n\n**题目**\n\n求速度．\n\nA. 8　　B. 12\n\n**答案**\n\n12千米/时．\n"
    (q,) = bp.extract(doc, "Q").questions
    assert q.kind == "填空" and q.options == ()
    assert "A. 8" in q.question
    assert q.answer == "12千米/时"  # trailing full stop dropped


def test_choice_csv_imports_as_graded_single_choice(tmp_path: Path) -> None:
    from deeptutor.services.practice.answers import check_answer
    from deeptutor.services.practice.importing import preview

    path = tmp_path / "c.csv"
    bp.write_csv(path, bp.extract(CHOICE, "Q10").questions)
    (q,) = preview(path.read_bytes(), path.name)["questions"]
    assert q["question_type"] == "single_choice" and q["correct_answer"] == "C"
    assert check_answer(q, "C") is True and check_answer(q, "B") is False


WORKBOOK = """# Q03数形结合-练习册

## Practice 第1题

> 出处：练习册.pdf 第1页

**题目**

11个连续自然数的和是1870，其中最大的自然数是____。

**答案**

175

**解析**

1870÷11＋5＝175
"""

EXTENSION = """# Q03数形结合-拓展题

## 知识点：平方差公式

> 出处：拓展题 第1页

a²－b²＝(a＋b)(a－b)

## 第1题

**题目**

满足24²＋a²＝c²的非零自然数对(a,c)共有____对。

**答案**

7

## 第2题

**题目**

没有答案的题
"""


def test_workbook_keeps_its_practice_sections() -> None:
    result = bp.extract_from(WORKBOOK, "Q03数形结合", "练习册")
    (question,) = result.questions
    assert (question.label, question.answer, question.difficulty) == ("Practice 第1题", "175", "中")


def test_sheet_without_sections_is_all_practice() -> None:
    result = bp.extract_from(EXTENSION, "Q03数形结合", "拓展题")
    (question,) = result.questions  # 知识点 skipped, no-answer one reported
    assert question.label == "拓展题 第1题" and question.difficulty == "难"
    assert question.tags == ("Q03数形结合",)
    assert result.problems == ("拓展题 第2题：缺少答案，没有写进练习",)


def test_main_reads_the_chosen_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lesson = tmp_path / "四年级" / "Q03数形结合"
    materials = lesson / "materials"
    materials.mkdir(parents=True)
    (materials / "Q03数形结合-练习册.md").write_text(WORKBOOK, encoding="utf-8")
    (materials / "Q03数形结合-拓展题.md").write_text(EXTENSION, encoding="utf-8")
    args = ["x", "--lesson-dir", str(lesson), "--out-dir", str(tmp_path / "out")]
    monkeypatch.setattr(sys, "argv", [*args, "--from", "练习册", "拓展题"])
    assert bp.main() == 0
    out = capsys.readouterr().out
    assert "Q03数形结合-练习册.md：1 题" in out and "共 2 题" in out
    monkeypatch.setattr(sys, "argv", [*args, "--from", "教师版"])
    assert bp.main() == 2  # no 教师版 here

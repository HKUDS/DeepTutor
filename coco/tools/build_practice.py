"""Turn a lesson's 课后练习 (Practice / Challenge) into a practice-bank CSV.

The digitized 教师版 (digitize_materials.py) already holds every question as
``## Practice 第N题`` with **题目** / **答案** / **解析** blocks, so no model
is needed: this script copies them out, tags each one with its lesson,
starts its explanation with the lecture example it practises (from the
题目对应 table), and writes a CSV that the
learner imports on 「学习 → 练习」.

The lecture examples (Exploration, Extension) are left out by default: she
has just watched them being solved in the videos.

Usage (from the DeepTutor-CoCo root)::

    python -X utf8 coco/tools/build_practice.py ^
        --lesson-dir data/coco/lessons/四年级/Q10相遇问题II
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = REPO_ROOT / "data" / "coco" / "练习题"
DEFAULT_SECTIONS = ("Practice", "Challenge")
DIFFICULTY = {"Practice": "中", "Challenge": "难"}
OPTION_LETTERS = "ABCD"
HEADER = ("题目", "题型", "答案", "解析", "难度", "标签") + tuple(
    f"选项{letter}" for letter in OPTION_LETTERS
)
# Longer or multi-line answers are worked solutions: self-checked as 简答.
FILL_BLANK_MAX_CHARS = 40

HEADING = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
LABEL = re.compile(r"^(?P<section>[A-Za-z]+)\s*(?P<number>\d*)(?:\s*第(?P<question>\d+)题)?$")
FIELD = re.compile(r"^\*\*(题目|答案|解析)\*\*\s*$")
TABLE_ROW = re.compile(r"^\|\s*([A-Za-z]+)\s*(\d+)\s*\|\s*([A-Za-z]+)\s*(\d+)\s*\|")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# "A. 300　　B. 350" — one or more options on a line.
OPTION_LINE = re.compile(r"^[A-D][.．]\s*\S")
OPTION = re.compile(r"([A-D])[.．]\s*(.+?)(?=\s+[A-D][.．]|$)")
INLINE_EXPLANATION = re.compile(r"^解析[:：]\s*")
TRAILING_STOP = "．。."


@dataclass(frozen=True)
class Question:
    label: str
    question: str
    answer: str
    explanation: str
    kind: str
    difficulty: str
    tags: tuple[str, ...]
    options: tuple[str, ...] = ()

    def row(self) -> tuple[str, ...]:
        padded = self.options + ("",) * (len(OPTION_LETTERS) - len(self.options))
        return (
            self.question,
            self.kind,
            self.answer,
            self.explanation,
            self.difficulty,
            ",".join(self.tags),
        ) + padded


@dataclass(frozen=True)
class Extraction:
    questions: tuple[Question, ...]
    problems: tuple[str, ...]


def sections_of(document: str) -> list[tuple[str, str]]:
    """(heading, body) for every ``## `` section, in order."""
    heads = list(HEADING.finditer(document))
    return [
        (m.group(1), document[m.end() : heads[i + 1].start() if i + 1 < len(heads) else None])
        for i, m in enumerate(heads)
    ]


def correspondence(document: str) -> dict[tuple[str, int], str]:
    """``| Practice 1 | Exploration 1 |`` rows -> {("Practice", 1): "Exploration1"}."""
    table: dict[tuple[str, int], str] = {}
    for line in document.splitlines():
        m = TABLE_ROW.match(line.strip())
        if m:
            table[(m.group(1), int(m.group(2)))] = f"{m.group(3)}{m.group(4)}"
    return table


def clean(lines: list[str]) -> str:
    """Drop source/page comments and blank lines; unquote notes."""
    kept = []
    for line in COMMENT.sub("", "\n".join(lines)).splitlines():
        text = line.strip()
        if text.startswith(">"):
            text = text.lstrip(">").strip()
            if text.startswith("出处"):
                continue
        if text:
            kept.append(text)
    return "\n".join(kept)


def fields_of(body: str) -> dict[str, str]:
    fields: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in body.splitlines():
        m = FIELD.match(line.strip())
        if m:
            current = fields.setdefault(m.group(1), [])
        elif current is not None:
            current.append(line)
    return {name: clean(lines) for name, lines in fields.items()}


def split_options(question: str) -> tuple[str, dict[str, str]]:
    """Pull ``A. … B. …`` lines out of the question text: (stem, options)."""
    options: dict[str, str] = {}
    stem: list[str] = []
    for line in question.splitlines():
        if OPTION_LINE.match(line):
            options.update((key, text.strip()) for key, text in OPTION.findall(line))
        else:
            stem.append(line)
    return "\n".join(stem), options


def split_answer(answer: str) -> tuple[str, str]:
    """An answer block may carry its own "解析：…" lines: (answer, explanation)."""
    lines = answer.splitlines()
    for i, line in enumerate(lines):
        if INLINE_EXPLANATION.match(line):
            rest = [INLINE_EXPLANATION.sub("", line), *lines[i + 1 :]]
            return "\n".join(lines[:i]), "\n".join(x for x in rest if x)
    return answer, ""


def make_question(
    label: str, section: str, number: int, fields: dict[str, str], lesson: str, table: dict
) -> Question:
    answer, inline_explanation = split_answer(fields["答案"])
    answer = answer.rstrip(TRAILING_STOP).strip()
    example = table.get((section, number))
    # Which lecture example to rewatch goes in the explanation, not in a tag:
    # every lesson has an Exploration1, so as tags they mix lessons together.
    pointer = f"对应例题：{example}" if example else ""
    explanation = "\n".join(x for x in (pointer, inline_explanation, fields.get("解析", "")) if x)
    stem, options = split_options(fields["题目"])
    # Only a clean A, B, C… set whose answer is one of its letters is a choice question.
    is_choice = (
        len(options) >= 2
        and "".join(options) == OPTION_LETTERS[: len(options)]
        and answer in options
    )
    single_line = "\n" not in answer and len(answer) <= FILL_BLANK_MAX_CHARS
    return Question(
        label=label,
        question=stem if is_choice else fields["题目"],
        answer=answer,
        explanation=explanation,
        kind="单选" if is_choice else ("填空" if single_line else "简答"),
        difficulty=DIFFICULTY.get(section, "中"),
        tags=(lesson,),  # one tag: the bank's material filter covers the rest
        options=tuple(options.values()) if is_choice else (),
    )


def extract(document: str, lesson: str, sections: tuple[str, ...] = DEFAULT_SECTIONS) -> Extraction:
    table = correspondence(document)
    questions: list[Question] = []
    problems: list[str] = []
    for heading, body in sections_of(document):
        m = LABEL.match(heading)
        if not m or m.group("section") not in sections:
            continue
        section = m.group("section")
        number = int(m.group("question") or m.group("number") or 0)
        fields = fields_of(body)
        missing = [name for name in ("题目", "答案") if not fields.get(name)]
        if missing:
            problems.append(f"{heading}：缺少{'、'.join(missing)}，没有写进练习")
            continue
        question = make_question(heading, section, number, fields, lesson, table)
        if "如图" in question.question and "图：" not in question.question:
            problems.append(f"{heading}：题目说「如图」，但没有图的文字描述，做题时可能看不懂")
        questions.append(question)
    return Extraction(tuple(questions), tuple(problems))


def extract_from(
    document: str, lesson: str, source: str, sections: tuple[str, ...] = DEFAULT_SECTIONS
) -> Extraction:
    """Questions of one 整理稿 other than the 教师版 (练习册, 拓展题 …).

    A 练习册 keeps its Practice / Challenge sections, so those are taken as in
    the 教师版. A sheet without them (拓展题) is all practice: every section
    with a 题目 and an 答案 becomes a question; 知识点 sections are skipped.
    """
    if any(
        (m := LABEL.match(h)) and m.group("section") in sections for h, _ in sections_of(document)
    ):
        return extract(document, lesson, sections)
    questions: list[Question] = []
    problems: list[str] = []
    difficulty = "难" if "拓展" in source else "中"
    for heading, body in sections_of(document):
        fields = fields_of(body)
        if not fields.get("题目"):
            continue
        if not fields.get("答案"):
            problems.append(f"{source} {heading}：缺少答案，没有写进练习")
            continue
        digits = re.findall(r"\d+", heading)
        question = make_question(
            heading, source, int(digits[-1]) if digits else 0, fields, lesson, {}
        )
        questions.append(
            Question(
                **{**question.__dict__, "label": f"{source} {heading}", "difficulty": difficulty}
            )
        )
    return Extraction(tuple(questions), tuple(problems))


def named_sources(lesson_dir: Path, names: list[str]) -> list[tuple[str, Path]]:
    """``练习册`` -> (练习册, materials/<讲名>-练习册.md); every name must exist."""
    found, missing = [], []
    for name in names:
        path = lesson_dir / "materials" / f"{lesson_dir.name}-{name}.md"
        (found if path.is_file() else missing).append((name, path))
    if missing:
        listed = "、".join(p.name for _, p in missing)
        raise FileNotFoundError(f"materials 里没有 {listed}，请先在第 2 步整理")
    return found


def teacher_edition(lesson_dir: Path) -> Path:
    found = sorted((lesson_dir / "materials").glob("*-教师版.md"))
    if not found:
        raise FileNotFoundError(f"{lesson_dir / 'materials'} 里没有 *-教师版.md，请先整理教师版")
    return found[0]


def write_csv(path: Path, questions: tuple[Question, ...]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        writer.writerows(q.row() for q in questions)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lesson-dir", type=Path, required=True, help="这一讲的教学版目录")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="CSV 放哪里")
    parser.add_argument(
        "--sections",
        nargs="+",
        default=list(DEFAULT_SECTIONS),
        help="要哪些部分，默认 Practice Challenge",
    )
    parser.add_argument(
        "--from",
        dest="sources",
        nargs="+",
        default=[],
        help="从哪些整理稿出题（如 练习册 拓展题），默认教师版",
    )
    args = parser.parse_args()
    lesson_dir = args.lesson_dir.resolve()
    sections = tuple(args.sections)
    try:
        if args.sources:
            questions: list[Question] = []
            problems: list[str] = []
            for name, path in named_sources(lesson_dir, args.sources):
                text = path.read_text(encoding="utf-8")
                part = (
                    extract(text, lesson_dir.name, sections)
                    if name == "教师版"
                    else extract_from(text, lesson_dir.name, name, sections)
                )
                print(f"{path.name}：{len(part.questions)} 题")
                questions += part.questions
                problems += part.problems
            result = Extraction(tuple(questions), tuple(problems))
            where = "、".join(args.sources)
        else:
            source = teacher_edition(lesson_dir)
            result = extract(source.read_text(encoding="utf-8"), lesson_dir.name, sections)
            where = source.name
        if not result.questions:
            raise ValueError(f"{where} 里没有找到可以做练习的题")
    except (ValueError, FileNotFoundError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    out = args.out_dir / f"{lesson_dir.name}-课后练习.csv"
    write_csv(out, result.questions)
    for question in result.questions:
        print(
            f"✓ {question.label}（{question.kind}·{question.difficulty}）答案：{question.answer[:20]}"
        )
    for problem in result.problems:
        print(f"注意：{problem}")
    print(f"共 {len(result.questions)} 题，写到 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

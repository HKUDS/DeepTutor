"""Literal underscores and stars must survive the Word (DOCX) inline pass.

Fill-in blanks (``_____``), spaced operators (``2 * 3 * 4``), intraword
multiplication (``2*3*4``), and intraword underscores (``snake_case_word``)
must stay as typed. At the same time, Notes editor bold patterns such as
``** 重点 **`` and ``**Note: **`` must continue to export as bold text.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from deeptutor.co_writer.docx_converter import _add_inline_runs


class _FakeRun:
    def __init__(self, text: str) -> None:
        self.text = text
        self.italic: bool | None = None
        self.bold: bool | None = None
        self.font = SimpleNamespace(name=None, strike=None)


class _FakeParagraph:
    def __init__(self) -> None:
        self.runs: list[_FakeRun] = []

    def add_run(self, text: str = "") -> _FakeRun:
        run = _FakeRun(text)
        self.runs.append(run)
        return run


def test_intraword_underscores_are_literal() -> None:
    paragraph = _FakeParagraph()

    _add_inline_runs(paragraph, "use snake_case_word and 中_英_文 please")

    assert "".join(run.text for run in paragraph.runs) == "use snake_case_word and 中_英_文 please"
    assert not any(run.italic for run in paragraph.runs)


def test_word_bounded_underscore_still_italic() -> None:
    paragraph = _FakeParagraph()

    _add_inline_runs(paragraph, "a _word_ here")

    assert any(run.italic and run.text == "word" for run in paragraph.runs)


def _render(text: str) -> tuple[str, list[_FakeRun]]:
    paragraph = _FakeParagraph()
    _add_inline_runs(paragraph, text)
    return "".join(run.text for run in paragraph.runs), paragraph.runs


@pytest.mark.parametrize(
    "markdown",
    [
        "Name: _____",
        "2 * 3 * 4 = 24",
        "The capital of France is ____ and of Italy is ____.",
        "2*3*4",
        "a*b*c",
        "2 *** 3 *** 4",
        "Fill _ and _ here",
        "答案__和__。",
        "_ + _ = __ + __",
        "填空（_）和（_）",
    ],
)
def test_literal_underscores_and_spaced_or_intraword_stars_stay_literal(
    markdown: str,
) -> None:
    text, runs = _render(markdown)

    assert text == markdown
    assert not any(run.bold or run.italic or run.font.strike for run in runs)


@pytest.mark.parametrize(
    ("markdown", "expected_text", "bold_runs"),
    [
        ("**注意：**请先阅读题目。", "注意：请先阅读题目。", ["注意："]),
        (
            "** 重点 **内容，请看**注意**",
            " 重点 内容，请看注意",
            [" 重点 ", "注意"],
        ),
        (
            "- [ ] ** 重点 **内容，请看**注意**",
            "- [ ]  重点 内容，请看注意",
            [" 重点 ", "注意"],
        ),
        ("__姓名：______ 班级", "姓名：____ 班级", ["姓名："]),
        ("这是**“重点”**内容", "这是“重点”内容", ["“重点”"]),
        ("**Note: **read the question first.", "Note: read the question first.", ["Note: "]),
        ("**Question 1.**Solve x", "Question 1.Solve x", ["Question 1."]),
    ],
)
def test_notes_editor_bold_patterns_still_export(
    markdown: str, expected_text: str, bold_runs: list[str]
) -> None:
    text, runs = _render(markdown)

    assert text == expected_text
    assert [run.text for run in runs if run.bold] == bold_runs
    assert not any(run.italic for run in runs)


def test_spaced_stars_do_not_swallow_later_italic_text() -> None:
    text, runs = _render("What is 2 * 3 * 4? *Multiply*.")

    assert text == "What is 2 * 3 * 4? Multiply."
    assert [(run.text, bool(run.italic)) for run in runs if run.italic] == [("Multiply", True)]


def test_cjk_star_emphasis_still_works() -> None:
    text, runs = _render("这是*重点*内容")

    assert text == "这是重点内容"
    assert [run.text for run in runs if run.italic] == ["重点"]


def test_blank_runs_next_to_punctuation_do_not_eat_later_emphasis() -> None:
    text, runs = _render("Fill __. __Hint__ and Fill _. _Hint_")

    assert text == "Fill __. Hint and Fill _. Hint"
    assert [
        (run.text, bool(run.bold), bool(run.italic)) for run in runs if run.bold or run.italic
    ] == [("Hint", True, False), ("Hint", False, True)]


def test_standard_inline_styles_are_unchanged() -> None:
    text, runs = _render("**bold** *italic* ***both*** __also bold__ ~~old~~")

    assert text == "bold italic both also bold old"
    styled = [
        (run.text, bool(run.bold), bool(run.italic), bool(run.font.strike))
        for run in runs
        if run.bold or run.italic or run.font.strike
    ]
    assert styled == [
        ("bold", True, False, False),
        ("italic", False, True, False),
        ("both", True, True, False),
        ("also bold", True, False, False),
        ("old", False, False, True),
    ]


def test_adjacent_bold_and_italic_runs_still_parse() -> None:
    text, runs = _render("**bold***italic* and *italic***bold**")

    assert text == "bolditalic and italicbold"
    assert [
        (run.text, bool(run.bold), bool(run.italic)) for run in runs if run.bold or run.italic
    ] == [
        ("bold", True, False),
        ("italic", False, True),
        ("italic", False, True),
        ("bold", True, False),
    ]


def test_reporter_cases_export_to_word() -> None:
    pytest.importorskip("docx")
    from io import BytesIO

    from docx import Document

    from deeptutor.co_writer.docx_converter import markdown_to_docx

    markdown = "\n\n".join(
        [
            "Name: _____",
            "2 * 3 * 4 = 24",
            "The capital of France is ____ and of Italy is ____.",
            "2*3*4",
            "2 *** 3 *** 4",
            "Fill _ and _ here",
            "答案__和__。",
        ]
    )
    document = Document(BytesIO(markdown_to_docx(markdown)))

    assert [paragraph.text for paragraph in document.paragraphs] == markdown.split("\n\n")
    assert not any(
        run.bold or run.italic for paragraph in document.paragraphs for run in paragraph.runs
    )

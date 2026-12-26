"""LaTeX math must reach the Word export, and come back from it, unchanged.

The converter read formulas as Markdown: ``}_{1} = \\hat{x}_`` became italic
and lost its underscores, ``\\\\`` became one backslash, ``\\(x\\)`` lost its
delimiters, and a ``- x`` line inside a ``$$`` block became a bullet.
"""

from __future__ import annotations

from io import BytesIO

import docx
import pytest

from deeptutor.co_writer.docx_converter import docx_to_markdown, markdown_to_docx


def _paragraphs(markdown: str) -> list:
    return docx.Document(BytesIO(markdown_to_docx(markdown))).paragraphs


@pytest.mark.parametrize(
    "markdown",
    [
        r"The estimate $\hat{y}_{1} = \hat{x}_{2}$ holds.",
        r"The product $a*b*c$ and the norm $\|x\|$.",
        r"Inline \(a_{i}\,b\) and $$\hat{a}_{1} + \hat{b}_{2}$$ display.",
        r"\[ \frac{a}{b} = \hat{c}_{1} \, \hat{d}_{2} \]",
        "$$\n\\begin{bmatrix} a & b \\\\ c & d \\end{bmatrix}\n$$",
        "$$\nx\n- y\n= z_1 * z_2 * z_3\n$$",
        "\\[\n\\sum_{i} x_{i} \\\\\n# y\n\\]",
        r"# On $\hat{y}_{1} = \hat{x}_{2}$",
    ],
)
def test_math_is_literal_in_word_and_round_trips(markdown: str) -> None:
    (paragraph,) = _paragraphs(markdown)

    assert paragraph.text == markdown.removeprefix("# ")
    assert not any(run.italic or run.bold for run in paragraph.runs)
    assert docx_to_markdown(markdown_to_docx(markdown)) == markdown


def test_math_in_a_table_cell_only_undoes_the_pipe_escape() -> None:
    markdown = "| Norm | Rows |\n| --- | --- |\n| $\\|x\\|_{2}$ | $a \\\\ b\\_c$ |"
    data = markdown_to_docx(markdown)

    (table,) = docx.Document(BytesIO(data)).tables
    assert [cell.text for cell in table.rows[1].cells] == ["$|x|_{2}$", r"$a \\ b\_c$"]
    assert docx_to_markdown(data) == markdown


@pytest.mark.parametrize(
    ("markdown", "text", "italic"),
    [
        ("From $5 *up* to $6", "From $5 up to $6", ["up"]),
        ("Pay $5 or *$6* now", "Pay $5 or $6 now", ["$6"]),
        ("Run `$a` and *then* `$b`", "Run $a and then $b", ["then"]),
        (r"\$a *b* c\$", r"\$a b c\$", ["b"]),
        (r"See \[note 1\] and *more*", "See [note 1] and more", ["more"]),
        ("\\[long\nnote\\]", "[long", []),
        ("$$\n\n*a* b", "$$", []),
    ],
)
def test_prose_next_to_dollars_and_brackets_is_still_markdown(
    markdown: str, text: str, italic: list[str]
) -> None:
    paragraph = _paragraphs(markdown)[0]

    assert paragraph.text == text
    assert [run.text for run in paragraph.runs if run.italic] == italic


def test_word_table_with_latex_norm_keeps_column_boundaries() -> None:
    document = docx.Document()
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Norm"
    table.cell(0, 1).text = "Other"
    table.cell(1, 0).text = r"$\|x\|$"
    table.cell(1, 1).text = "ok"
    source = BytesIO()
    document.save(source)

    markdown = docx_to_markdown(source.getvalue())
    (result,) = docx.Document(BytesIO(markdown_to_docx(markdown))).tables
    assert [cell.text for cell in result.rows[1].cells] == [r"$\|x\|$", "ok"]

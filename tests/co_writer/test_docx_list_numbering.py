"""Numbered lists must show the numbers of the Markdown source in Word.

Every item used the numbering of the ``List Number`` style, which is one list
for the whole document: the second list went on at 4 instead of 1.
"""

from __future__ import annotations

from collections import Counter
from io import BytesIO

import docx
from docx.oxml.ns import qn
import pytest

from deeptutor.co_writer.docx_converter import docx_to_markdown, markdown_to_docx


def _shown_numbers(markdown: str) -> list[str]:
    """Return the numbered paragraphs as Word shows them, such as ``"2. Text"``."""
    document = docx.Document(BytesIO(markdown_to_docx(markdown)))
    definitions = {
        num.numId: num for num in document.part.numbering_part.element.findall(qn("w:num"))
    }
    counters: Counter[int] = Counter()
    started: set[int] = set()
    shown = []
    for paragraph in document.paragraphs:
        if not paragraph.style.name.startswith("List Number"):
            continue
        p_pr = paragraph._p.pPr
        num_pr = p_pr.numPr if p_pr.numPr is not None else paragraph.style.element.pPr.numPr
        num = definitions[num_pr.numId.val]
        # Lists with the same abstract definition share one counter, which an
        # override resets when the list is used for the first time.
        counter = num.abstractNumId.val
        override = num.find(f"{qn('w:lvlOverride')}/{qn('w:startOverride')}")
        if override is not None and num.numId not in started:
            counters[counter] = int(override.get(qn("w:val"))) - 1
        started.add(num.numId)
        counters[counter] += 1
        shown.append(f"{counters[counter]}. {paragraph.text}")
    return shown


@pytest.mark.parametrize(
    "separator",
    [
        "# Next",
        "Some text.",
        "- bullet",
        "---",
        "| a |\n| --- |\n| b |",
        "```\ncode\n```",
        "> quote",
    ],
)
def test_a_new_list_starts_again(separator: str) -> None:
    markdown = f"1. a\n2. b\n\n{separator}\n\n1. c\n2. d"

    assert _shown_numbers(markdown) == ["1. a", "2. b", "1. c", "2. d"]


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("1. a\n2. b", ["1. a", "2. b"]),
        # Markdown counts from the first number, so a list may repeat "1.".
        ("1. a\n1. b\n\n1. c", ["1. a", "2. b", "3. c"]),
        ("3. a\n4. b", ["3. a", "4. b"]),
        ("0. a\n1. b", ["0. a", "1. b"]),
        ("1) a\n\ntext\n\n1) b", ["1. a", "1. b"]),
        # A list that goes on after a paragraph or a code block.
        ("1. a\n\n```\ncode\n```\n\n2. b", ["1. a", "2. b"]),
        ("1. a\n\n   more\n\n1. b", ["1. a", "2. b"]),
        ("1. a\nmore\n1. b", ["1. a", "2. b"]),
        ("1. a\n   ```\n   code\n   ```\n1. b", ["1. a", "2. b"]),
        ("1. a\n   - x\n1. b", ["1. a", "2. b"]),
        # Nested lists start again under each item and do not disturb the outer list.
        (
            "1. a\n   1. x\n   2. y\n2. b\n   1. z\n3. c",
            ["1. a", "1. x", "2. y", "2. b", "1. z", "3. c"],
        ),
        (
            "1. a\n  1. b\n    1. c\n      1. d\n      2. e\n    2. f\n  2. g\n2. h",
            ["1. a", "1. b", "1. c", "1. d", "2. e", "2. f", "2. g", "2. h"],
        ),
        ("- a\n  1. x\n- b\n  1. y", ["1. x", "1. y"]),
        (
            "1. a\n    1. b\n        1. c\n        2. d\n2. e",
            ["1. a", "1. b", "1. c", "2. d", "2. e"],
        ),
    ],
)
def test_list_numbers_match_the_markdown(markdown: str, expected: list[str]) -> None:
    assert _shown_numbers(markdown) == expected


def test_a_number_too_long_for_a_list_stays_text() -> None:
    document = docx.Document(BytesIO(markdown_to_docx("202612301530. Backup")))

    assert [paragraph.text for paragraph in document.paragraphs] == ["202612301530. Backup"]


def test_exported_lists_are_still_lists_on_import() -> None:
    markdown = "1. a\n\ntext\n\n1. b\n\n- c"

    assert docx_to_markdown(markdown_to_docx(markdown)) == markdown

"""Whitespace at the edge of a formatted Word run stays outside the Markdown markers.

Word often bolds a word together with the space after it. Wrapping the run as is gave
``**Hello **world``, and CommonMark does not treat a closing ``**`` after a space as
emphasis, so the imported text showed literal asterisks. The same happened to italic,
bold-italic and strikethrough runs, and a formatted run of only spaces became ``** **``.
"""

from __future__ import annotations

import io

from docx import Document
import pytest

from deeptutor.co_writer.docx_converter import docx_to_markdown


def _paragraph_markdown(runs: list[tuple[str, dict[str, bool]]]) -> str:
    document = Document()
    paragraph = document.add_paragraph()
    for text, style in runs:
        run = paragraph.add_run(text)
        run.bold = style.get("bold")
        run.italic = style.get("italic")
        run.font.strike = style.get("strike")
    buffer = io.BytesIO()
    document.save(buffer)
    return docx_to_markdown(buffer.getvalue()).strip()


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([("Hello ", {"bold": True}), ("world", {})], "**Hello** world"),
        ([("Note: ", {"italic": True}), ("x", {})], "*Note:* x"),
        ([("a", {}), (" both ", {"bold": True, "italic": True}), ("b", {})], "a ***both*** b"),
        ([("old ", {}), ("price ", {"strike": True}), ("new", {})], "old ~~price~~ new"),
        ([("say", {}), (" lead", {"bold": True})], "say **lead**"),
        ([("gap", {}), ("  ", {"bold": True}), ("here", {})], "gap  here"),
        ([("plain ", {}), ("word", {"bold": True})], "plain **word**"),
    ],
)
def test_run_whitespace_stays_outside_emphasis_markers(runs, expected) -> None:
    assert _paragraph_markdown(runs) == expected

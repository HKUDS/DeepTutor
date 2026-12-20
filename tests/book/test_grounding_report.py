"""Coverage gate: strict source_heading coverage vs literal mention coverage."""

from __future__ import annotations

from deeptutor.book.grounding import compute_page_grounding, norm_heading
from deeptutor.book.models import (
    Block,
    BlockType,
    Chapter,
    Page,
    SourceSection,
)


def _chapter() -> Chapter:
    return Chapter(
        id="ch_g",
        title="Test chapter",
        source_page_start=1,
        source_page_end=3,
        source_sections=[
            SourceSection(title="Alpha", page=1, page_end=1),
            SourceSection(title="Beta", page=2, page_end=2),
            SourceSection(title="Gamma", page=3, page_end=3),
        ],
    )


def _page(headings: list[str], body: str) -> Page:
    subsections = [{"heading": h, "body": body, "source_heading": h} for h in headings]
    block = Block(
        type=BlockType.SECTION,
        payload={"format": "section", "subsections": subsections},
    )
    return Page(id="pg_g", book_id="bk_g", chapter_id="ch_g", blocks=[block])


def test_heading_normalization_drops_appended_page_suffix() -> None:
    assert norm_heading("How Self-Attention Works (p.96)") == "How Self-Attention Works"
    assert norm_heading("Alpha") == "Alpha"


def test_gate_missing_is_union_of_heading_coverage_and_literal_mention() -> None:
    page = _page(["Alpha"], "这里正文顺带提到了 Gamma 这个概念。")
    report = compute_page_grounding(_chapter(), page, None)
    # strict source_heading only sees Alpha
    assert report["covered"] == "1/3"
    assert report["missing_sections"] == ["Beta", "Gamma"]
    # Gamma is mentioned in the body, Beta is absent everywhere
    assert report["mention_missing_sections"] == ["Beta"]
    assert report["gate_missing_sections"] == ["Beta"]

    page2 = _page(["Alpha"], "正文提到 Beta 与 Gamma。")
    report2 = compute_page_grounding(_chapter(), page2, None)
    assert report2["gate_missing_sections"] == []
    assert report2["gate_coverage"] == 1.0


def test_gate_reports_zero_citation_errors_without_evidence() -> None:
    """No evidence means no citation check is possible (only coverage)."""
    report = compute_page_grounding(_chapter(), _page(["Alpha"], "x"), None)
    assert report["citations"] == 0
    assert report["citation_errors"] == 0

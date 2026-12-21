"""The source's own PDF bookmarks are a better chapter list than an LLM guess."""

from __future__ import annotations

from deeptutor.book import source_outline
from deeptutor.book.models import SourceChunk, SourceOutlineItem
from deeptutor.book.source_outline import _select_chapter_entries, source_outline_from_chunks


def _book_rows() -> list[tuple[int, str, int]]:
    rows = [
        (1, "Preface", 6),
        (1, "I. The Anatomy of an AI Agent", 14),
    ]
    rows += [(1, f"{n}. Chapter {n}", 10 + n) for n in range(1, 11)]
    rows += [
        (1, "II. Specialized Agents", 380),
        (1, "Afterword", 548),
        (1, "Index", 549),
        (1, "About the Authors", 583),
    ]
    return rows


def test_numbered_bookmarks_become_the_chapter_outline() -> None:
    chosen = _select_chapter_entries(_book_rows())

    assert [title for title, _ in chosen] == [f"{n}. Chapter {n}" for n in range(1, 11)]
    assert chosen[0][1] == 11
    # The Roman part heading and front/back matter are not chapters.
    assert "Preface" not in {title for title, _ in chosen}


def test_subsection_numbers_do_not_double_the_chapter_list() -> None:
    rows = [
        (1, "1. First", 1),
        (1, "2. Second", 5),
        (2, "1.1 Example", 2),
        (2, "2.1 Example", 6),
    ]
    assert [title for title, _ in _select_chapter_entries(rows)] == ["1. First", "2. Second"]


def test_unnumbered_top_level_headings_are_a_conservative_fallback() -> None:
    rows = [
        (1, "Preface", 1),
        (1, "Introduction", 3),
        (1, "Algebra", 9),
        (1, "Geometry", 20),
        (1, "Index", 30),
    ]
    assert [title for title, _ in _select_chapter_entries(rows)] == [
        "Introduction",
        "Algebra",
        "Geometry",
    ]


def test_unusable_material_returns_no_outline() -> None:
    assert _select_chapter_entries([]) == []
    assert _select_chapter_entries([(1, "Preface", 1), (1, "Index", 9)]) == []
    assert _select_chapter_entries([(1, "1. Only one", 1)]) == []


def test_pdf_outline_is_read_from_the_source_metadata(tmp_path, monkeypatch) -> None:
    pdf = tmp_path / "source.pdf"
    pdf.write_bytes(b"%PDF")
    outline = [SourceOutlineItem(title="1. Introduction", anchor="p.15")]
    monkeypatch.setattr(source_outline, "read_pdf_outline", lambda path: outline)
    chunk = SourceChunk(source="kb", metadata={"source": str(pdf)})

    assert source_outline_from_chunks([chunk]) == outline


def test_non_pdf_or_missing_sources_do_not_raise(tmp_path, monkeypatch) -> None:
    missing = SourceChunk(source="kb", metadata={"source": str(tmp_path / "gone.pdf")})
    other = SourceChunk(source="kb", metadata={"source": str(tmp_path / "notes.md")})

    assert source_outline_from_chunks([missing, other]) == []
    assert source_outline_from_chunks([SourceChunk(source="kb")]) == []

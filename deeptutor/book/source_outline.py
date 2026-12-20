"""Read a source document's own chapter outline for the book spine.

The retrieval sweep is topic-driven: the one page that lists every chapter is
not reliably similar to any topic query, so it may never enter the summary
chunks. A PDF already carries its outline as bookmarks; that is the document
owner's own statement of its chapter list, which is exactly what a spine
asking to "keep the source's chapters" needs.

The extraction is deliberately conservative. It only returns an outline when
the bookmarks clearly look like a chapter list (numbered chapter entries, or
otherwise at least two top-level content entries after front/back matter is
removed). Anything else returns an empty list so the caller can fall back to
the model-derived ``source_outline`` instead of pinning a bad structure.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
import re

from .models import SourceChunk, SourceOutlineItem

_NUMBERED_CHAPTER = re.compile(
    r"^\s*(?:chapter\s+|ch\.\s*)?(?P<number>\d+)\s*(?:[.):\-–—]\s*|\s+\S)",
    re.IGNORECASE,
)
_FRONT_BACK_MATTER = re.compile(
    r"^\s*(?:preface|foreword|acknowledg(?:e)?ments?|dedication|copyright|"
    r"table of contents|contents|index|bibliography|references|"
    r"about the author|afterword|appendix|glossary)\b",
    re.IGNORECASE,
)
_PART_HEADING = re.compile(r"^\s*(?:part\s+)?[IVXLC]+\s*[.:\-–—]?\s", re.IGNORECASE)


def _select_chapter_entries(
    rows: list[tuple[int, str, int]],
) -> list[tuple[str, int]]:
    """Pick chapter-level ``(title, page)`` pairs out of a PDF's TOC rows."""
    valid = [
        (level, title.strip(), page)
        for level, title, page in rows
        if title.strip() and level >= 1 and page >= 1
    ]
    if len(valid) < 2:
        return []

    numbered = [row for row in valid if _NUMBERED_CHAPTER.match(row[1])]
    if len(numbered) >= 2:
        # Use the shallowest numbered depth: "1.1 ..." subsection numbers would
        # otherwise double the chapter list.
        number_level = min(level for level, _, _ in numbered)
        chosen = [(title, page) for level, title, page in numbered if level == number_level]
        if len(chosen) >= 2:
            return chosen

    top_level = min(level for level, _, _ in valid)
    fallback = [
        (title, page)
        for level, title, page in valid
        if level == top_level
        and not _FRONT_BACK_MATTER.match(title)
        and not _PART_HEADING.match(title)
    ]
    return fallback if len(fallback) >= 2 else []


def read_pdf_outline(path: str | Path) -> list[SourceOutlineItem]:
    """The chapter list from a PDF's bookmarks, or ``[]`` when unavailable."""
    try:
        import pymupdf

        with pymupdf.open(str(path)) as doc:
            toc = doc.get_toc(simple=True) or []
    except Exception:
        return []

    rows: list[tuple[int, str, int]] = []
    for row in toc:
        if not isinstance(row, (list, tuple)) or len(row) < 3:
            continue
        try:
            rows.append((int(row[0]), str(row[1] or ""), int(row[2])))
        except (TypeError, ValueError):
            continue
    return [
        SourceOutlineItem(title=title[:200], anchor=f"p.{page}")
        for title, page in _select_chapter_entries(rows)
    ]


def source_outline_from_chunks(chunks: Iterable[SourceChunk]) -> list[SourceOutlineItem]:
    """Try each distinct local PDF represented in the retrieved chunks."""
    seen: set[str] = set()
    for chunk in chunks:
        source = str((chunk.metadata or {}).get("source") or "").strip()
        if not source or source in seen:
            continue
        seen.add(source)
        path = Path(source)
        if path.suffix.lower() != ".pdf" or not path.is_file():
            continue
        outline = read_pdf_outline(path)
        if outline:
            return outline
        if len(seen) >= 4:
            break
    return []


__all__ = ["read_pdf_outline", "source_outline_from_chunks"]

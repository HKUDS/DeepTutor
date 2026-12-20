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
    """The chapter list from a PDF's bookmarks, or ``[]`` when unavailable.

    Besides the chapter-level list the PDF bookmarks usually carry the book's
    own section headings. Those are kept as ``children`` (with page spans) so
    downstream planning can see the source's actual structure instead of
    guessing it from a chapter title.
    """
    rows: list[tuple[int, str, int]] = []
    page_count = 0
    try:
        import pymupdf

        with pymupdf.open(str(path)) as doc:
            page_count = int(getattr(doc, "page_count", 0) or 0)
            toc = doc.get_toc(simple=True) or []
            for row in toc:
                if not isinstance(row, (list, tuple)) or len(row) < 3:
                    continue
                try:
                    rows.append((int(row[0]), str(row[1] or ""), int(row[2])))
                except (TypeError, ValueError):
                    continue
    except Exception:
        rows = []

    if not rows:
        rows, page_count = _read_toc_with_pypdf(Path(path), page_count)
    if not rows:
        return []
    return _outline_items_from_rows(rows, page_count=page_count)


def _read_toc_with_pypdf(path: Path, page_count: int) -> tuple[list[tuple[int, str, int]], int]:
    """Fallback for environments without pymupdf (pypdf is already required)."""
    try:
        import pypdf

        reader = pypdf.PdfReader(str(path))
        page_count = page_count or len(reader.pages)
        rows: list[tuple[int, str, int]] = []

        def walk(items: object, level: int = 1) -> None:
            if not isinstance(items, list):
                return
            for item in items:
                if isinstance(item, list):
                    walk(item, level + 1)
                    continue
                title = str(getattr(item, "title", "") or "").strip()
                try:
                    page = int(reader.get_destination_page_number(item)) + 1
                except Exception:
                    continue
                if title and page > 0:
                    rows.append((level, title, page))

        walk(reader.outline)
        return rows, page_count
    except Exception:
        return [], page_count


def _outline_items_from_rows(
    rows: list[tuple[int, str, int]], *, page_count: int = 0
) -> list[SourceOutlineItem]:
    """Turn (level, title, page) bookmark rows into an outline tree.

    Chapter selection reuses :func:`_select_chapter_entries` so the existing
    conservative rules (numbered chapters first, front/back matter excluded)
    stay intact. Page ranges come from the next chapter's start; sub-headings
    are the rows deeper than the chapter, kept with their own page spans.
    """
    chosen = _select_chapter_entries(rows)
    if not chosen:
        return []

    by_title_page: dict[tuple[str, int], list[int]] = {}
    for level, title, page in rows:
        by_title_page.setdefault((title.strip(), page), []).append(level)
    chapter_levels: list[int] = []
    for title, page in chosen:
        levels = by_title_page.get((title.strip(), page), [1])
        chapter_levels.append(min(levels))

    # A next chapter page bounds its predecessor. The last chapter ends before
    # the next top-level back-matter entry (Afterword / Index / Appendix), or
    # at page_count when the book gives us nothing better.
    boundaries: list[int] = []
    for i, (_title, page) in enumerate(chosen):
        if i + 1 < len(chosen):
            boundaries.append(max(page, chosen[i + 1][1] - 1))
            continue
        following = [
            row_page
            for level, t, row_page in rows
            if row_page > page and level <= chapter_levels[i] and _FRONT_BACK_MATTER.match(t)
        ]
        if following:
            boundaries.append(max(page, min(following) - 1))
        elif page_count and page_count >= page:
            boundaries.append(page_count)
        else:
            boundaries.append(max(page, page))

    items: list[SourceOutlineItem] = []
    for i, (title, page) in enumerate(chosen):
        end = boundaries[i]
        level = chapter_levels[i]
        child_rows = [
            (row_level, row_title, row_page)
            for row_level, row_title, row_page in rows
            if row_level > level and page <= row_page <= end
        ]
        child_rows.sort(key=lambda row: row[2])
        deduped: list[tuple[int, str, int]] = []
        seen_children: set[tuple[str, int]] = set()
        for row_level, row_title, row_page in child_rows:
            key = (row_title.strip(), row_page)
            if key in seen_children:
                continue
            seen_children.add(key)
            deduped.append((row_level, row_title.strip(), row_page))
        children: list[SourceOutlineItem] = []
        for j, (child_level, child_title, child_page) in enumerate(deduped):
            child_end = deduped[j + 1][2] - 1 if j + 1 < len(deduped) else end
            children.append(
                SourceOutlineItem(
                    title=child_title[:200],
                    anchor=f"p.{child_page}",
                    page=child_page,
                    page_end=max(child_page, child_end),
                    level=child_level,
                )
            )
        items.append(
            SourceOutlineItem(
                title=title[:200],
                anchor=f"p.{page}",
                page=page,
                page_end=max(page, end),
                children=children,
            )
        )
    return items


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


def anchor_page(anchor: str) -> int:
    """Extract the 1-based page from an outline anchor such as ``"p. 15"``."""
    match = re.search(r"p\.?\s*(\d+)", str(anchor or ""), re.IGNORECASE)
    return int(match.group(1)) if match else 0

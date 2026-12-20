"""Grounding report and source-section coverage gate.

The quote gate in ``source_evidence.verify_citations`` says every cited fact
must exist on its claimed page.  It does not say the chapter actually covered
the source's own section list.  This module measures that second thing and
persists the result as ``grounding_report.json`` for the reader/eval tooling.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from .models import Chapter, ChapterEvidence, Page
from .source_evidence import inline_page_violations, verify_citations

logger = logging.getLogger(__name__)

_PAGE_SUFFIX = re.compile(r"\s*\(p\.?\s*\d+\)\s*$", re.IGNORECASE)


def norm_heading(value: str) -> str:
    """Drop the `` (p.52)`` suffix an LLM often appends to a source heading."""
    return _PAGE_SUFFIX.sub("", (value or "")).strip()


def _page_blob(page: Page) -> str:
    blocks = [b.model_dump(mode="json") for b in page.blocks]
    return json.dumps(blocks, ensure_ascii=False).lower()


def compute_page_grounding(
    chapter: Chapter,
    page: Page,
    evidence: ChapterEvidence | None = None,
) -> dict[str, Any]:
    """Per-page grounding metrics (citations + source-section coverage).

    Coverage is reported two ways:

    * ``covered`` — strict: a subsection's ``source_heading`` names the
      section (normalizing a trailing ``(p.N)``).
    * ``mention_coverage`` — loose: the section title literally appears
      anywhere in the page content.  This catches a subsection that covers
      several source sections but can only name one heading.
    """
    sections = [s.title.strip() for s in (chapter.source_sections or []) if s.title.strip()]
    heads: list[str] = []
    citations: list[dict[str, Any]] = []
    errors: list[str] = []
    for block in page.blocks:
        if block.type.value == "section":
            for sub in (block.payload or {}).get("subsections", []):
                if not isinstance(sub, dict):
                    continue
                heads.append(norm_heading(str(sub.get("source_heading") or "")))
                cites = sub.get("citations") or []
                if isinstance(cites, list):
                    citations.extend(c for c in cites if isinstance(c, dict))
            if evidence is not None:
                errors.extend(
                    inline_page_violations(
                        json.dumps(block.payload or {}, ensure_ascii=False), evidence
                    )
                )
        elif block.type.value == "quiz" and evidence is not None:
            for q in (block.payload or {}).get("questions", []):
                ev = q.get("evidence") if isinstance(q, dict) else None
                if isinstance(ev, dict):
                    errors.extend(verify_citations(evidence, [ev]))
    if evidence is not None:
        errors.extend(verify_citations(evidence, citations))

    blob = _page_blob(page)
    covered = [t for t in sections if any(t == h or (h and (t in h or h in t)) for h in heads if h)]
    mentioned = [t for t in sections if t.lower() in blob]
    gate_covered = [t for t in sections if t in covered or t in mentioned]
    strict_missing = [t for t in sections if t not in covered]
    mention_missing = [t for t in sections if t not in mentioned]
    gate_missing = [t for t in sections if t not in gate_covered]

    anchors = [a for block in page.blocks for a in (block.source_anchors or [])]
    out_of_range = sorted(
        {
            a.page
            for a in anchors
            if a.page
            and chapter.source_page_start
            and not (chapter.source_page_start <= a.page <= chapter.source_page_end)
        }
    )
    strict_ratio = (len(covered) / len(sections)) if sections else 1.0
    mention_ratio = (len(mentioned) / len(sections)) if sections else 1.0
    gate_ratio = (len(gate_covered) / len(sections)) if sections else 1.0
    return {
        "order": chapter.order,
        "title": chapter.title,
        "page_id": page.id,
        "status": page.status.value if hasattr(page.status, "value") else str(page.status),
        "blocks": len(page.blocks),
        "sections": sum(1 for b in page.blocks if b.type.value == "section"),
        "citations": len(citations),
        "citation_errors": len(errors),
        "anchors": len(anchors),
        "anchors_out_of_range": out_of_range,
        "covered": f"{len(covered)}/{len(sections)}",
        "covered_count": len(covered),
        "section_count": len(sections),
        "missing_sections": strict_missing,
        "coverage": round(strict_ratio, 3),
        "mention_coverage": f"{len(mentioned)}/{len(sections)}",
        "mention_covered_count": len(mentioned),
        "mention_missing_sections": mention_missing,
        "gate_coverage": round(gate_ratio, 3),
        "gate_covered_count": len(gate_covered),
        "gate_missing_sections": gate_missing,
    }


def write_grounding_report(storage: Any, book_id: str) -> dict[str, Any] | None:
    """Recompute and persist ``grounding_report.json`` for *book_id*.

    Safe to call after every page compile; it is only a report (no LLM).
    """
    try:
        book = storage.load_book(book_id)
        spine = storage.load_spine(book_id)
    except Exception:  # noqa: BLE001
        return None
    if book is None or spine is None:
        return None

    chapters: list[dict[str, Any]] = []
    for chapter in spine.chapters:
        if not chapter.source_page_start or not chapter.page_ids:
            continue
        for page_id in chapter.page_ids:
            page = storage.load_page(book_id, page_id)
            if page is None:
                continue
            if not page.blocks:
                chapters.append(
                    {
                        "order": chapter.order,
                        "title": chapter.title,
                        "page_id": page_id,
                        "status": page.status.value
                        if hasattr(page.status, "value")
                        else str(page.status),
                        "blocks": 0,
                        "pending": True,
                        "coverage": 0.0,
                        "gate_coverage": 0.0,
                    }
                )
                continue
            evidence = None
            try:
                evidence = storage.load_chapter_evidence(book_id, chapter.id)
            except Exception:  # noqa: BLE001
                evidence = None
            chapters.append(compute_page_grounding(chapter, page, evidence))

    covered_count = sum(c.get("covered_count", 0) for c in chapters)
    section_count = sum(c.get("section_count", 0) for c in chapters)
    mention_count = sum(c.get("mention_covered_count", 0) for c in chapters)
    gate_covered = sum(c.get("gate_covered_count", 0) for c in chapters)
    totals = {
        "chapters": len(chapters),
        "blocks": sum(c.get("blocks", 0) for c in chapters),
        "sections": sum(c.get("sections", 0) for c in chapters),
        "citations": sum(c.get("citations", 0) for c in chapters),
        "citation_errors": sum(c.get("citation_errors", 0) for c in chapters),
        "anchors": sum(c.get("anchors", 0) for c in chapters),
        "anchors_out_of_range": sum(len(c.get("anchors_out_of_range", [])) for c in chapters),
        "covered_count": covered_count,
        "section_count": section_count,
        "strict_coverage": round(covered_count / max(1, section_count), 3),
        "mention_covered_count": mention_count,
        "mention_coverage": round(mention_count / max(1, section_count), 3),
        "gate_covered_count": gate_covered,
        "gate_coverage": round(gate_covered / max(1, section_count), 3),
        "gate_missing": sum(len(c.get("gate_missing_sections", [])) for c in chapters),
    }
    report = {
        "generated_at": time.time(),
        "book_id": book_id,
        "totals": totals,
        "chapters": chapters,
    }
    try:
        target = storage.book_root(book_id) / "grounding_report.json"
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    except Exception as exc:  # noqa: BLE001
        logger.debug("write grounding report failed: %s", exc)
    return report


__all__ = ["norm_heading", "compute_page_grounding", "write_grounding_report"]

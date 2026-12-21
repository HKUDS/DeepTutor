"""Chapter-scoped source evidence for book generation.

``exploration.json`` is a pre-spine, topic-query-driven sweep.  It covers a
handful of pages and cannot ground a chapter whose page range the spine did
not even know about when the sweep ran.  This module builds the evidence pack
that block generation actually needs:

* the full text of the chapter's own page range (from the KB index docstore),
* split into page-anchored, citable ``EvidenceItem`` objects,
* plus the normalised page texts used to verify a ``quote`` actually appears
  on its claimed page.

Everything here is deterministic: no LLM is called while building evidence.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
import re
from typing import Any, Iterable

from .models import (
    Chapter,
    ChapterEvidence,
    EvidenceItem,
    SourceAnchor,
    SourceSection,
)

logger = logging.getLogger(__name__)

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-z0-9]+")
_PAGE_MARK = re.compile(r"\[p\.?\s*(\d+)(?:\s*[-–—]\s*(\d+))?\]", re.IGNORECASE)


# ─────────────────────────────────────────────────────────────────────────────
# Text helpers
# ─────────────────────────────────────────────────────────────────────────────


def normalise(text: str) -> str:
    """Canonical form used for quote matching (whitespace-insensitive)."""
    return re.sub(r"\s+", " ", (text or "").replace("\u00ad", "")).strip().lower()


def query_terms(query: str) -> list[str]:
    """Language-agnostic-ish terms: latin words + CJK character bigrams.

    The old retriever used ``str.split()`` and therefore turned an entire
    Chinese clause into one token that could never match.  CJK text has no
    spaces; bigrams are the smallest useful unit when no segmenter is present.
    """
    text = (query or "").lower()
    terms = [word for word in _WORD.findall(text) if len(word) >= 2]
    for run in _CJK_RUN.findall(text):
        if len(run) == 1:
            terms.append(run)
        else:
            terms.extend(run[i : i + 2] for i in range(len(run) - 1))
    # de-duplicate while keeping order
    return list(dict.fromkeys(terms))


def rank_evidence_items(
    evidence: ChapterEvidence | None, query: str, *, limit: int = 8
) -> list[EvidenceItem]:
    """Rank the chapter's own evidence items for *query*.

    Only items from the same ChapterEvidence are considered — page-range
    filtering is structural here (the pack was built from those pages), not a
    post-filter that a stale index-page chunk could sneak past.
    """
    if evidence is None or not evidence.items:
        return []
    terms = query_terms(query)
    if not terms:
        return evidence.items[:limit]

    haystacks = [
        normalise((item.heading or "") + " " + (item.text or "")) for item in evidence.items
    ]
    n = max(1, len(haystacks))
    df = {term: sum(1 for hay in haystacks if term in hay) for term in terms}
    idf = {term: math.log(1.0 + n / (df[term] + 1.0)) for term in terms}

    scored: list[tuple[float, EvidenceItem]] = []
    for item, hay in zip(evidence.items, haystacks):
        heading_hay = normalise(item.heading or "")
        score = 0.0
        for term in terms:
            count = hay.count(term)
            if count:
                # Cap term frequency so one long repeated word cannot dominate.
                score += idf[term] * (1.0 + math.log1p(min(count, 8)))
                if term in heading_hay:
                    score += idf[term] * 0.8
        if score > 0:
            scored.append((score, item))
    if not scored:
        return evidence.items[:limit]
    scored.sort(key=lambda pair: (-pair[0], pair[1].page, pair[1].char_start))
    return [item for _, item in scored[:limit]]


def evidence_block(items: list[EvidenceItem], *, max_chars: int = 9000) -> str:
    """Render evidence items for a prompt, with explicit page markers."""
    lines: list[str] = []
    used = 0
    for item in items:
        label = f"[{item.id} | p.{item.page}]"
        heading = f" · {item.heading}" if item.heading else ""
        block = f"{label}{heading}\n{(item.text or '').strip()}"
        if used and used + len(block) > max_chars:
            break
        lines.append(block)
        used += len(block)
    return "\n\n".join(lines)


def evidence_to_anchors(items: Iterable[EvidenceItem], *, kb_name: str = "") -> list[SourceAnchor]:
    anchors: list[SourceAnchor] = []
    for item in items:
        anchors.append(
            SourceAnchor(
                kind="kb",
                kb_name=kb_name,
                ref=item.id,
                snippet=(item.text or "")[:300],
                page=item.page,
                quote=(item.text or "")[:300],
            )
        )
    return anchors


# ─────────────────────────────────────────────────────────────────────────────
# Building the pack from page texts
# ─────────────────────────────────────────────────────────────────────────────


def _split_page_text(text: str, *, max_chars: int = 1400) -> list[str]:
    """Group the page's paragraphs into ~1–1.4k character citable blocks."""
    raw = (text or "").replace("\u00a0", " ").strip()
    if not raw:
        return []
    paragraphs = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n+", raw)]
    paragraphs = [p for p in paragraphs if p]
    if not paragraphs:
        return []

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                chunks.append("\n\n".join(current))
                current, current_len = [], 0
            # Long single paragraph: split on sentence-ish boundaries.
            pieces = re.split(r"(?<=[.!?。！？])\s+", para)
            buf = ""
            for piece in pieces:
                if buf and len(buf) + len(piece) > max_chars:
                    chunks.append(buf.strip())
                    buf = ""
                buf = f"{buf} {piece}".strip()
            if buf.strip():
                chunks.append(buf.strip())
            continue
        if current and current_len + len(para) + 2 > max_chars:
            chunks.append("\n\n".join(current))
            current, current_len = [], 0
        current.append(para)
        current_len += len(para) + 2
    if current:
        chunks.append("\n\n".join(current))
    return [chunk for chunk in chunks if chunk.strip()]


def _heading_for_page(sections: list[SourceSection], page: int) -> str:
    current = ""
    for section in sorted(sections, key=lambda s: s.page or 0):
        if section.page and section.page <= page:
            if section.page_end and page > section.page_end:
                continue
            current = section.title
    return current


def build_chapter_evidence(
    *,
    book_id: str,
    chapter: Chapter,
    page_texts: dict[int, str],
    kb_name: str = "",
) -> ChapterEvidence:
    """Build the page-anchored evidence pack from the chapter's page texts."""
    page_start = int(chapter.source_page_start or 0)
    page_end = int(chapter.source_page_end or 0)
    if not page_start and page_texts:
        page_start = min(page_texts)
    if not page_end and page_texts:
        page_end = max(page_texts)

    sections = list(chapter.source_sections or [])
    items: list[EvidenceItem] = []
    kept_pages: dict[str, str] = {}
    for page in sorted(page_texts):
        if page_start and page < page_start:
            continue
        if page_end and page > page_end:
            continue
        text = (page_texts.get(page) or "").strip()
        if not text:
            continue
        kept_pages[str(page)] = normalise(text)
        heading = _heading_for_page(sections, page)
        for chunk in _split_page_text(text):
            items.append(
                EvidenceItem(
                    id=f"ev_{chapter.id}_{len(items) + 1:03d}",
                    page=page,
                    heading=heading,
                    text=chunk,
                    char_start=0,
                    char_end=len(chunk),
                )
            )

    coverage = {
        "pages_expected": max(0, page_end - page_start + 1) if page_start and page_end else 0,
        "pages_with_text": len(kept_pages),
        "items": len(items),
        "chars": sum(len(item.text) for item in items),
        "sections": len(sections),
        "sections_with_evidence": len({item.heading for item in items if item.heading}),
    }
    return ChapterEvidence(
        book_id=book_id,
        chapter_id=chapter.id,
        kb_name=kb_name,
        page_start=page_start,
        page_end=page_end,
        items=items,
        page_texts=kept_pages,
        sections=sections,
        coverage=coverage,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Loading page texts from the KB index
# ─────────────────────────────────────────────────────────────────────────────


def _merge_overlapping_parts(parts: list[tuple[int, str]]) -> str:
    """Join per-page docstore nodes, removing the overlap chunkers add."""
    ordered = [text for _, text in sorted(parts, key=lambda p: p[0]) if text]
    if not ordered:
        return ""
    out = ordered[0]
    for text in ordered[1:]:
        if not text:
            continue
        max_k = min(len(out), len(text), 800)
        shared = 0
        for k in range(max_k, 8, -1):
            if out.endswith(text[:k]):
                shared = k
                break
        if shared:
            out += text[shared:]
        else:
            out += "\n\n" + text
    return out


def page_texts_from_docstore(
    storage_dir: str | Path, *, page_start: int = 0, page_end: int = 0
) -> dict[int, str]:
    """Read page-numbered text out of a llama-index ``docstore.json``.

    Nodes carry ``page`` / ``page_index`` and ``start_char_idx``.  Multiple
    nodes can cover the same page and can overlap; they are merged per page.
    Pages are read from the whole docstore, not from retrieval hits, so the
    chapter really gets its own pages.
    """
    import json

    path = Path(storage_dir) / "docstore.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read docstore %s: %s", path, exc)
        return {}
    nodes = payload.get("docstore/data")
    if not isinstance(nodes, dict):
        return {}

    by_doc: dict[str, dict[int, list[tuple[int, str]]]] = {}
    for wrapper in nodes.values():
        if not isinstance(wrapper, dict):
            continue
        data = wrapper.get("__data__")
        if not isinstance(data, dict):
            continue
        metadata = data.get("metadata") or {}
        if not isinstance(metadata, dict):
            continue
        page = metadata.get("page")
        try:
            page = int(page)
        except (TypeError, ValueError):
            page_index = metadata.get("page_index")
            try:
                page = int(page_index) + 1
            except (TypeError, ValueError):
                continue
        if page < 1:
            continue
        if page_start and page < page_start:
            continue
        if page_end and page > page_end:
            continue
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        doc_key = str(
            metadata.get("document_key") or metadata.get("file_name") or metadata.get("title") or ""
        )
        start = data.get("start_char_idx")
        try:
            start = int(start)
        except (TypeError, ValueError):
            start = 0
        by_doc.setdefault(doc_key, {}).setdefault(page, []).append((start, text))

    if not by_doc:
        return {}
    # Pick the document that covers the most pages of this range (one KB can
    # hold several PDFs; a different document's page numbers must not leak in).
    doc_key, pages_map = max(
        by_doc.items(),
        key=lambda pair: (
            len(pair[1]),
            sum(len(t) for parts in pair[1].values() for _, t in parts),
        ),
    )
    _ = doc_key
    result: dict[int, str] = {}
    for page, parts in pages_map.items():
        merged = _merge_overlapping_parts(parts)
        if merged.strip():
            result[page] = merged
    return result


def _resolve_kb_dir(kb_name: str) -> Path | None:
    try:
        from deeptutor.multi_user.knowledge_access import resolve_kb

        resource = resolve_kb(kb_name, require_write=False)
        base_dir = getattr(resource, "base_dir", None)
        if base_dir:
            path = Path(str(base_dir))
            if path.is_dir():
                return path
    except Exception as exc:  # noqa: BLE001
        logger.debug("resolve_kb(%s) failed: %s", kb_name, exc)
    return None


def load_page_texts_for_kbs(
    knowledge_bases: list[str], *, page_start: int, page_end: int
) -> tuple[dict[int, str], str]:
    """Load the page texts for a chapter from the selected KBs' active index."""
    from deeptutor.services.rag.index_versioning import list_kb_versions

    for kb_name in knowledge_bases or []:
        kb_dir = _resolve_kb_dir(str(kb_name))
        if kb_dir is None:
            continue
        try:
            versions = list_kb_versions(kb_dir)
        except Exception as exc:  # noqa: BLE001
            logger.debug("list_kb_versions(%s) failed: %s", kb_name, exc)
            continue
        for entry in versions:
            if not entry.get("ready"):
                continue
            storage_dir = entry.get("storage_path")
            if not storage_dir:
                continue
            pages = page_texts_from_docstore(storage_dir, page_start=page_start, page_end=page_end)
            if pages:
                return pages, str(kb_name)
    return {}, ""


# ─────────────────────────────────────────────────────────────────────────────
# Storage-facing convenience
# ─────────────────────────────────────────────────────────────────────────────


def ensure_chapter_evidence(
    storage: Any,
    *,
    book_id: str,
    chapter: Chapter,
    knowledge_bases: list[str] | None = None,
) -> ChapterEvidence | None:
    """Load the cached pack for *chapter*, or build it from its page range.

    Returns ``None`` when the chapter has no source page range (legacy /
    unpaged books) or when no page text can be loaded.  Callers treat a
    non-None pack with zero items as "grounding requested but impossible".
    """
    page_start = int(getattr(chapter, "source_page_start", 0) or 0)
    page_end = int(getattr(chapter, "source_page_end", 0) or 0)
    if not page_start or not page_end:
        return None

    try:
        cached = storage.load_chapter_evidence(book_id, chapter.id)
    except Exception:  # noqa: BLE001
        cached = None
    if (
        cached is not None
        and cached.page_start == page_start
        and cached.page_end == page_end
        and cached.items
    ):
        return cached

    pages, kb_name = load_page_texts_for_kbs(
        list(knowledge_bases or []), page_start=page_start, page_end=page_end
    )
    if not pages:
        logger.warning(
            "No page text for chapter %s (%s) in pages %s-%s",
            chapter.id,
            chapter.title,
            page_start,
            page_end,
        )
        return None
    evidence = build_chapter_evidence(
        book_id=book_id,
        chapter=chapter,
        page_texts=pages,
        kb_name=kb_name,
    )
    try:
        storage.save_chapter_evidence(evidence)
    except Exception as exc:  # noqa: BLE001
        logger.debug("save_chapter_evidence failed: %s", exc)
    return evidence


# ─────────────────────────────────────────────────────────────────────────────
# Citation verification
# ─────────────────────────────────────────────────────────────────────────────


def verify_citations(
    evidence: ChapterEvidence | None,
    citations: Any,
    *,
    require_any: bool = True,
) -> list[str]:
    """Return human-readable problems; empty list means the citations pass.

    A citation is valid only when its page is inside the chapter range and its
    quote is a verbatim (whitespace-normalised) substring of that page's text.
    """
    errors: list[str] = []
    if not isinstance(citations, list):
        citations = []
    if require_any and not citations:
        return ["no citations: the body has no page/quote evidence"]

    for index, raw in enumerate(citations):
        if not isinstance(raw, dict):
            errors.append(f"citation[{index}] is not an object")
            continue
        try:
            page = int(raw.get("page"))
        except (TypeError, ValueError):
            errors.append(f"citation[{index}] has no integer page")
            continue
        quote = str(raw.get("quote") or "").strip()
        if evidence is None:
            errors.append("no chapter evidence to verify citations against")
            continue
        if page < evidence.page_start or page > evidence.page_end:
            errors.append(
                f"citation[{index}] page {page} is outside chapter range "
                f"{evidence.page_start}-{evidence.page_end}"
            )
            continue
        qnorm = normalise(quote)
        if len(qnorm) < 12:
            errors.append(f"citation[{index}] quote is too short (<12 chars)")
            continue
        page_text = evidence.page_texts.get(str(page), "")
        if not page_text:
            errors.append(f"citation[{index}] page {page} has no source text in the evidence pack")
            continue
        if qnorm not in normalise(page_text):
            errors.append(f"citation[{index}] quote not found verbatim on p.{page}: {quote[:60]!r}")
    return errors


def inline_page_violations(body: str, evidence: ChapterEvidence | None) -> list[str]:
    """Check any inline ``[p.N]`` markers point at pages inside the chapter."""
    if evidence is None:
        return []
    errors: list[str] = []
    for match in _PAGE_MARK.finditer(body or ""):
        page = int(match.group(1))
        if page < evidence.page_start or page > evidence.page_end:
            errors.append(
                f"inline marker [p.{page}] is outside chapter range "
                f"{evidence.page_start}-{evidence.page_end}"
            )
    return errors


__all__ = [
    "normalise",
    "query_terms",
    "rank_evidence_items",
    "evidence_block",
    "evidence_to_anchors",
    "build_chapter_evidence",
    "page_texts_from_docstore",
    "load_page_texts_for_kbs",
    "ensure_chapter_evidence",
    "verify_citations",
    "inline_page_violations",
]

"""
Section block generator
=======================

Long-form section block (1500-2500 words) introduced in BookEngine v2.

Generation is a *two-pass* pipeline:

1. **Outline pass** — single LLM call returns a JSON ``{intro, subsections,
   key_takeaway}`` plan. ``subsections`` is a list of
   ``{heading, role, focus, target_words}`` items. The pass is grounded by
   ``ExplorationReport`` chunks (no extra RAG round-trip when chunks are
   already cached).
2. **Fill pass** — every subsection is materialised in parallel with
   ``asyncio.gather`` using ``llm_text``. Each subsection LLM call sees only
   its own slot prompt + the relevant local chunks.

The final payload combines intro + filled subsections + key takeaway, ready
for ``SectionBlock.tsx`` on the frontend (see Phase 4.d).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from ..models import BlockType, SourceAnchor, SourceChunk
from ..source_evidence import (
    evidence_block,
    inline_page_violations,
    verify_citations,
)
from ._llm_writer import llm_json, llm_text
from ._prompts import get_book_prompt, load_book_prompts
from ._rag_helpers import optional_rag_lookup
from .base import BlockContext, BlockGenerator, GenerationFailure

logger = logging.getLogger(__name__)


def _subsection_token_budget(target_words: int) -> int:
    """Token ceiling that actually fits *target_words*.

    A flat cap silently truncated the deeper settings: asking for 1.6x the prose
    and leaving the ceiling at 1200 tokens produced a section that stops
    mid-sentence. Budget generously — the model stops when it is done, so a
    high ceiling costs nothing on shorter sections, while too low a one is
    unrecoverable. CJK needs more tokens per word than English, hence the
    deliberately loose ratio.
    """
    words = max(1, int(target_words or 0))
    return max(1200, min(8000, int(words * 3.0) + 400))


_DEFAULT_SUBSECTION_WORDS = 320


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _none_label(language: str) -> str:
    return "(无)" if language == "zh" else "(none)"


_INLINE_PAGE = re.compile(r"\[p\.?\s*(\d+)", re.IGNORECASE)


def _source_sections_block(chapter, language: str) -> str:
    """The source's own sub-headings (from the book outline) as prompt text."""
    sections = list(getattr(chapter, "source_sections", None) or [])
    if not sections:
        return _none_label(language)
    lines: list[str] = []
    for section in sections:
        title = str(getattr(section, "title", "") or "").strip()
        if not title:
            continue
        page = int(getattr(section, "page", 0) or 0)
        lines.append(f"- {title}" + (f" (p.{page})" if page else ""))
    return "\n".join(lines) if lines else _none_label(language)


def _clean_citations(raw: Any) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return citations
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            page = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        quote = str(item.get("quote") or "").strip()
        citations.append({"page": page, "quote": quote})
    return citations


def _clean_extensions(raw: Any) -> list[str]:
    if isinstance(raw, str):
        return [raw.strip()] if raw.strip() else []
    if not isinstance(raw, list):
        return []
    return [str(item).strip() for item in raw if str(item).strip()]


# ─────────────────────────────────────────────────────────────────────────────
# Generator
# ─────────────────────────────────────────────────────────────────────────────


class SectionGenerator(BlockGenerator):
    block_type = BlockType.SECTION

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
        objectives: list[str] = params.get("objectives") or ctx.chapter.learning_objectives or []
        focus_topic: str = str(params.get("focus") or chapter_title)
        section_role: str = str(params.get("role") or "core")
        target_words: int = int(params.get("target_words") or 1800)

        # Pull local evidence first; fall back to a single live RAG call only
        # when the cached sweep returned nothing.
        rag = await optional_rag_lookup(
            query=f"{chapter_title}: {focus_topic}",
            ctx=ctx,
        )
        grounded = getattr(ctx, "has_chapter_evidence", False)
        source_sections_block = _source_sections_block(ctx.chapter, ctx.language)
        required_source_sections = [
            str(item).strip()
            for item in (params.get("required_source_sections") or [])
            if str(item).strip()
        ]
        if required_source_sections:
            source_sections_block = (
                source_sections_block
                + "\n\n[Coverage repair] This block MUST cover these source sections "
                "and use each title VERBATIM as a subsection source_heading:\n"
                + "\n".join(f"- {item}" for item in required_source_sections)
            )

        # ── Pass 1: outline ───────────────────────────────────────────
        outline = await self._make_outline(
            ctx=ctx,
            chapter_title=chapter_title,
            chapter_summary=chapter_summary,
            objectives=objectives,
            focus_topic=focus_topic,
            section_role=section_role,
            target_words=target_words,
            rag_context=rag.text,
            source_sections_block=source_sections_block,
        )
        if not outline.get("subsections"):
            raise GenerationFailure("SectionArchitect produced no subsections in outline pass.")

        # ── Pass 2: fill subsections in parallel ─────────────────────
        relevant_chunks: list[SourceChunk] = []
        if not grounded:
            try:
                relevant_chunks = ctx.relevant_chunks(focus_topic, limit=8)
            except Exception:  # noqa: BLE001
                relevant_chunks = []

        subs = outline["subsections"]
        coros = [
            self._fill_subsection(
                ctx=ctx,
                chapter_title=chapter_title,
                section_focus=focus_topic,
                outline_intro=outline.get("intro", ""),
                sub=sub,
                chunks=relevant_chunks,
                source_sections_block=source_sections_block,
            )
            for sub in subs
        ]
        results = await asyncio.gather(*coros, return_exceptions=False)

        filled: list[dict[str, Any]] = []
        citations_added: list[dict[str, Any]] = []
        for sub, result in zip(subs, results):
            if isinstance(result, dict):
                body = str(result.get("body") or "")
                citations = result.get("citations") or []
                extensions = result.get("extensions") or []
            else:
                body = str(result or "")
                citations = []
                extensions = []
            entry = {
                "heading": sub.get("heading") or "",
                "role": sub.get("role") or "core",
                "focus": sub.get("focus") or "",
                "body": body,
                "target_words": sub.get("target_words") or _DEFAULT_SUBSECTION_WORDS,
            }
            if sub.get("source_heading"):
                entry["source_heading"] = sub.get("source_heading")
            if grounded:
                entry["citations"] = citations
                entry["extensions"] = extensions
                citations_added.extend(c for c in citations if isinstance(c, dict))
            filled.append(entry)

        payload = {
            "format": "section",
            "intro": outline.get("intro") or "",
            "subsections": filled,
            "key_takeaway": outline.get("key_takeaway") or "",
            "focus": focus_topic,
            "role": section_role,
        }

        anchors = list(rag.anchors)
        seen_anchor_keys = {(a.kind, a.ref, a.quote, a.page) for a in anchors}
        for citation in citations_added:
            try:
                page = int(citation.get("page"))
            except (TypeError, ValueError):
                continue
            quote = str(citation.get("quote") or "")
            key = ("kb", f"p.{page}", quote, page)
            if key in seen_anchor_keys:
                continue
            seen_anchor_keys.add(key)
            anchors.append(
                SourceAnchor(
                    kind="kb",
                    kb_name=str(ctx.primary_kb or "")[:120],
                    ref=f"p.{page}",
                    snippet=_clip(quote, 300),
                    page=page,
                    quote=quote[:1000],
                )
            )
        # Add anchors for any per-subsection chunks not yet covered.
        seen_refs = {(a.kind, a.ref) for a in anchors}
        for ch in relevant_chunks:
            key = (ch.source or "kb", str(ch.ref or ch.chunk_id or ""))
            if key in seen_refs:
                continue
            seen_refs.add(key)
            anchors.append(
                SourceAnchor(
                    kind=ch.source or "kb",
                    kb_name=str(ch.kb_name or ctx.primary_kb or "")[:120],
                    ref=str(ch.ref or ch.chunk_id or "")[:200],
                    snippet=_clip(ch.text or "", 300),
                )
            )

        metadata = {
            "subsection_count": len(filled),
            "outline_target_words": target_words,
            "used_rag": rag.used,
            "kb": ctx.primary_kb,
            "grounded": grounded,
            "citation_count": len(citations_added),
        }
        return payload, anchors[:16], metadata

    # ------------------------------------------------------------------ #
    # Pass 1
    # ------------------------------------------------------------------ #

    async def _make_outline(
        self,
        *,
        ctx: BlockContext,
        chapter_title: str,
        chapter_summary: str,
        objectives: list[str],
        focus_topic: str,
        section_role: str,
        target_words: int,
        rag_context: str,
        source_sections_block: str = "",
    ) -> dict[str, Any]:
        prompts = load_book_prompts("section", ctx.language)
        none_label = _none_label(ctx.language)
        obj_block = "\n".join(f"- {o}" for o in objectives) or none_label
        evidence_limit = 9000 if getattr(ctx, "has_chapter_evidence", False) else 1800
        rag_section = (
            f"\n[Relevant source evidence]\n{_clip(rag_context, evidence_limit)}\n"
            if rag_context
            else ""
        )
        user_prompt = get_book_prompt(prompts, "outline_user").format(
            chapter_title=chapter_title,
            chapter_summary=chapter_summary or none_label,
            objectives_block=obj_block,
            focus_topic=focus_topic,
            section_role=section_role,
            target_words=target_words,
            rag_section=rag_section,
            source_sections_block=source_sections_block or none_label,
        )
        try:
            payload = await llm_json(
                user_prompt=user_prompt,
                system_prompt=get_book_prompt(prompts, "outline_system"),
                max_tokens=900,
                temperature=0.4,
                language=ctx.language,
                expected_key="subsections",
                reasoning_effort="none",
            )
        except Exception as exc:
            logger.warning(f"SectionGenerator outline LLM failed: {exc}")
            return _fallback_outline(focus_topic, objectives, target_words, ctx.language)

        if not isinstance(payload, dict):
            return _fallback_outline(focus_topic, objectives, target_words, ctx.language)

        subs_raw = payload.get("subsections")
        if not isinstance(subs_raw, list) or not subs_raw:
            return _fallback_outline(focus_topic, objectives, target_words, ctx.language)

        subs: list[dict[str, Any]] = []
        for item in subs_raw[:6]:
            if not isinstance(item, dict):
                continue
            heading = _clip(str(item.get("heading") or ""), 80)
            if not heading:
                continue
            role = str(item.get("role") or "core").strip().lower()
            try:
                tw = int(item.get("target_words") or _DEFAULT_SUBSECTION_WORDS)
            except (TypeError, ValueError):
                tw = _DEFAULT_SUBSECTION_WORDS
            tw = max(160, min(520, tw))
            subs.append(
                {
                    "heading": heading,
                    "role": role,
                    "focus": _clip(str(item.get("focus") or ""), 240),
                    "target_words": tw,
                    "source_heading": _clip(str(item.get("source_heading") or ""), 200),
                }
            )
        if not subs:
            return _fallback_outline(focus_topic, objectives, target_words, ctx.language)

        return {
            "intro": _clip(str(payload.get("intro") or ""), 600),
            "subsections": subs,
            "key_takeaway": _clip(str(payload.get("key_takeaway") or ""), 400),
        }

    # ------------------------------------------------------------------ #
    # Pass 2
    # ------------------------------------------------------------------ #

    async def _fill_subsection(
        self,
        *,
        ctx: BlockContext,
        chapter_title: str,
        section_focus: str,
        outline_intro: str,
        sub: dict[str, Any],
        chunks: list[SourceChunk],
        source_sections_block: str = "",
    ) -> dict[str, Any]:
        heading = sub.get("heading") or ""
        role = sub.get("role") or "core"
        focus = sub.get("focus") or ""
        target_words = int(sub.get("target_words") or _DEFAULT_SUBSECTION_WORDS)

        if getattr(ctx, "has_chapter_evidence", False):
            evidence = ctx.chapter_evidence
            # The outline maps the Chinese subsection back to the source's own
            # (English) heading.  Adding that heading to the query is what makes
            # evidence retrieval find "How Self-Attention Works" instead of a
            # token-count page that merely contains the word "token".
            source_heading = str(sub.get("source_heading") or "")
            items = ctx.relevant_evidence(f"{source_heading} {heading} {focus}", limit=6)
            if not items:
                items = evidence.items[:3]
            block = evidence_block(items, max_chars=7000)
            evidence_section = (
                f"\n[Source evidence] Each block has an id and a page marker p.N.\n{block}\n"
            )
            return await self._fill_subsection_grounded(
                ctx=ctx,
                chapter_title=chapter_title,
                section_focus=section_focus,
                outline_intro=outline_intro,
                heading=heading,
                role=role,
                focus=focus,
                target_words=target_words,
                evidence_section=evidence_section,
                source_sections_block=source_sections_block,
            )

        # Pick chunks whose query / text overlaps the heading or focus.
        haystack = f"{heading} {focus}".lower()
        slice_chunks: list[SourceChunk] = []
        for ch in chunks:
            text = (ch.text or "").lower()
            tokens_match = sum(1 for tok in haystack.split() if len(tok) > 3 and tok in text)
            if tokens_match:
                slice_chunks.append(ch)
            if len(slice_chunks) >= 3:
                break
        if not slice_chunks:
            slice_chunks = chunks[:2]

        legacy_evidence_block = ""
        if slice_chunks:
            legacy_evidence_block = "\n".join(f"- {_clip(c.text or '', 320)}" for c in slice_chunks)

        prompts = load_book_prompts("section", ctx.language)
        none_label = _none_label(ctx.language)
        same_as_heading = "(同标题)" if ctx.language == "zh" else "(same as heading)"
        evidence_section = (
            f"\nReference evidence:\n{legacy_evidence_block}\n" if legacy_evidence_block else ""
        )
        user_prompt = get_book_prompt(prompts, "subsection_user").format(
            chapter_title=chapter_title,
            section_focus=section_focus,
            outline_intro=outline_intro or none_label,
            heading=heading,
            role=role,
            focus=focus or same_as_heading,
            target_words=target_words,
            evidence_section=evidence_section,
        )
        try:
            body = await llm_text(
                user_prompt=user_prompt,
                system_prompt=get_book_prompt(prompts, "subsection_system"),
                max_tokens=_subsection_token_budget(target_words),
                temperature=0.5,
                language=ctx.language,
                reasoning_effort="none",
            )
        except Exception as exc:
            logger.warning(f"SectionGenerator subsection LLM failed: {exc}")
            raise GenerationFailure("LLM failed to generate visible subsection content.") from exc
        body = body.strip()
        if not body:
            raise GenerationFailure("LLM returned no visible subsection content.")
        if not body.startswith("###"):
            body = f"### {heading}\n\n{body}"
        return {"body": body, "citations": [], "extensions": []}

    async def _fill_subsection_grounded(
        self,
        *,
        ctx: BlockContext,
        chapter_title: str,
        section_focus: str,
        outline_intro: str,
        heading: str,
        role: str,
        focus: str,
        target_words: int,
        evidence_section: str,
        source_sections_block: str,
    ) -> dict[str, Any]:
        """Write one subsection and verify its citations against the page text.

        This is the grounding gate.  The model must return a citation whose
        ``quote`` actually appears on its claimed page and whose page lies in
        this chapter.  A response that misses the gate gets one corrective
        retry; after that the block fails loudly rather than silently writing
        a general-knowledge essay with a fake source anchor.
        """
        prompts = load_book_prompts("section", ctx.language)
        none_label = _none_label(ctx.language)
        same_as_heading = "(同标题)" if ctx.language == "zh" else "(same as heading)"
        evidence = ctx.chapter_evidence
        feedback = ""
        last_errors: list[str] = []

        for _attempt in range(2):
            user_prompt = get_book_prompt(prompts, "grounded_user").format(
                chapter_title=chapter_title,
                section_focus=section_focus,
                outline_intro=outline_intro or none_label,
                heading=heading,
                role=role,
                focus=focus or same_as_heading,
                target_words=target_words,
                evidence_section=evidence_section,
                source_sections_block=source_sections_block or none_label,
                feedback=feedback,
            )
            try:
                payload = await llm_json(
                    user_prompt=user_prompt,
                    system_prompt=get_book_prompt(prompts, "grounded_system"),
                    max_tokens=_subsection_token_budget(target_words),
                    temperature=0.35,
                    language=ctx.language,
                    expected_key="body",
                    reasoning_effort="none",
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"SectionGenerator grounded subsection LLM failed: {exc}")
                raise GenerationFailure("LLM failed to generate a grounded subsection.") from exc

            if not isinstance(payload, dict):
                payload = {}
            body = str(payload.get("body") or "").strip()
            citations = _clean_citations(payload.get("citations"))
            errors: list[str] = []
            if not body:
                errors.append("missing 'body'")
            else:
                if not _INLINE_PAGE.search(body):
                    errors.append("the body has no inline [p.N] page markers")
            errors.extend(verify_citations(evidence, citations))
            errors.extend(inline_page_violations(body, evidence))

            if not errors:
                if not body.startswith("###"):
                    body = f"### {heading}\n\n{body}"
                return {
                    "body": body,
                    "citations": citations,
                    "extensions": _clean_extensions(payload.get("extensions")),
                }
            last_errors = errors
            logger.info(
                "Grounded subsection %r failed citation check: %s",
                heading,
                "; ".join(errors[:4]),
            )
            feedback = (
                "\n上一轮输出未通过引用校验 / previous output failed citation checks:\n"
                + "\n".join(f"- {item}" for item in errors[:12])
                + "\n请重写：每个 citation 的 quote 必须逐字来自其 page 的 evidence；"
                + f"页码必须在 p.{evidence.page_start}–p.{evidence.page_end} 内；"
                + "不得写入证据之外的事实。\n"
            )

        raise GenerationFailure(
            "Ungrounded section: citations failed verification: " + "; ".join(last_errors[:6])
        )


# ─────────────────────────────────────────────────────────────────────────────
# Fallback outline when the LLM call fails
# ─────────────────────────────────────────────────────────────────────────────


def _fallback_outline(
    focus_topic: str,
    objectives: list[str],
    target_words: int,
    language: str,
) -> dict[str, Any]:
    if language == "zh":
        roles = [
            ("核心定义", "core"),
            ("典型例子", "example"),
            ("应用 / 比较", "application"),
        ]
        intro = f"本节围绕“{focus_topic}”展开。"
        takeaway = "记住核心定义，并能在例子中识别其应用。"
    else:
        roles = [
            ("Core idea", "core"),
            ("Worked example", "example"),
            ("Applications & contrasts", "application"),
        ]
        intro = f"This section unpacks **{focus_topic}** in three steps."
        takeaway = "Hold on to the definition, then recognise it in real cases."

    per = max(220, target_words // len(roles))
    subs = [
        {
            "heading": h,
            "role": r,
            "focus": (objectives[i] if i < len(objectives) else focus_topic),
            "target_words": per,
        }
        for i, (h, r) in enumerate(roles)
    ]
    return {
        "intro": intro,
        "subsections": subs,
        "key_takeaway": takeaway,
    }


__all__ = ["SectionGenerator"]

"""
BlockGenerator base class
=========================

A BlockGenerator turns a ``Block`` (with ``params``) plus some shared context
(book / chapter / page / KB) into a populated ``Block`` (``payload`` filled,
``status`` set to READY/ERROR).

Generators are stateless and are looked up by ``BlockType`` via
``get_block_registry()``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from dataclasses import dataclass, field
import logging
import re
from typing import Any

from ..models import (
    Block,
    BlockStatus,
    BlockType,
    Chapter,
    ChapterEvidence,
    ExplorationReport,
    Page,
    SourceAnchor,
)
from ..source_evidence import rank_evidence_items
from ..streaming import BookStream

logger = logging.getLogger(__name__)


class GenerationFailure(Exception):
    """Raised by a generator to mark the block as ERROR."""

    def __init__(
        self, message: str, *, kind: str = "", diagnostics: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.diagnostics = diagnostics


ANIMATION_REPAIR_TIMEOUT = "animation_repair_timeout"


def block_failure_kind(block: Block) -> str:
    """Recognize both historical local deadline messages on persisted animation blocks."""
    failure = block.metadata.get("failure")
    kind = str(failure.get("kind") or "") if isinstance(failure, dict) else ""
    if (
        block.type == BlockType.ANIMATION
        and kind in ("", "timeout")
        and re.fullmatch(
            r"animation generation failed: Code repair attempt #\d+ timed out after \d+s\."
            r"(?: This is the local overall repair deadline \(capabilities\.math_animator\.repair_timeout\)\.)?",
            block.error,
        )
    ):
        return ANIMATION_REPAIR_TIMEOUT
    return kind


def generation_error_category(message: str) -> str:
    text = (message or "").lower()
    if any(token in text for token in ("quota", "insufficient", "credit", "billing")):
        return "quota"
    if any(token in text for token in ("unauthorized", "forbidden", "api key", "credential")):
        return "authentication"
    if any(token in text for token in ("rate limit", "too many requests", "429")):
        return "rate_limit"
    # A block type whose generator needs an optional extra that is not
    # installed. Distinct from a provider fault: nothing will fix itself on a
    # retry, and the answer is either to install the extra or to leave that
    # block type out of the book — so it must not land in "unknown", which is
    # what the whole animation family was doing.
    if any(
        token in text
        for token in (
            "requires the optional",
            "pip install",
            "modulenotfounderror",
            "no module named",
            "not installed",
        )
    ):
        return "missing_dependency"
    if any(
        token in text
        for token in (
            "timeout",
            "timed out",
            "connection",
            "provider",
            "connect call failed",
            "stream stalled",
            "transport request failed",
        )
    ):
        return "provider"
    if any(token in text for token in ("parse", "invalid json", "validation")):
        return "content"
    return "unknown"


def _classify_failure(message: str) -> str:
    """Bucket a generator failure so the UI can say whether a retry is worth it.

    Substring matching on an error string is crude, and the ordering is what
    keeps it honest: a provider's own rejection must be recognised as one
    before the heuristics that look for the *model's* misbehaviour get a turn.
    """
    lower = (message or "").lower()
    # First, because a provider's rejection quotes the field it objected to.
    # DeepSeek's "the reasoning_content in the thinking mode must be passed
    # back to the API" was landing in `prompt_leak` — permanently un-retryable,
    # and blaming the model for what was a bug in how we replayed its history.
    if "invalid_request_error" in lower or "must be passed back" in lower:
        return "provider_error"
    if "json" in lower or "object found" in lower or "parse" in lower:
        return "json_parse"
    if "empty" in lower or "did not return" in lower or "returned no" in lower:
        return "empty_response"
    if "timeout" in lower or "timed out" in lower or re.search(r"\bstalled\b", lower):
        return "timeout"
    if "rate limit" in lower or "429" in lower:
        return "rate_limit"
    # `"prompt" in lower` deliberately dropped: it also matches "prompt_tokens",
    # which appears in ordinary usage payloads.
    if "<think" in lower or "reasoning_content" in lower or "system prompt" in lower:
        return "prompt_leak"
    if "api" in lower or "llm" in lower or "provider" in lower:
        return "provider_error"
    return "generator_error"


def _failure_metadata(exc: Exception, source: str) -> dict[str, Any]:
    message = str(exc)
    kind = exc.kind if isinstance(exc, GenerationFailure) else ""
    kind = kind or _classify_failure(message)
    failure = {
        "kind": kind,
        "message": message,
        "retryable": kind
        in {
            "json_parse",
            "empty_response",
            "timeout",
            ANIMATION_REPAIR_TIMEOUT,
            "rate_limit",
            "provider_error",
            "generator_error",
        },
        "source": source,
    }
    if isinstance(exc, GenerationFailure) and exc.diagnostics:
        failure["diagnostics"] = exc.diagnostics
    return failure


@dataclass
class BlockContext:
    """Everything a generator might need outside the block itself."""

    book_id: str
    chapter: Chapter
    page: Page
    block: Block
    language: str = "en"
    knowledge_bases: list[str] = field(default_factory=list)
    rag_enabled: bool = True
    extra: dict[str, Any] = field(default_factory=dict)
    # BookEngine v2 — fed in by ``BookCompiler`` so generators can reuse the
    # exploration sweep instead of re-issuing RAG calls.
    exploration: ExplorationReport | None = None
    #: Post-spine, page-scoped evidence for THIS chapter.  When present it
    #: replaces the pre-spine exploration sweep as the only source pool block
    #: generators may write from.
    chapter_evidence: ChapterEvidence | None = None
    stream: BookStream | None = None

    @property
    def primary_kb(self) -> str | None:
        return self.knowledge_bases[0] if self.knowledge_bases else None

    @property
    def has_chapter_evidence(self) -> bool:
        return self.chapter_evidence is not None and bool(self.chapter_evidence.items)

    def relevant_evidence(self, query: str, *, limit: int = 8) -> list:
        """The chapter's own evidence items, ranked for *query*.

        Unlike :meth:`relevant_chunks` this pool is built from the chapter's
        page range after the spine — not from the pre-spine topic sweep — so
        an index page from another part of the book can never be returned.
        """
        return rank_evidence_items(self.chapter_evidence, query, limit=limit)

    def relevant_chunks(self, query: str, *, limit: int = 6) -> list:
        """Return ``SourceChunk`` objects from ``self.exploration`` that look
        relevant to *query* (cheap keyword overlap heuristic). Empty list when
        no exploration is attached."""
        if self.exploration is None or not self.exploration.chunks:
            return []
        tokens = {t for t in (query or "").lower().split() if len(t) > 2}
        if not tokens:
            return self.exploration.chunks[:limit]

        scored: list[tuple[float, Any]] = []
        for ch in self.exploration.chunks:
            text = (ch.text or "").lower()
            q = (ch.query or "").lower()
            hits = sum(1 for tok in tokens if tok in text or tok in q)
            if hits == 0:
                continue
            scored.append((hits + 0.01 * (ch.score or 0.0), ch))
        scored.sort(key=lambda pair: -pair[0])
        return [ch for _, ch in scored[:limit]]


class BlockGenerator(ABC):
    """Base class for all block generators."""

    block_type: BlockType  # subclasses MUST override

    async def generate(self, ctx: BlockContext) -> Block:
        """Public entry point. Wraps ``_generate`` with status book-keeping."""
        block = ctx.block
        block.status = BlockStatus.GENERATING
        block.error = ""
        try:
            payload, anchors, metadata = await self._generate(ctx)
        except GenerationFailure as exc:
            block.status = BlockStatus.ERROR
            block.error = str(exc)
            block.metadata = {
                **block.metadata,
                "failure": _failure_metadata(exc, self.__class__.__name__),
            }
            return block
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"Generator {self.__class__.__name__} raised: {exc}", exc_info=True)
            block.status = BlockStatus.ERROR
            block.error = str(exc)
            block.metadata = {
                **block.metadata,
                "failure": _failure_metadata(exc, self.__class__.__name__),
            }
            return block

        block.payload = payload or {}
        if anchors:
            block.source_anchors = anchors
        if metadata:
            block.metadata = {**block.metadata, **metadata}
        block.metadata.pop("failure", None)
        block.status = BlockStatus.READY
        return block

    @abstractmethod
    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        """Subclasses return (payload, source_anchors, metadata)."""


class BlockGeneratorRegistry:
    """In-memory registry mapping ``BlockType`` → generator instance."""

    def __init__(self) -> None:
        self._registry: dict[BlockType, BlockGenerator] = {}

    def register(self, generator: BlockGenerator) -> None:
        self._registry[generator.block_type] = generator

    def get(self, block_type: BlockType) -> BlockGenerator | None:
        return self._registry.get(block_type)

    def types(self) -> list[BlockType]:
        return list(self._registry.keys())


_REGISTRY: BlockGeneratorRegistry | None = None


def get_block_registry() -> BlockGeneratorRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = _build_default_registry()
    return _REGISTRY


def _build_default_registry() -> BlockGeneratorRegistry:
    registry = BlockGeneratorRegistry()
    # Lazy imports to avoid circular deps
    from .animation import AnimationGenerator
    from .callout import CalloutGenerator
    from .code import CodeGenerator
    from .concept_graph import ConceptGraphGenerator
    from .deep_dive import DeepDiveGenerator
    from .figure import FigureGenerator
    from .flash_cards import FlashCardsGenerator
    from .interactive import InteractiveGenerator
    from .quiz import QuizGenerator
    from .section import SectionGenerator
    from .text import TextGenerator
    from .timeline import TimelineGenerator
    from .user_note import UserNoteGenerator

    for cls in (
        TextGenerator,
        CalloutGenerator,
        QuizGenerator,
        UserNoteGenerator,
        FigureGenerator,
        InteractiveGenerator,
        AnimationGenerator,
        CodeGenerator,
        TimelineGenerator,
        FlashCardsGenerator,
        DeepDiveGenerator,
        ConceptGraphGenerator,
        SectionGenerator,
    ):
        registry.register(cls())
    return registry


__all__ = [
    "BlockContext",
    "BlockGenerator",
    "BlockGeneratorRegistry",
    "GenerationFailure",
    "get_block_registry",
]

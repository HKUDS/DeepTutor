"""Choose boundaries from previews and build passages exclusively from the source."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Iterator
import logging
from pathlib import Path
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from deeptutor.reading.extract import extract_material

from .llm import structured
from .models import ModelUnavailable, Text

logger = logging.getLogger(__name__)
WINDOW_PARAGRAPHS = 48
WINDOW_WORDS = 4000
TARGET_WORDS = 600
MAX_PASSAGE_WORDS = 1000
SPLIT_TIMEOUT = 35

_SPLIT_PROMPT = """Split these indexed English paragraphs into coherent reading passages.
The input has only word counts and short excerpts. Choose topic changes and give each
passage a concise English title. Aim for 400–800 words when length permits. Ranges
are inclusive and must cover every supplied index once, in order. Return only
{"articles":[{"title":"...","start_paragraph":0,"end_paragraph":6}]} using the supplied
absolute indices. Do not return prose, summaries or rewritten text."""


class Boundary(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    title: Annotated[Text, Field(max_length=200)]
    start_paragraph: int
    end_paragraph: int


class Boundaries(BaseModel):
    articles: Annotated[list[Boundary], Field(min_length=1)]


def extract_paragraphs(path: Path) -> tuple[str, list[str]]:
    extraction = extract_material(path)
    return extraction.title, normalize_paragraphs(extraction.units)


def normalize_paragraphs(units: Iterable[str]) -> list[str]:
    paragraphs = []
    for unit in units:
        normalized = unit.replace("\r\n", "\n").replace("\r", "\n")
        for block in re.split(r"\n[^\S\n]*\n+", normalized):
            block = block.strip()
            if block:
                paragraphs.extend(_readable_blocks(block))
    return paragraphs


def _readable_blocks(block: str) -> Iterator[str]:
    # Some EPUB chapters and PDF pages have no paragraph separators. Keep all
    # original internal characters and prefer existing line/sentence boundaries.
    if len(block.split()) <= MAX_PASSAGE_WORDS:
        yield block
        return
    words = list(re.finditer(r"\S+", block))
    start = 0
    while len(words) - start > MAX_PASSAGE_WORDS:
        cut = start + TARGET_WORDS
        for i in range(cut, start + 400, -1):
            gap = block[words[i - 1].end() : words[i].start()]
            if "\n" in gap or words[i - 1].group().endswith((".", "!", "?")):
                cut = i
                break
        yield block[words[start].start() : words[cut - 1].end()]
        start = cut
    yield block[words[start].start() :]


def _windows(counts: list[int]) -> Iterator[tuple[int, int]]:
    start = size = 0
    for i, count in enumerate(counts):
        if i > start and (i - start >= WINDOW_PARAGRAPHS or size + count > WINDOW_WORDS):
            yield start, i
            start, size = i, 0
        size += count
    if start < len(counts):
        yield start, len(counts)


def validate_boundaries(payload: dict, start: int, stop: int, counts: list[int]) -> list[Boundary]:
    boundaries = Boundaries.model_validate(payload).articles
    cursor = start
    for item in boundaries:
        end = item.end_paragraph
        if item.start_paragraph != cursor or not cursor <= end < stop:
            raise ValueError("Passage ranges must be contiguous and within the window.")
        if end > cursor and sum(counts[cursor : end + 1]) > MAX_PASSAGE_WORDS:
            raise ValueError("Divide the oversized passage at a paragraph boundary.")
        cursor = end + 1
    if cursor != stop:
        raise ValueError("The ranges must include the final paragraph.")
    return boundaries


def _fallback(paragraphs: list[str], counts: list[int], start: int, stop: int) -> list[Boundary]:
    boundaries = []
    first, size = start, 0
    for i in range(start, stop):
        size += counts[i]
        if i + 1 == stop or size >= TARGET_WORDS or size + counts[i + 1] > 800:
            title = " ".join(paragraphs[first].split()[:8])[:100]
            boundaries.append(Boundary(title=title, start_paragraph=first, end_paragraph=i))
            first, size = i + 1, 0
    return boundaries


async def split_passages(paragraphs: list[str]) -> list[tuple[str, str]]:
    if not paragraphs:
        raise ValueError("The material has no readable paragraphs.")
    counts = [len(p.split()) for p in paragraphs]
    passages = []
    # One deadline for the upload, including all retries and windows. A down
    # provider should not cost another timeout for every chapter of a book.
    deadline = asyncio.get_running_loop().time() + SPLIT_TIMEOUT
    model_available = True
    for start, stop in _windows(counts):
        boundaries = None
        if model_available:
            previews = [
                {
                    "index": i,
                    "word_count": counts[i],
                    "head": paragraphs[i][:70],
                    "tail": paragraphs[i][-50:],
                }
                for i in range(start, stop)
            ]
            try:
                async with asyncio.timeout_at(deadline):
                    boundaries = await structured(
                        _SPLIT_PROMPT,
                        {"paragraphs": previews},
                        lambda data: validate_boundaries(data, start, stop, counts),
                        max_tokens=2400,
                    )
            except (TimeoutError, ModelUnavailable):
                logger.info("Using paragraph word counts for the remaining reading passages.")
                model_available = False
        if boundaries is None:
            boundaries = _fallback(paragraphs, counts, start, stop)
        passages.extend(
            (b.title, "\n\n".join(paragraphs[b.start_paragraph : b.end_paragraph + 1]))
            for b in boundaries
        )
    return passages

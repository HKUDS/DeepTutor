"""A page can alternate short sections with their visuals (#2603)."""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import AsyncMock

import pytest

from deeptutor.book.agents import page_planner as planner
from deeptutor.book.blocks import _llm_writer, callout, section
from deeptutor.book.blocks._prompts import get_book_prompt, load_book_prompts
from deeptutor.book.blocks.base import BlockContext
from deeptutor.book.blocks.callout import CalloutGenerator
from deeptutor.book.blocks.quiz import QuizGenerator
from deeptutor.book.blocks.section import SectionGenerator
from deeptutor.book.models import Block, BlockType, Chapter, Page

_CHAPTER = Chapter(
    id="ch_limits",
    title="Limits",
    summary="From intuition to epsilon-delta.",
    content_type="concept",
)


def _interleaved(pairs: int) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for index in range(pairs):
        blocks.append(
            {
                "type": "section",
                "focus": f"Concept {index}",
                "params": {"role": "core", "target_words": 300},
            }
        )
        blocks.append({"type": "figure", "focus": f"Picture {index}"})
    return blocks


async def _plan(monkeypatch, blocks: Any, **kwargs: Any) -> list[Block]:
    monkeypatch.setattr(planner, "llm_json", AsyncMock(return_value={"blocks": blocks}))
    return await planner.SectionArchitect(phase=2).plan_blocks_async(_CHAPTER, **kwargs)


def _section_words(blocks: list[Block]) -> list[int]:
    return [b.params["target_words"] for b in blocks if b.type == BlockType.SECTION]


def _context(block: Block, language: str = "en") -> BlockContext:
    return BlockContext(
        book_id="book",
        chapter=_CHAPTER,
        page=Page(book_id="book", chapter_id=_CHAPTER.id),
        block=block,
        language=language,
        rag_enabled=False,
    )


# ── Planner ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_plan_keeps_twenty_interleaved_blocks_in_order(monkeypatch) -> None:
    blocks = await _plan(monkeypatch, _interleaved(12))

    assert [b.type for b in blocks] == [BlockType.SECTION, BlockType.FIGURE] * 10
    assert blocks[-1].params["focus"] == "Picture 9"
    assert _section_words(blocks) == [300] * 10


@pytest.mark.asyncio
async def test_unusable_items_do_not_use_up_the_block_limit(monkeypatch) -> None:
    junk: list[Any] = [{"type": "deep_dive"}, "text", {"type": "nonsense"}] * 8

    blocks = await _plan(monkeypatch, junk + _interleaved(10))

    assert len(blocks) == 20


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("requested", "expected"),
    [(400, 400), ("400", 400), (40, 150), (90_000, 2500)],
)
async def test_requested_section_length_is_kept_within_bounds(
    monkeypatch, requested, expected
) -> None:
    blocks = await _plan(monkeypatch, [{"type": "section", "params": {"target_words": requested}}])

    assert _section_words(blocks) == [expected]


@pytest.mark.asyncio
@pytest.mark.parametrize("unusable", [None, "short", -5, 0, [300], float("nan"), float("inf")])
async def test_sections_without_a_length_share_one_page(monkeypatch, unusable) -> None:
    item = {"type": "section", "params": {"target_words": unusable}}

    assert _section_words(await _plan(monkeypatch, [item])) == [1800]
    assert _section_words(await _plan(monkeypatch, [item] * 9)) == [400] * 9


@pytest.mark.asyncio
@pytest.mark.parametrize(("depth", "expected"), [("brief", 200), ("standard", 400), ("deep", 640)])
async def test_depth_still_scales_planned_sections(monkeypatch, depth, expected) -> None:
    item = {"type": "section", "params": {"target_words": 400}}

    assert _section_words(await _plan(monkeypatch, [item], depth=depth)) == [expected]


@pytest.mark.asyncio
async def test_plan_call_has_room_for_a_full_page(monkeypatch) -> None:
    """The provider must be asked for more than ``llm_json``'s 2600 floor."""
    budgets: list[int] = []

    async def fake_llm_text(**kwargs: Any) -> str:
        budgets.append(kwargs["max_tokens"])
        return json.dumps({"blocks": _interleaved(10)})

    monkeypatch.setattr(_llm_writer, "llm_text", fake_llm_text)

    blocks = await planner.SectionArchitect(phase=2).plan_blocks_async(_CHAPTER)

    assert budgets == [4000]
    assert len(blocks) == 20


@pytest.mark.asyncio
async def test_capped_plan_falls_back_with_a_warning(monkeypatch, caplog) -> None:
    async def capped(**kwargs: Any) -> str:
        kwargs["outcome"].finish_reason = "length"
        return '{"blocks":[{"type":"section"},{"type":'

    monkeypatch.setattr(_llm_writer, "llm_text", capped)
    architect = planner.SectionArchitect(phase=2)

    with caplog.at_level(logging.WARNING, logger=planner.__name__):
        blocks = await architect.plan_blocks_async(_CHAPTER)

    assert [b.type for b in blocks] == [b.type for b in architect.plan_blocks(_CHAPTER)]
    assert "no usable plan for chapter ch_limits" in caplog.text


# ── Section ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (150, (1, 1, 150, 150)),
        (300, (1, 1, 300, 300)),
        (600, (1, 2, 300, 520)),
        (900, (2, 3, 300, 450)),
        (1800, (3, 5, 360, 520)),
        (4000, (3, 5, 520, 520)),
    ],
)
def test_outline_shape_follows_target_words(words, expected) -> None:
    assert section._outline_shape(words) == expected


def test_outline_shape_is_consistent_for_every_length() -> None:
    for words in range(-10, 5000):
        shape = section._outline_shape(words)
        assert 1 <= shape.min_count <= shape.max_count <= 5
        assert 120 <= shape.min_words <= shape.max_words <= 520


async def _write_section(monkeypatch, *, target_words: int, outline: Any, language: str = "en"):
    prompts: list[str] = []

    async def fake_json(**kwargs: Any) -> dict[str, Any]:
        prompts.append(kwargs["user_prompt"])
        if isinstance(outline, Exception):
            raise outline
        return outline

    monkeypatch.setattr(section, "llm_json", fake_json)
    monkeypatch.setattr(section, "llm_text", AsyncMock(return_value="### H\n\nBody."))
    block = Block(type=BlockType.SECTION, params={"focus": "Epsilon", "target_words": target_words})
    payload, _anchors, _meta = await SectionGenerator()._generate(_context(block, language))
    return payload, prompts[0]


@pytest.mark.asyncio
async def test_short_section_is_one_subsection_even_if_the_outline_overruns(monkeypatch) -> None:
    outline = {
        "intro": "Start here.",
        "subsections": [{"heading": f"Part {i}", "target_words": 340} for i in range(4)],
    }

    payload, prompt = await _write_section(monkeypatch, target_words=300, outline=outline)

    assert [s["heading"] for s in payload["subsections"]] == ["Part 0"]
    assert payload["subsections"][0]["target_words"] == 300
    assert payload["key_takeaway"] == ""
    assert "Subsections: 1\n" in prompt
    assert "Words per subsection: 300\n" in prompt


@pytest.mark.asyncio
async def test_long_section_keeps_its_subsections(monkeypatch) -> None:
    outline = {"subsections": [{"heading": f"Part {i}", "target_words": 400} for i in range(5)]}

    payload, prompt = await _write_section(monkeypatch, target_words=1800, outline=outline)

    assert len(payload["subsections"]) == 5
    assert "Subsections: 3-5\n" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en", "zh"])
@pytest.mark.parametrize(
    ("words", "expected"), [(300, [300]), (600, [300, 300]), (1800, [600] * 3)]
)
async def test_fallback_outline_respects_the_target(monkeypatch, language, words, expected) -> None:
    payload, _prompt = await _write_section(
        monkeypatch, target_words=words, outline=RuntimeError("offline"), language=language
    )

    assert [s["target_words"] for s in payload["subsections"]] == expected


# ── Blocks that follow a concept ─────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en", "zh"])
async def test_callout_covers_its_own_concept(monkeypatch, language) -> None:
    write = AsyncMock(return_value="Remember this.")
    monkeypatch.setattr(callout, "llm_text", write)

    for params in ({"focus": "One-sided limits"}, {}):
        block = Block(type=BlockType.CALLOUT, params=params)
        await CalloutGenerator()._generate(_context(block, language))

    focused, plain = [call.kwargs["user_prompt"] for call in write.await_args_list]
    assert "One-sided limits" in focused
    clause = get_book_prompt(load_book_prompts("callout", language), "focus_clause")
    assert focused.replace(clause.format(focus="One-sided limits").rstrip(), "") == plain


@pytest.mark.asyncio
async def test_quiz_covers_its_own_concept(monkeypatch) -> None:
    from deeptutor.agents.question import pipeline

    topics: list[str] = []

    class FakePipeline:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def run(self, **kwargs: Any) -> dict[str, Any]:
            topics.append(kwargs["user_message"])
            return {"summary": {"results": [{"qa_pair": {"question": "Q?"}}]}}

    monkeypatch.setattr(pipeline, "QuestionPipeline", FakePipeline)

    for params in ({"focus": "One-sided limits"}, {}):
        await QuizGenerator()._generate(_context(Block(type=BlockType.QUIZ, params=params)))

    assert topics[0] == f"{topics[1]}\n\n[Quiz focus: One-sided limits]"


@pytest.mark.parametrize("language", ["en", "zh"])
def test_architect_prompt_describes_the_interleaved_page(language) -> None:
    system_prompt, _user = planner._architect_prompts(language)

    assert "5-20" in system_prompt
    assert "200-2500" in system_prompt

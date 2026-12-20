"""Grounded quizzes: chapter evidence only, every answer carries a verified quote."""

from __future__ import annotations

import pytest

from deeptutor.book.blocks.base import BlockContext
from deeptutor.book.blocks.quiz import QuizGenerator
from deeptutor.book.models import (
    Block,
    BlockStatus,
    BlockType,
    Chapter,
    Page,
    SourceSection,
)
from deeptutor.book.source_evidence import build_chapter_evidence

PAGE_10 = (
    "Self-attention relates each token to other tokens. A query is compared "
    "with every key. The softmax weights are applied to the values."
)


def _ctx():
    chapter = Chapter(
        id="ch_quiz",
        title="2. Large Language Models",
        source_page_start=10,
        source_page_end=11,
        source_sections=[SourceSection(title="Attention", page=10, page_end=10)],
    )
    evidence = build_chapter_evidence(
        book_id="bk_test",
        chapter=chapter,
        page_texts={10: PAGE_10, 11: "KV caching stores keys and values."},
    )
    block = Block(
        type=BlockType.QUIZ,
        params={"num_questions": 1, "difficulty": "medium"},
    )
    return BlockContext(
        book_id="bk_test",
        chapter=chapter,
        page=Page(id="pg_test", book_id="bk_test", chapter_id="ch_quiz"),
        block=block,
        language="zh",
        knowledge_bases=["kb_test"],
        chapter_evidence=evidence,
    )


def _question(page: int, quote: str) -> dict:
    return {
        "questions": [
            {
                "question_id": "q_1",
                "question": "What is compared with every key?",
                "question_type": "choice",
                "options": {
                    "A": "the query",
                    "B": "the weight",
                    "C": "the token",
                    "D": "the cache",
                },
                "correct_answer": "A",
                "explanation": "The page says a query is compared with every key [p.10].",
                "difficulty": "medium",
                "evidence": {"page": page, "quote": quote},
            }
        ]
    }


@pytest.mark.asyncio
async def test_grounded_quiz_uses_chapter_evidence_and_verifies_quote(monkeypatch) -> None:
    from deeptutor.book.blocks import quiz as quiz_mod

    calls: list[dict] = []

    async def fake_llm_json(**kwargs):
        calls.append(kwargs)
        return _question(10, "A query is compared with every key.")

    monkeypatch.setattr(quiz_mod, "llm_json", fake_llm_json)
    ctx = _ctx()
    await QuizGenerator().generate(ctx)
    assert ctx.block.status == BlockStatus.READY
    q = ctx.block.payload["questions"][0]
    assert q["correct_answer"] == "A"
    assert q["evidence"]["page"] == 10
    assert ctx.block.metadata["grounded"] is True
    assert any(a.page == 10 for a in ctx.block.source_anchors)
    # question source is the page-scoped chapter evidence, not the whole KB
    assert "Source evidence" in calls[0]["user_prompt"]
    assert "p.10" in calls[0]["user_prompt"]


@pytest.mark.asyncio
async def test_grounded_quiz_rejects_a_quote_from_outside_its_claimed_page(monkeypatch) -> None:
    from deeptutor.book.blocks import quiz as quiz_mod

    calls: list[dict] = []

    async def fake_llm_json(**kwargs):
        calls.append(kwargs)
        # page is inside the chapter but the quote is not on that page
        return _question(10, "KV caching stores keys and values on this page")

    monkeypatch.setattr(quiz_mod, "llm_json", fake_llm_json)
    ctx = _ctx()
    await QuizGenerator().generate(ctx)
    assert ctx.block.status == BlockStatus.ERROR
    assert "Ungrounded quiz" in ctx.block.error
    assert "not found verbatim" in ctx.block.error
    assert len(calls) == 2  # initial + corrective retry


@pytest.mark.asyncio
async def test_grounded_quiz_rejects_pages_outside_the_chapter_range(monkeypatch) -> None:
    from deeptutor.book.blocks import quiz as quiz_mod

    async def fake_llm_json(**kwargs):
        return _question(579, "A query is compared with every key.")

    monkeypatch.setattr(quiz_mod, "llm_json", fake_llm_json)
    ctx = _ctx()
    await QuizGenerator().generate(ctx)
    assert ctx.block.status == BlockStatus.ERROR
    assert "outside chapter range" in ctx.block.error


def test_grounded_question_validation_normalises_choice_answer_and_evidence() -> None:
    ctx = _ctx()
    questions, errors = QuizGenerator._validate_grounded_questions(
        _question(10, "A query is compared with every key.")["questions"],
        ctx.chapter_evidence,
        count=1,
    )
    assert errors == []
    assert questions[0]["question_type"] == "choice"
    assert questions[0]["correct_answer"] == "A"
    assert questions[0]["evidence"]["page"] == 10

    bad, errs = QuizGenerator._validate_grounded_questions(
        [
            {
                "question": "Q",
                "question_type": "choice",
                "options": {"A": "x"},
                "correct_answer": "B",
                "evidence": {"page": 10, "quote": "short"},
            }
        ],
        ctx.chapter_evidence,
        count=1,
    )
    assert bad and errs

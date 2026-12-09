"""Regression coverage for duplicate quiz plans and page compilation."""

from unittest.mock import AsyncMock, Mock

import pytest

from deeptutor.book.agents import page_planner as planner
from deeptutor.book.blocks.base import BlockContext, GenerationFailure
from deeptutor.book.blocks.quiz import QuizGenerator
from deeptutor.book.blocks.section import SectionGenerator
from deeptutor.book.compiler import BookCompiler, CompilerOptions
from deeptutor.book.models import (
    Block,
    BlockStatus,
    BlockType,
    Chapter,
    ContentType,
    Page,
    PageStatus,
)

_QUIZ = {"type": "quiz", "focus": "Derive the result", "params": {"difficulty": "easy"}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("second", "expected"),
    [
        (_QUIZ, 1),
        ({"type": " QUIZ ", "params": {"focus": "Derive the result", "difficulty": "easy"}}, 1),
        ({**_QUIZ, "focus": "Apply the result"}, 2),
        ({**_QUIZ, "params": {"difficulty": "hard"}}, 2),
        ({**_QUIZ, "transition_in": "Try it again after the proof"}, 2),
    ],
    ids=["exact", "normalized", "different-focus", "different-parameters", "different-transition"],
)
async def test_quiz_plan(monkeypatch, second, expected):
    monkeypatch.setattr(
        planner,
        "llm_json",
        AsyncMock(return_value={"blocks": [_QUIZ, {"type": "section"}, second]}),
    )

    blocks = await planner.SectionArchitect().plan_blocks_async(Chapter(title="Mechanics"))

    assert [block.type for block in blocks] == (
        [BlockType.QUIZ, BlockType.SECTION] + [BlockType.QUIZ] * (expected - 1)
    )


def test_static_practice_plan_keeps_both_quizzes():
    chapter = Chapter(title="Mechanics", content_type=ContentType.PRACTICE)

    blocks = planner.SectionArchitect().plan_blocks(chapter)

    assert [block.params["difficulty"] for block in blocks if block.type == BlockType.QUIZ] == [
        "easy",
        "hard",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("second", "expected_status"),
    [
        (_QUIZ, PageStatus.READY),
        ({**_QUIZ, "params": {"difficulty": "hard"}}, PageStatus.PARTIAL),
    ],
    ids=["duplicate", "distinct"],
)
async def test_quiz_failure_page_status(monkeypatch, second, expected_status):
    monkeypatch.setattr(
        planner,
        "llm_json",
        AsyncMock(return_value={"blocks": [{"type": "section"}, _QUIZ, second]}),
    )
    monkeypatch.setattr(
        SectionGenerator, "_generate", AsyncMock(return_value=({"body": "The lesson"}, [], {}))
    )
    attempts = []

    async def generate_quiz(_self, ctx: BlockContext):
        attempts.append(ctx.block.id)
        if len(attempts) > 1:
            raise GenerationFailure("no questions generated")
        return {"questions": [{"question": "Why?"}]}, [], {}

    monkeypatch.setattr(QuizGenerator, "_generate", generate_quiz)
    chapter = Chapter(title="Mechanics")
    page = Page(book_id="bk_test", chapter_id=chapter.id)
    storage = Mock()
    storage.load_book.return_value = None
    stream = Mock(book_event=AsyncMock())
    compiler = BookCompiler(storage=storage, options=CompilerOptions(block_retry_attempts=0))

    result = await compiler.compile_page(
        book_id=page.book_id, chapter=chapter, page=page, stream=stream
    )

    assert result.status == expected_status
    assert stream.book_event.await_args.args[1]["status"] == expected_status.value
    if expected_status == PageStatus.READY:
        assert len(attempts) == 1
        assert result.error == ""
    else:
        assert len(attempts) == 2
        assert result.blocks[-1].status == BlockStatus.ERROR
        assert result.error == "1/3 blocks failed."


@pytest.mark.asyncio
async def test_existing_page_recovers_without_regenerating_its_ready_quizzes(monkeypatch):
    quiz = Block(
        id="ready_quiz",
        type=BlockType.QUIZ,
        status=BlockStatus.READY,
        params={"difficulty": "easy", "anchors": []},
        payload={"questions": [{"question": "Why?"}]},
    )
    failed = quiz.model_copy(
        update={"id": "failed_quiz", "status": BlockStatus.ERROR, "payload": {}}
    )
    another_ready = quiz.model_copy(
        update={"id": "another_ready_quiz", "payload": {"questions": [{"question": "How?"}]}}
    )
    manual_quiz = Block(id="manual_quiz", type=BlockType.QUIZ, params={"difficulty": "easy"})
    chapter = Chapter(title="Mechanics")
    page = Page(
        book_id="bk_test",
        chapter_id=chapter.id,
        blocks=[failed, quiz, another_ready, manual_quiz],
        status=PageStatus.PARTIAL,
        error="1/4 blocks failed.",
    )
    generate_quiz = AsyncMock(return_value=({"questions": [{"question": "When?"}]}, [], {}))
    monkeypatch.setattr(QuizGenerator, "_generate", generate_quiz)
    storage = Mock()
    compiler = BookCompiler(storage=storage)

    result = await compiler.compile_page(
        book_id=page.book_id, chapter=chapter, page=page, stream=Mock(book_event=AsyncMock())
    )

    assert result.status == PageStatus.READY
    assert result.error == ""
    assert [block.id for block in result.blocks] == [quiz.id, another_ready.id, manual_quiz.id]
    generate_quiz.assert_awaited_once()
    assert generate_quiz.await_args.args[0].block.id == manual_quiz.id
    assert storage.save_page.call_args.args[0].status == PageStatus.READY

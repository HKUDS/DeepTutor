"""Quiz plan recovery through the public book routes."""

from unittest.mock import AsyncMock

import pytest

from deeptutor.book.blocks.base import GenerationFailure
from deeptutor.book.blocks.quiz import QuizGenerator
from deeptutor.book.models import Block, BlockStatus, BlockType, PageStatus, Progress, QuizAttempt
from tests.api.test_book_chapter_crud import _client, _seed


def _planned_quiz(chapter, block_id, *, ready=True, marked=True):
    return Block(
        id=block_id,
        type=BlockType.QUIZ,
        status=BlockStatus.READY if ready else BlockStatus.ERROR,
        params={
            "chapter_title": chapter.title,
            "chapter_summary": chapter.summary,
            "objectives": chapter.learning_objectives,
            "anchors": [],
        },
        payload={"questions": [{"question_id": "question", "question": "Why?"}]} if ready else {},
        metadata={"origin": "page_planner"} if marked else {},
    )


def _fixture(tmp_path, monkeypatch):
    client, storage = _client(tmp_path, monkeypatch)
    _seed(storage)
    page = storage.load_page("bk", "pg_0")
    chapter = storage.load_spine("bk").chapter_by_id(page.chapter_id)
    generate = AsyncMock(
        return_value=({"questions": [{"question_id": "question", "question": "Why?"}]}, [], {})
    )
    monkeypatch.setattr(QuizGenerator, "_generate", generate)
    return client, storage, page, chapter, generate


def test_force_compile_keeps_ready_quiz_ids_and_attempts(tmp_path, monkeypatch):
    client, storage, page, chapter, generate = _fixture(tmp_path, monkeypatch)
    page.blocks = [
        _planned_quiz(chapter, "q1"),
        _planned_quiz(chapter, "q2"),
        _planned_quiz(chapter, "empty_plan", ready=False),
    ]
    storage.save_page(page)
    storage.save_progress(
        Progress(
            book_id="bk",
            quiz_attempts=[
                QuizAttempt(block_id=block.id, page_id=page.id, question_id="question")
                for block in page.blocks[:2]
            ],
        )
    )

    response = client.post(
        "/api/books/compile-page", json={"book_id": "bk", "page_id": page.id, "force": True}
    )

    assert response.status_code == 200, response.text
    stored = storage.load_page("bk", page.id)
    assert stored.status == PageStatus.READY
    assert [block.id for block in stored.blocks] == ["q1", "q2"]
    assert [call.args[0].block.id for call in generate.await_args_list] == ["q1", "q2"]
    assert [attempt.block_id for attempt in storage.load_progress("bk").quiz_attempts] == [
        "q1",
        "q2",
    ]


@pytest.mark.parametrize("force", [False, True], ids=["resume", "force"])
def test_deferred_manual_quiz_keeps_its_id(tmp_path, monkeypatch, force):
    client, storage, page, chapter, generate = _fixture(tmp_path, monkeypatch)
    planned = _planned_quiz(chapter, "planned")
    unknown = _planned_quiz(chapter, "unknown", ready=False, marked=False)
    redundant = _planned_quiz(chapter, "redundant", ready=False)
    page.blocks = [planned, unknown, redundant]
    page.status = PageStatus.PARTIAL
    storage.save_page(page)

    inserted = client.post(
        "/api/books/insert-block",
        json={
            "book_id": "bk",
            "page_id": page.id,
            "block_type": "quiz",
            "params": planned.params,
            "compile_now": False,
        },
    )
    assert inserted.status_code == 200, inserted.text
    manual = inserted.json()["block"]
    assert manual["status"] == "pending"
    assert manual["metadata"]["origin"] == "manual"
    generate.assert_not_awaited()

    compiled = client.post(
        "/api/books/compile-page", json={"book_id": "bk", "page_id": page.id, "force": force}
    )

    assert compiled.status_code == 200, compiled.text
    stored = storage.load_page("bk", page.id)
    assert stored.status == PageStatus.READY
    assert [block.id for block in stored.blocks] == [planned.id, unknown.id, manual["id"]]
    assert all(block.status == BlockStatus.READY for block in stored.blocks)


def test_resume_keeps_the_quiz_id_when_forced_generation_failed(tmp_path, monkeypatch):
    client, storage, page, chapter, generate = _fixture(tmp_path, monkeypatch)
    page.blocks = [_planned_quiz(chapter, "q1"), _planned_quiz(chapter, "q2")]
    storage.save_page(page)
    success = generate.return_value
    generate.side_effect = [success, GenerationFailure("model repeated its system prompt"), success]
    request = {"book_id": "bk", "page_id": page.id}

    failed = client.post("/api/books/compile-page", json={**request, "force": True})
    assert failed.status_code == 200, failed.text
    assert failed.json()["page"]["status"] == "partial"

    resumed = client.post("/api/books/compile-page", json=request)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["page"]["status"] == "ready"
    assert [block.id for block in storage.load_page("bk", page.id).blocks] == ["q1", "q2"]

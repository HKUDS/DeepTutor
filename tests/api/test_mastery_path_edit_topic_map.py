"""Regression tests for the outline-overwrite guard (#3223).

Editing a topic's map must carry a `base_revision` and be rejected with 409
when the stored progress has moved on, so a stale editor snapshot (a second
tab, or a save racing a tutor turn) can no longer silently overwrite another
session's outline edits and progress.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from deeptutor.api.routers import mastery_path as router
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
)


def _request(base_revision: int | None) -> router.EditTopicMapRequest:
    if base_revision is None:
        # The field is required: omit it entirely to assert request validation.
        return router.EditTopicMapRequest.model_construct(
            modules=[router.ModuleInput(name="Module", order=0)],
        )
    return router.EditTopicMapRequest(
        modules=[
            router.ModuleInput(
                name="Module",
                order=0,
                objective="Original objective",
                knowledge_points=[
                    router.KnowledgePointInput(
                        id="kp1", name="Objective", type=KnowledgeType.CONCEPT, module_id=""
                    )
                ],
            )
        ],
        base_revision=base_revision,
    )


def _store(load_return) -> SimpleNamespace:
    """A store stub that satisfies _exclusive_path_mutation as well as load().

    A `__path_api__` lease short-circuits tutor cancellation before the
    legacy session enumeration runs, keeping the stub surface minimal.
    """
    return SimpleNamespace(
        load=Mock(return_value=load_return),
        get_path_lease=lambda _book_id: SimpleNamespace(session_id="__path_api__", turn_id="op"),
        acquire_path_lease=Mock(),
        release_path_lease=Mock(),
    )


@pytest.mark.asyncio
async def test_edit_topic_map_requires_base_revision():
    with pytest.raises(ValidationError):
        router.EditTopicMapRequest(modules=[router.ModuleInput(name="Module", order=0)])


@pytest.mark.asyncio
async def test_edit_topic_map_rejects_stale_base_revision(monkeypatch):
    progress = LearningProgress(book_id="path")
    progress.version = 7
    store = _store(progress)
    monkeypatch.setattr(router, "LearningStore", lambda: store)

    with pytest.raises(HTTPException) as exc:
        await router.edit_topic_map("path", _request(base_revision=5))

    assert exc.value.status_code == 409
    assert "changed concurrently" in exc.value.detail
    assert "expected revision 5" in exc.value.detail
    assert "current revision 7" in exc.value.detail


@pytest.mark.asyncio
async def test_edit_topic_map_rejects_missing_progress(monkeypatch):
    store = _store(None)
    monkeypatch.setattr(router, "LearningStore", lambda: store)

    with pytest.raises(HTTPException) as exc:
        await router.edit_topic_map("path", _request(base_revision=1))

    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_edit_topic_map_accepts_current_revision_and_keeps_objective(monkeypatch):
    progress = LearningProgress(book_id="path")
    progress.version = 7
    progress.modules = [
        LearningModule(
            id="m1",
            name="Module",
            order=0,
            knowledge_points=[
                KnowledgePoint(
                    id="kp1", name="Old objective", type=KnowledgeType.CONCEPT, module_id="m1"
                )
            ],
        )
    ]
    store = _store(progress)
    monkeypatch.setattr(router, "LearningStore", lambda: store)

    captured: dict = {}

    def fake_materialize(path_id, payloads, **kwargs):
        captured["payloads"] = payloads
        return [
            SimpleNamespace(
                id="m1",
                name=payloads[0]["name"],
                order=0,
                knowledge_points=[
                    SimpleNamespace(
                        id="kp1", client_ref="", prerequisite_ids=[], topic_source_ids=[]
                    )
                ],
                objective=None,
            )
        ]

    monkeypatch.setattr("deeptutor.learning.topic_generation.materialize_modules", fake_materialize)
    monkeypatch.setattr("deeptutor.learning.topic_generation.TopicGenerationError", Exception)

    replace = Mock()
    service = SimpleNamespace(replace_modules_for_path=replace)
    monkeypatch.setattr(router, "LearningService", lambda _store: service)
    monkeypatch.setattr(router, "_topic_payload", Mock(return_value={"ok": True}))

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def fake_mutation(_path_id):
        yield

    monkeypatch.setattr(router, "_exclusive_path_mutation", fake_mutation)

    result = await router.edit_topic_map("path", _request(base_revision=7))

    assert result == {"ok": True}
    replace.assert_called_once()
    assert replace.call_args.kwargs["event_type"] == "topic.map_edited"
    # The authored objective must survive the round-trip into the payload so an
    # edit that only touches names cannot blank the module objective.
    assert captured["payloads"][0]["objective"] == "Original objective"

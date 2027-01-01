"""Stale/changed evidence recovery must not sell a focus as grading evidence.

The stale/changed-packet branch of the lesson gate used to tell the tutor
to revalidate "with the learner's specific focus" — the one preparation
call whose packet ``mastery_assess`` refuses as evidence. That left the
failed-evidence recovery path looping against the same refusal as the
assessment road fixed earlier. These tests pin the unified guidance:
teaching may use a focus, assessment must reprepare an objective-scoped
packet first.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
from deeptutor.core.context import UnifiedContext
from deeptutor.learning import lesson_evidence, prerequisite_check, storage


@pytest.fixture
def preparation(monkeypatch):
    progress = SimpleNamespace(
        book_id="path",
        modules=[object()],
        lesson_evidence={},
        pending_question=None,
        assessment_evidence={},
    )
    store = SimpleNamespace(load=Mock(return_value=progress), get_topic=Mock(return_value=object()))
    monkeypatch.setattr(storage, "LearningStore", lambda: store)
    monkeypatch.setattr(prerequisite_check, "lesson_objective_id", lambda *_: "next")
    monkeypatch.setattr(lesson_evidence, "objective_fingerprint", lambda *args: "current")
    cache = Mock(return_value=None)
    scope = Mock(return_value={"selected": ["lesson.pdf"]})
    paid = AsyncMock(side_effect=lesson_evidence.LessonUnavailable("Coverage incomplete"))
    monkeypatch.setattr(lesson_evidence, "selected_scope", scope)
    monkeypatch.setattr(lesson_evidence, "cached_lesson", cache)
    monkeypatch.setattr(lesson_evidence, "prepare_lesson", paid)
    stream = SimpleNamespace(sources=AsyncMock())
    return SimpleNamespace(
        progress=progress,
        store=store,
        scope=scope,
        cache=cache,
        paid=paid,
        stream=stream,
        pipeline=MasteryLoopPipeline(language="en"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure_reason",
    ["Selected sources changed", "Originals are no longer readable"],
)
async def test_stale_packet_recovery_points_assessment_at_objective_preparation(
    preparation, failure_reason
):
    """A stale or changed packet must guide grading to a focus-free reprepare."""
    preparation.cache.side_effect = lesson_evidence.LessonUnavailable(failure_reason)
    context = UnifiedContext(
        user_message="Continue the lesson", metadata={"mastery_path_id": "path"}
    )
    messages = []
    assert (
        await preparation.pipeline.prepare_model_request(context, preparation.stream, messages)
        == []
    )
    notice = messages[-1]["content"]
    # The failure is why the packet is unreachable…
    assert failure_reason in notice
    # …teaching keeps the focused route…
    assert "mastery_prepare_lesson" in notice
    assert "specific focus" in notice
    # …but assessment guidance is unified with the no-cache branch: a
    # focus-free reprepare is required before mastery_assess.
    assert "Before mastery_assess, call mastery_prepare_lesson without a focus" in notice
    assert "objective-scoped" in notice
    assert "refused as assessment evidence" in notice
    preparation.paid.assert_not_awaited()


@pytest.mark.asyncio
async def test_stale_packet_recovery_never_asks_for_a_focused_assessment(preparation):
    """The old wording ('the learner's specific focus' as the recovery call)
    must not return: it sent assessment through refused packets."""
    preparation.cache.side_effect = lesson_evidence.LessonUnavailable("stale")
    context = UnifiedContext(metadata={"mastery_path_id": "path"})
    messages = []
    await preparation.pipeline.prepare_model_request(context, preparation.stream, messages)
    notice = messages[-1]["content"]
    # The old recovery sentence sent grading through refused packets.
    assert "the learner's specific focus to revalidate" not in notice
    assert "with this knowledge_point_id and the learner's specific focus" not in notice

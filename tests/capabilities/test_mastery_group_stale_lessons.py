"""A refused question group names every objective that needs a new lesson."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.learning import lesson_evidence, semantic_assessment
from deeptutor.learning.lesson_evidence import LessonUnavailable


@pytest.mark.asyncio
async def test_group_names_every_objective_whose_lesson_is_stale(monkeypatch):
    def validate(store, progress, kp_id, evidence, **kwargs):
        if kp_id != "fresh":
            raise LessonUnavailable("Prepare the lesson again.")

    monkeypatch.setattr(lesson_evidence, "validate_evidence", validate)
    request = AsyncMock()
    monkeypatch.setattr(semantic_assessment, "_request", request)
    progress = SimpleNamespace(lesson_evidence={}, book_id="p", current_stage="study")
    group = [SimpleNamespace(knowledge_point_id=k) for k in ("fresh", "old-a", "old-b")]
    with pytest.raises(LessonUnavailable) as caught:
        await semantic_assessment.bind_questions(SimpleNamespace(), progress, group)
    assert "old-a" in str(caught.value) and "old-b" in str(caught.value)
    assert "fresh" not in str(caught.value)
    with pytest.raises(LessonUnavailable, match="^Prepare the lesson again.$"):
        await semantic_assessment.bind_questions(SimpleNamespace(), progress, group[1:2])
    request.assert_not_awaited()

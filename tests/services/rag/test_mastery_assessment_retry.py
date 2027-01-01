"""Exercise PDF assessment recovery through the normal Mastery tool loop."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
from deeptutor.capabilities.mastery.tools import MasteryAssessTool
from deeptutor.core.context import UnifiedContext
from deeptutor.learning import lesson_evidence, semantic_assessment
from deeptutor.learning.service import LearningService
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from tests.agents.chat.test_agent_loop import (
    _isolated_runtime,
    _llm_chunk,
    _result,
    _run,
    _ScriptedChatClient,
)
from tests.services.rag.test_mastery_source_pages import (
    _install_preparation,
    _make_concept,
    material,
)


@pytest_asyncio.fixture
async def focused_assessment(material, monkeypatch):  # noqa: F811 - imported pytest fixture
    _make_concept(material)
    _install_preparation(material, monkeypatch)
    await lesson_evidence.prepare_lesson(
        material.store, "path", "kp", material.config, focus="Explain bilayer structure"
    )
    assert not material.store.load("path").assessment_evidence
    judge = AsyncMock(
        return_value={
            "kp": semantic_assessment.Verdict(
                result="correct", confidence=0.99, feedback="Clear explanation."
            )
        }
    )
    monkeypatch.setattr(semantic_assessment, "judge_answers", judge)
    monkeypatch.setattr(
        "deeptutor.capabilities.mastery.tools._new_service", lambda: LearningService(material.store)
    )
    monkeypatch.setattr("deeptutor.learning.storage.LearningStore", lambda: material.store)
    monkeypatch.setattr(
        "deeptutor.capabilities.mastery.tools._sync_qualitative_to_question_bank", AsyncMock()
    )
    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: material.config)
    context = UnifiedContext(
        user_message="Lipids form a bilayer.",
        session_id="session",
        metadata={"mastery_mode": True, "mastery_path_id": "path", "turn_id": "turn"},
    )
    return material, context, judge


@pytest.mark.asyncio
@pytest.mark.usefixtures("_isolated_runtime")
@pytest.mark.parametrize("repair", [True, False], ids=["objective-prepared", "unchanged-evidence"])
async def test_focus_assessment_recovers_or_stops(focused_assessment, monkeypatch, repair):
    pdf, context, judge = focused_assessment
    if repair:
        preparation = AsyncMock(wraps=lesson_evidence.prepare_lesson)
    else:
        preparation = AsyncMock(
            side_effect=lesson_evidence.LessonUnavailable("Coverage unavailable")
        )
    monkeypatch.setattr(lesson_evidence, "prepare_lesson", preparation)
    attempts = 1 if repair else 2
    rounds = [
        [
            _llm_chunk(
                tool_calls=[
                    {
                        "id": f"assess-{i}",
                        "name": "mastery_assess",
                        "arguments": json.dumps({"knowledge_point_id": "kp", "feedback": str(i)}),
                    }
                ],
                finish_reason="tool_calls",
            )
        ]
        for i in range(attempts)
    ]
    client = _ScriptedChatClient(
        [*rounds, [_llm_chunk(content="Extra round.", finish_reason="stop")]]
    )
    pipeline = MasteryLoopPipeline(language="en")
    pipeline.registry = ToolRegistry()
    pipeline.registry.register(MasteryAssessTool())
    monkeypatch.setattr(pipeline, "_compose_enabled_tools", lambda _context: ["mastery_assess"])
    monkeypatch.setattr(pipeline, "_pageindex_sdk_tool_bundles", AsyncMock(return_value=[]))
    monkeypatch.setattr(pipeline, "_build_openai_client", lambda: client)

    result = _result(await _run(pipeline, context))
    assert result.metadata["completed"] is True
    preparation.assert_awaited_once()
    assert not preparation.await_args.kwargs.get("focus")
    assert client.call_count == 2
    progress = pdf.store.load("path")
    if repair:
        assert progress.assessment_evidence["kp"]["coverage"]["scope"] == "objective"
        assert progress.qualitative_mastery["kp"] is True
        judge.assert_awaited_once()
        assert judge.await_args.args[1][0]["answer"] == context.user_message
    else:
        assert "Your answer is retained" in result.metadata["response"]
        assert not progress.qualitative_mastery and not progress.learning_evidence
        judge.assert_not_awaited()
        _, answer = pdf.store.mutate(
            "path", lambda tx: tx.pending_explanation("kp", session_id="session", turn_id="later")
        )
        assert answer == context.user_message


@pytest.mark.asyncio
async def test_repaired_packet_in_same_batch_allows_assessment(focused_assessment, monkeypatch):
    pdf, context, judge = focused_assessment
    prepare = lesson_evidence.prepare_lesson
    preparation = AsyncMock(side_effect=lesson_evidence.LessonUnavailable("Coverage unavailable"))
    monkeypatch.setattr(lesson_evidence, "prepare_lesson", preparation)
    capability = MasteryLoopCapability()

    async def assess():
        return await MasteryAssessTool().execute(
            **capability.augment_kwargs("mastery_assess", {"knowledge_point_id": "kp"}, context)
        )

    assert not (await assess()).success
    assert capability.final_text_override(context, "") is None
    assert not (await assess()).success
    await prepare(pdf.store, "path", "kp", pdf.config)
    assert capability.final_text_override(context, "") is None
    assert (await assess()).success
    assert capability.final_text_override(context, "Continue.") is None
    preparation.assert_awaited_once()
    judge.assert_awaited_once()


@pytest.mark.asyncio
async def test_parallel_assessments_reuse_repaired_verdict(focused_assessment, monkeypatch):
    pdf, context, judge = focused_assessment
    preparation = AsyncMock(wraps=lesson_evidence.prepare_lesson)
    monkeypatch.setattr(lesson_evidence, "prepare_lesson", preparation)
    capability = MasteryLoopCapability()
    tool = MasteryAssessTool()
    calls = [
        capability.augment_kwargs(
            "mastery_assess", {"knowledge_point_id": "kp", "feedback": str(i)}, context
        )
        for i in range(2)
    ]
    results = await asyncio.gather(*(tool.execute(**kwargs) for kwargs in calls))

    assert all(result.success for result in results)
    assert len(pdf.store.load("path").learning_evidence) == 1
    preparation.assert_awaited_once()
    judge.assert_awaited_once()
    assert capability.final_text_override(context, "Continue.") is None


@pytest.mark.asyncio
async def test_judge_failure_does_not_prepare_sources(focused_assessment, monkeypatch):
    pdf, context, judge = focused_assessment
    await lesson_evidence.prepare_lesson(pdf.store, "path", "kp", pdf.config)
    preparation = AsyncMock()
    monkeypatch.setattr(lesson_evidence, "prepare_lesson", preparation)
    judge.side_effect = semantic_assessment.AssessmentUnavailable("Judge unavailable")
    capability = MasteryLoopCapability()
    result = await MasteryAssessTool().execute(
        **capability.augment_kwargs("mastery_assess", {"knowledge_point_id": "kp"}, context)
    )
    assert not result.success
    assert "Judge unavailable" in result.content
    preparation.assert_not_called()
    judge.assert_awaited_once()


def test_retained_notice_exists_in_both_language_packs() -> None:
    """The retained answer needs a notice in every pack the loop can render."""
    import yaml

    root = Path(__file__).resolve().parents[3] / "deeptutor/capabilities/mastery/prompts"
    packs = {
        language: yaml.safe_load(
            (root / language / "mastery_loop.yaml").read_text(encoding="utf-8")
        )
        for language in ("en", "zh")
    }
    assert set(packs["en"]["notices"]) == set(packs["zh"]["notices"])
    for language, pack in packs.items():
        assert "assessment_coverage_gap_retained" in pack["notices"], language
    # Pinned wording: the loop renders this verbatim, so an edit here is a
    # learner-visible change and should require updating this test.
    assert "Your answer is retained" in packs["en"]["notices"]["assessment_coverage_gap_retained"]
    assert "已保留" in packs["zh"]["notices"]["assessment_coverage_gap_retained"]

"""Real visual grading/correction must not wait for publication on the API loop."""

import asyncio
import threading
from types import SimpleNamespace

import pytest

from deeptutor.learning.visual_practice import prepare_visual
from deeptutor.services.rag.visual_assets import VisualAssetStore, collect_visual_assets
from tests.capabilities.test_mastery_question_groups import leaf
from tests.capabilities.test_mastery_question_groups import service as service
from tests.services.rag.test_visual_assets import _fixture


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["grade", "correct"])
@pytest.mark.parametrize("boundary", ["assessment", "commit"])
async def test_visual_assessment_leaves_loop_responsive_during_publication(
    service, tmp_path, monkeypatch, action, boundary
):
    kb_dir, source, _image, parsed = _fixture(tmp_path)
    candidates = collect_visual_assets(parsed, source, kb_dir)
    VisualAssetStore(kb_dir).publish(candidates)
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_for_rag",
        lambda _name: SimpleNamespace(name="kb", base_dir=tmp_path),
    )
    question = leaf(expected="Learning curve")
    question.visual_context, question.accepted_answers = prepare_visual(
        {
            "sources": [{"kb_name": "kb", "asset_id": candidates[0].record["asset_id"]}],
            "reference_quote": "Learning curve",
            "key_status": "verified",
            "pixels_inspected": True,
            "answer_cues": "none",
        },
        expected_answer=question.expected_answer,
        options={},
    )
    assert question.visual_context["key_status"] == "verified"
    service.register_question("p", question)
    if action == "correct":
        service.grade_interaction("p", question_id="q1", answer="Learning curve")
        from deeptutor.learning import semantic_assessment as semantic

        async def judge(_config, items):
            assert items[0]["_visual_images"]
            return {"q1": semantic.Verdict(result="correct", confidence=1, feedback="Verified")}

        monkeypatch.setattr(semantic, "judge_answers", judge)
    loop = asyncio.get_running_loop()
    locked, release, requested = threading.Event(), threading.Event(), threading.Event()
    waiting = asyncio.Event()

    def writer():
        if boundary == "commit":
            assert requested.wait(5)
        with VisualAssetStore(kb_dir).transaction():
            locked.set()
            loop.call_soon_threadsafe(waiting.set)
            release.wait(5)

    if boundary == "commit":
        method = "grade_interaction" if action == "grade" else "repair_question"
        original = getattr(service, method)

        def commit(*args, **kwargs):
            requested.set()
            assert locked.wait(5)
            return original(*args, **kwargs)

        monkeypatch.setattr(service, method, commit)
    writing = asyncio.create_task(asyncio.to_thread(writer))
    task = None
    try:
        if boundary == "assessment":
            await asyncio.wait_for(waiting.wait(), 2)
        if action == "grade":
            task = asyncio.create_task(
                service.grade_interaction_semantic("p", question_id="q1", answer="Learning curve")
            )
        else:
            task = asyncio.create_task(
                service.repair_question_semantic(
                    "p",
                    "q1",
                    action="correct",
                    expected_answer="Learning curve",
                    reason="Verify key",
                )
            )
        started = loop.time()
        await asyncio.wait_for(waiting.wait(), 1)
        await asyncio.sleep(0.02)
        assert loop.time() - started < 1
        assert not task.done()
    finally:
        release.set()
        requested.set()
        await writing
        if task is not None:
            result = await asyncio.wait_for(task, 5)
    assert result[0].quiz_attempts[0].result == "correct"


@pytest.mark.asyncio
async def test_visual_grade_still_rejects_changed_pixels(service, tmp_path, monkeypatch):
    kb_dir, source, image, parsed = _fixture(tmp_path)
    candidate = collect_visual_assets(parsed, source, kb_dir)[0]
    store = VisualAssetStore(kb_dir)
    store.publish([candidate])
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_for_rag",
        lambda _name: SimpleNamespace(name="kb", base_dir=tmp_path),
    )
    question = leaf(expected="Learning curve")
    question.visual_context, question.accepted_answers = prepare_visual(
        {
            "sources": [{"kb_name": "kb", "asset_id": candidate.record["asset_id"]}],
            "reference_quote": "Learning curve",
            "key_status": "verified",
            "pixels_inspected": True,
        },
        expected_answer=question.expected_answer,
        options={},
    )
    service.register_question("p", question)
    store._path(candidate.record["asset_id"], "image/png").write_bytes(b"invalid pixels")
    progress, interaction, _ = await service.grade_interaction_semantic(
        "p", question_id="q1", answer="Learning curve"
    )
    assert interaction.result["result"] == "ungraded"
    assert not progress.quiz_attempts

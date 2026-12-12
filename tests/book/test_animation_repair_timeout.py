"""A local Manim deadline must not count as an outage of the model provider."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.agents.math_animator.models import GeneratedCode, VisualReviewResult
from deeptutor.agents.math_animator.pipeline import MathAnimatorPipeline
from deeptutor.book.blocks.animation import AnimationGenerator
from deeptutor.book.blocks.base import BlockContext
from deeptutor.book.compiler import systemic_failure_reason
from deeptutor.book.engine import BookEngine
from deeptutor.book.models import Block, BlockStatus, BlockType, Book, Chapter, Page, PageStatus


def _categories(page):
    engine = BookEngine.__new__(BookEngine)
    return engine.generation_summary("bk", book=Book(id="bk"), pages=[page])["failure_categories"]


@pytest.mark.asyncio
async def test_layout_repair_deadline_survives_book_round_trip(monkeypatch):
    # Run the real render/retry loop without a model, a renderer or account settings.
    pipeline = MathAnimatorPipeline.__new__(MathAnimatorPipeline)
    pipeline.manim_runtime = object()
    pipeline.workspace_output_dir = None
    pipeline.workspace_root = None
    pipeline.enable_visual_review = False
    pipeline.run_analysis = AsyncMock()
    pipeline.run_design = AsyncMock()
    pipeline.run_code_generation = AsyncMock(return_value=GeneratedCode(code="private scene"))
    calls = []

    async def repair(**kwargs):
        calls.append(kwargs["attempt"])
        if len(calls) == 1:
            return GeneratedCode(code="edited scene")
        await asyncio.Event().wait()

    pipeline.repair_agent = SimpleNamespace(repair=repair)
    monkeypatch.setattr("deeptutor.modules.catalog.require_module", lambda *_: None)
    monkeypatch.setattr("deeptutor.book.blocks.animation.require_manim_runtime", object)
    monkeypatch.setattr(
        "deeptutor.services.llm.config.get_llm_config",
        lambda: SimpleNamespace(api_key="fixture", base_url=None, api_version=None),
    )
    prefix = "deeptutor.agents.math_animator."
    monkeypatch.setattr(prefix + "pipeline.MathAnimatorPipeline", lambda **kw: pipeline)
    monkeypatch.setattr(
        prefix + "pipeline.ManimRenderService", lambda *a, **kw: SimpleNamespace(render=None)
    )
    monkeypatch.setattr(
        prefix + "pipeline.get_math_animator_params", lambda: {"repair_timeout": 0.05}
    )
    monkeypatch.setattr(
        prefix + "layout_probe.geometry_review",
        AsyncMock(
            side_effect=[
                VisualReviewResult(passed=False, summary="private label", issues=["a", "b"]),
                VisualReviewResult(passed=False, summary="other label", issues=["a"]),
            ]
        ),
    )
    block = Block(type=BlockType.ANIMATION)
    page = Page(blocks=[block], status=PageStatus.ERROR)
    ctx = BlockContext(book_id="bk", chapter=Chapter(title="Demo"), page=page, block=block)
    await AnimationGenerator().generate(ctx)
    saved = Page.model_validate_json(page.model_dump_json())
    failure = saved.blocks[0].metadata["failure"]
    assert calls == [1, 2]
    assert failure["kind"] == "animation_repair_timeout"
    assert failure["retryable"] is True
    assert failure["diagnostics"] == {
        "stage": "code_repair",
        "cause": "local_deadline",
        "attempt": 2,
        "timeout_seconds": 0.05,
        "trigger": "Layout check failed (2 issues).",
    }
    assert "private" not in saved.model_dump_json()
    assert not systemic_failure_reason(saved)
    assert _categories(saved) == {"animation_repair_timeout": 1}


@pytest.mark.parametrize(
    "suffix",
    ["", " This is the local overall repair deadline (capabilities.math_animator.repair_timeout)."],
)
def test_old_animation_deadlines_and_real_provider_errors(suffix):
    error = "animation generation failed: Code repair attempt #1 timed out after 180s." + suffix
    block = Block(
        type=BlockType.ANIMATION,
        status=BlockStatus.ERROR,
        error=error,
        metadata={"failure": {"kind": "timeout", "message": error}},
    )
    page = Page(blocks=[block], status=PageStatus.ERROR)
    assert _categories(page) == {"animation_repair_timeout": 1}
    assert not systemic_failure_reason(page)
    block.error = "animation generation failed: provider connection timed out"
    block.metadata["failure"]["message"] = block.error
    assert _categories(page) == {"provider": 1}
    assert systemic_failure_reason(page)

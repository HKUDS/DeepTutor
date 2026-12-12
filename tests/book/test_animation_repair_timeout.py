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
from deeptutor.services.llm.types import StreamOutcome


def _categories(page):
    engine = BookEngine.__new__(BookEngine)
    return engine.generation_summary("bk", book=Book(id="bk"), pages=[page])["failure_categories"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode", ["deadline", "connection", "stall", "provider_timeout"])
async def test_first_layout_trigger_survives_book_round_trip(monkeypatch, failure_mode):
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
        if failure_mode == "connection":
            raise ConnectionRefusedError("Connection refused")
        outcome = StreamOutcome(model="task-model", reasoning_chars=42)
        await kwargs["on_progress"](outcome)
        outcome.reasoning_chars += 17
        await kwargs["on_progress"](outcome)
        if failure_mode == "stall":
            raise RuntimeError("model stream stalled before returning usable code")
        if failure_mode == "provider_timeout":
            raise TimeoutError("upstream read timed out")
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
    ctx.stream = AsyncMock()
    await AnimationGenerator().generate(ctx)
    events = [call.args[1] for call in ctx.stream.book_event.await_args_list]
    saved = Page.model_validate_json(page.model_dump_json())
    failure = saved.blocks[0].metadata["failure"]
    diagnostics = failure["diagnostics"]
    assert calls == [1, 2]
    assert "private" not in str(events)
    assert "private" not in saved.model_dump_json()
    assert failure["retryable"] is True
    assert diagnostics["trigger"] == "Layout check failed (2 issues)."
    assert diagnostics["stage"] == "code_repair"
    assert diagnostics["attempt"] == 2
    assert diagnostics["timeout_seconds"] == 0.05
    assert diagnostics["failed_at"] > 0
    if failure_mode == "connection":
        assert [event["state"] for event in events] == ["generating", "finished"]
        assert "request" not in diagnostics
        assert "model" not in diagnostics
    else:
        assert [event["state"] for event in events] == ["generating", "repairing", "finished"]
        assert events[1]["reasoning_chars"] == 42
        assert events[1]["trigger"] == diagnostics["trigger"]
        assert diagnostics["failed_at"] >= diagnostics["last_activity"] > 0
        assert diagnostics["request"] == 1
        assert diagnostics["model"] == "task-model"
        assert diagnostics["reasoning_chars"] == 59
        assert diagnostics["output_chars"] == 0
    if failure_mode == "deadline":
        assert diagnostics["cause"] == "local_deadline"
        assert failure["kind"] == "animation_repair_timeout"
        assert not systemic_failure_reason(saved)
        assert _categories(saved) == {"animation_repair_timeout": 1}
    else:
        assert diagnostics["cause"] == "provider"
        assert failure["kind"] != "animation_repair_timeout"
        # A refused connection retains its existing non-systemic generator error kind.
        assert bool(systemic_failure_reason(saved)) == (failure_mode != "connection")
        assert _categories(saved) == {"provider": 1}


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


@pytest.mark.parametrize(
    "message",
    [
        "[openai] HTTP 408 [Errno 60] Connect call failed ('127.0.0.1', 12345)",
        "[Errno 61] Connect call failed",
        "Error calling LLM: stream stalled for more than 90 seconds",
        "Codex transport request failed.",
    ],
)
def test_repair_transport_errors_are_reported_as_provider_failures(message):
    block = Block(
        type=BlockType.ANIMATION,
        status=BlockStatus.ERROR,
        error=f"animation generation failed: {message}",
    )
    assert _categories(Page(blocks=[block], status=PageStatus.ERROR)) == {"provider": 1}


@pytest.mark.asyncio
async def test_progress_tracks_latest_request_without_affecting_render():
    from deeptutor.book.blocks.animation import _RepairProgress

    block = Block(type=BlockType.ANIMATION)
    stream = AsyncMock()
    progress = _RepairProgress(
        BlockContext(
            book_id="bk",
            chapter=Chapter(title="Test"),
            page=Page(blocks=[block]),
            block=block,
            stream=stream,
        )
    )
    progress.start(1, 180, "Manim exited with code 1.")
    first = StreamOutcome()
    await progress.update(first)
    first.model = "org/model"
    first.output_chars = 42
    await progress.update(first)
    assert stream.book_event.await_args.args[1]["output_chars"] == 42
    second = StreamOutcome(model="https://private.example", finish_reason="unrecognized")
    await progress.update(second)
    assert progress.snapshot() == {
        "attempt": 1,
        "timeout_seconds": 180,
        "request": 2,
        "trigger": "Manim exited with code 1.",
        "reasoning_chars": 0,
        "output_chars": 0,
    }
    stream.book_event.side_effect = RuntimeError("disconnected")
    await progress.update(None)
    assert progress.outcome is None
    assert progress.snapshot() == {}

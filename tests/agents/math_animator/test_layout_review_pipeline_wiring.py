"""The geometry advisory must follow the pre-render rounds, not be unconditional.

#2246 made the post-render geometry report record-only so it would not trigger
extra repairs after the three pre-render rounds. The wiring then made it
record-only for the whole video branch, including the case where the pre-render
probe timed out and the three rounds were still unused. These tests drive
`run_render` end to end and pin both halves of the contract.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import yaml

from deeptutor.agents.math_animator import layout_probe
from deeptutor.agents.math_animator import pipeline as pipeline_module
from deeptutor.agents.math_animator.models import (
    GeneratedCode,
    RenderResult,
    VisualReviewResult,
)
from deeptutor.agents.math_animator.pipeline import MathAnimatorPipeline
from deeptutor.agents.math_animator.request_config import MathAnimatorRequestConfig
from deeptutor.services.config import loader as loader_module
from deeptutor.services.setup.init import DEFAULT_AGENTS_SETTINGS
from deeptutor.utils.config_manager import ConfigManager


@pytest.fixture(autouse=True)
def _reset_config_manager_singleton():
    ConfigManager.reset_for_tests()
    yield
    ConfigManager.reset_for_tests()


def _seed_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings_dir = tmp_path / "data" / "user" / "settings"
    settings_dir.mkdir(parents=True, exist_ok=True)
    (settings_dir / "agents.yaml").write_text(yaml.dump(DEFAULT_AGENTS_SETTINGS), encoding="utf-8")
    monkeypatch.setattr(loader_module, "PROJECT_ROOT", tmp_path)
    ConfigManager(project_root=tmp_path)


class _Renderer:
    calls = 0

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def render(self, *, code: str, output_mode: str, quality: str) -> RenderResult:
        type(self).calls += 1
        return RenderResult(output_mode=output_mode, quality=quality)


class _RepairAgent:
    def __init__(self, delay: float = 0.0) -> None:
        self.calls = 0
        self.delay = delay

    async def repair(
        self,
        *,
        user_input: str,
        output_mode: str,
        current_code: str,
        error_message: str,
        attempt: int,
        duration_target_seconds: float | None,
    ) -> GeneratedCode:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        return GeneratedCode(code=current_code + "\n# repaired", rationale="layout")


async def _run_render(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    reviews: list[VisualReviewResult | None],
    *,
    repair_delay: float = 0.0,
    repair_timeout: float = 180.0,
):
    _seed_settings(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline_module, "ManimRenderService", _Renderer)
    monkeypatch.setattr(
        pipeline_module,
        "get_math_animator_params",
        lambda: {"repair_timeout": repair_timeout},
    )

    state = {"index": 0}

    async def _geometry_review(
        _code: str, *, runtime: object | None = None
    ) -> VisualReviewResult | None:
        index = state["index"]
        state["index"] += 1
        return reviews[min(index, len(reviews) - 1)]

    monkeypatch.setattr(layout_probe, "geometry_review", _geometry_review)
    _Renderer.calls = 0

    pipeline = MathAnimatorPipeline(
        api_key="test",
        base_url=None,
        api_version=None,
        enable_visual_review=False,
    )
    repair_agent = _RepairAgent(repair_delay)
    pipeline.repair_agent = repair_agent

    code, result = await pipeline.run_render(
        turn_id="test-layout-advisory",
        user_input="Explain a circle",
        request_config=MathAnimatorRequestConfig(output_mode="video"),
        initial_code="from manim import *",
    )
    return code, result, repair_agent


@pytest.mark.asyncio
async def test_pipeline_repairs_until_the_layout_rounds_are_exhausted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    failing = VisualReviewResult(
        passed=False, summary="text overlaps text", suggested_fix="move the label"
    )

    _, result, repair_agent = await _run_render(monkeypatch, tmp_path, [failing])

    # Three pre-render refusals consume the three rounds; the post-render
    # report is then advisory and must not add a fourth repair.
    assert repair_agent.calls == 3
    assert _Renderer.calls == 1
    assert result.retry_attempts == 3
    assert result.visual_review is not None
    assert result.visual_review.passed is False
    assert result.visual_review.summary.startswith("Layout issues remain after repair rounds:")


@pytest.mark.asyncio
async def test_pipeline_repairs_when_the_pre_render_probe_timed_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    failing = VisualReviewResult(
        passed=False, summary="text overlaps text", suggested_fix="move the label"
    )
    passing = VisualReviewResult(passed=True)

    # Pre-render probe times out (None), post-render probe fails. Three rounds
    # are still unused, so the failure is not advisory: one repair, then the
    # next probe passes and the second render is accepted.
    _, result, repair_agent = await _run_render(
        monkeypatch, tmp_path, [None, failing, passing, passing]
    )

    assert repair_agent.calls == 1
    assert _Renderer.calls == 2
    assert result.visual_review is not None
    assert result.visual_review.passed is True


@pytest.mark.asyncio
async def test_review_repair_timeout_returns_the_rendered_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    failing = VisualReviewResult(
        passed=False, summary="text overlaps text", suggested_fix="move the label"
    )

    # The pre-render probe is unavailable, the render succeeds, and the
    # post-render review fails. The repair started from that review exceeds its
    # deadline. The completed render must be returned with its warning instead
    # of re-entering the render-error handler and running the repair twice.
    _, result, repair_agent = await _run_render(
        monkeypatch,
        tmp_path,
        [None, failing],
        repair_delay=0.05,
        repair_timeout=0.01,
    )

    assert repair_agent.calls == 1
    assert _Renderer.calls == 1
    assert result.visual_review is not None
    assert result.visual_review.passed is False
    assert result.visual_review.summary == "text overlaps text"
    assert result.retry_attempts == 1

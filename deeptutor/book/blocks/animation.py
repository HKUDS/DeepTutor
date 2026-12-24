"""Animation block – Manim-rendered math animation.

Calls :class:`deeptutor.agents.math_animator.pipeline.MathAnimatorPipeline`
to generate a video clip explaining the chapter. The payload exposes the
rendered artifact URL(s) plus a short summary.

This block requires the optional ``math-animator`` extras (LaTeX, ffmpeg,
manim, …). When those packages are missing the generator raises
:class:`GenerationFailure` with a clear install hint.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any
from uuid import uuid4

from deeptutor.services.keypool import primary_api_key
from deeptutor.services.llm.types import StreamOutcome
from deeptutor.services.manim_runtime import ManimRuntimeError, require_manim_runtime

from ..models import BlockType, SourceAnchor
from ._prompts import get_book_prompt, load_book_prompts
from .base import (
    ANIMATION_REPAIR_TIMEOUT,
    BlockContext,
    BlockGenerator,
    GenerationFailure,
    generation_error_category,
)

logger = logging.getLogger(__name__)


class _RepairProgress:
    """Keep counters and the application-authored trigger, never raw repair input."""

    def __init__(self, ctx: BlockContext) -> None:
        self.ctx = ctx
        self.run_id = uuid4().hex
        self.attempt = 0
        self.limit = 0.0
        self.trigger = ""
        self.outcome: StreamOutcome | None = None
        self.last_emit = 0.0
        self.last_activity: float | None = None
        self.request = 0

    def start(self, attempt: int, limit: float, trigger: str) -> None:
        # A provider can fail before it starts streaming any response.
        self.attempt, self.limit, self.trigger = attempt, limit, trigger
        self.request = 0
        self.outcome = None
        self.last_activity = None

    def snapshot(self) -> dict[str, Any]:
        if not self.attempt:
            return {}
        data: dict[str, Any] = {
            "attempt": self.attempt,
            "timeout_seconds": self.limit,
            "trigger": self.trigger,
        }
        if self.request:
            data["request"] = self.request
        if self.last_activity is not None:
            data["last_activity"] = self.last_activity
        outcome = self.outcome
        if outcome and outcome.model:
            data.update(reasoning_chars=outcome.reasoning_chars, output_chars=outcome.output_chars)
            if (
                re.fullmatch(r"[\w./:-]{1,120}", outcome.model)
                and "://" not in outcome.model
                and not outcome.model.lower().startswith("sk-")
            ):
                data["model"] = outcome.model
            if outcome.finish_reason in {
                "length",
                "max_tokens",
                "max_output_tokens",
                "stop",
                "error",
                "content_filter",
                "end_turn",
            }:
                data["finish_reason"] = outcome.finish_reason
        return data

    async def emit(self, state: str) -> None:
        stream = getattr(self.ctx, "stream", None)
        if stream is None:
            return
        try:
            await stream.book_event(
                "animation_progress",
                {
                    "page_id": self.ctx.page.id,
                    "block_id": self.ctx.block.id,
                    "run_id": self.run_id,
                    "state": state,
                    **(self.snapshot() if state == "repairing" else {}),
                },
                stage="block",
            )
        except Exception:
            # Optional progress must not replace the generation result or its failure.
            logger.debug("Could not publish animation progress", exc_info=True)

    async def update(self, outcome: StreamOutcome | None) -> None:
        if outcome is None:
            self.attempt = 0
            self.outcome = None
            await self.emit("rendering")
            return
        new_request = outcome is not self.outcome
        if new_request:
            self.request += 1
            self.outcome = outcome
            self.last_activity = None
        first_activity = self.last_activity is None and bool(
            outcome.reasoning_chars or outcome.output_chars
        )
        if outcome.reasoning_chars or outcome.output_chars:
            self.last_activity = time.time()
        # Bound websocket traffic even on a fast token stream.
        now = time.monotonic()
        if new_request or first_activity or now - self.last_emit >= 2:
            self.last_emit = now
            await self.emit("repairing")


class AnimationGenerator(BlockGenerator):
    block_type = BlockType.ANIMATION

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        from deeptutor.modules.catalog import require_module

        require_module("renderer-manim")
        from deeptutor.agents.math_animator.retry_manager import CodeRepairTimeout

        try:
            manim_runtime = await asyncio.to_thread(require_manim_runtime)
        except ManimRuntimeError as exc:
            raise GenerationFailure(str(exc)) from exc

        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
        objectives = params.get("objectives") or ctx.chapter.learning_objectives
        focus = str(params.get("focus") or "")
        quality = str(params.get("quality") or "medium")
        style_hint = str(params.get("style_hint") or "")
        prompts = load_book_prompts("animation", ctx.language)

        history_lines: list[str] = []
        if chapter_summary:
            history_lines.append(
                get_book_prompt(prompts, "context_summary")
                .strip()
                .format(chapter_summary=chapter_summary)
            )
        if objectives:
            history_lines.append(get_book_prompt(prompts, "context_objectives").strip())
            for obj in objectives:
                history_lines.append(f"- {obj}")
        history_context = "\n".join(history_lines)

        focus_clause = (
            get_book_prompt(prompts, "focus_clause").rstrip().format(focus=focus) if focus else ""
        )
        user_input = (
            get_book_prompt(prompts, "brief")
            .strip()
            .format(chapter_title=chapter_title, focus_clause=focus_clause)
        )

        progress = _RepairProgress(ctx)
        try:
            from deeptutor.agents.math_animator.pipeline import MathAnimatorPipeline
            from deeptutor.agents.math_animator.request_config import (
                MathAnimatorRequestConfig,
            )
            from deeptutor.services.llm.config import get_llm_config

            llm_config = get_llm_config()
            request_config = MathAnimatorRequestConfig(
                output_mode="video",
                quality=quality if quality in ("low", "medium", "high") else "medium",
                style_hint=style_hint,
                enable_visual_review=params.get("enable_visual_review", False),
            )
            pipeline = MathAnimatorPipeline(
                manim_runtime=manim_runtime,
                api_key=primary_api_key(llm_config.api_key),
                base_url=llm_config.base_url,
                api_version=llm_config.api_version,
                language=ctx.language,
                enable_visual_review=request_config.enable_visual_review,
            )
            turn_id = f"book-{ctx.book_id}-{ctx.block.id}"
            await progress.emit("generating")
            result = await pipeline.run(
                turn_id=turn_id,
                user_input=user_input,
                history_context=history_context,
                request_config=request_config,
                attachments=[],
                repair_progress=progress,
            )
        except CodeRepairTimeout as exc:
            raise GenerationFailure(
                f"animation generation failed: {exc.trigger} {exc}",
                kind=ANIMATION_REPAIR_TIMEOUT,
                diagnostics={
                    **progress.snapshot(),
                    "failed_at": time.time(),
                    "stage": "code_repair",
                    "cause": "local_deadline",
                    "attempt": exc.attempt,
                    "timeout_seconds": exc.timeout_seconds,
                    "trigger": exc.trigger,
                },
            ) from exc
        except Exception as exc:
            logger.warning(f"AnimationGenerator failed: {exc}", exc_info=True)
            diagnostics = None
            if progress.attempt:
                diagnostics = {
                    **progress.snapshot(),
                    "failed_at": time.time(),
                    "stage": "code_repair",
                    "cause": generation_error_category(str(exc)),
                }
            raise GenerationFailure(
                f"animation generation failed: {exc}", diagnostics=diagnostics
            ) from exc
        finally:
            await progress.emit("finished")

        render_result = result["render_result"]
        summary_payload = result["summary"]
        analysis = result["analysis"]
        visual_review = render_result.visual_review
        artifacts = [artifact.model_dump() for artifact in render_result.artifacts]
        primary = next(
            (
                a
                for a in artifacts
                if a.get("type") == "video" or "video" in (a.get("content_type") or "")
            ),
            artifacts[0] if artifacts else None,
        )

        return (
            {
                "render_type": "video",
                "artifacts": artifacts,
                "video_url": (primary or {}).get("url", ""),
                "filename": (primary or {}).get("filename", ""),
                "summary": getattr(summary_payload, "summary_text", "") or "",
                "key_points": list(getattr(summary_payload, "key_points", []) or []),
                "description": getattr(analysis, "learning_goal", "") or "",
            },
            [],
            {
                "retry_attempts": render_result.retry_attempts,
                "quality": request_config.quality,
                "visual_review": visual_review.model_dump() if visual_review else None,
            },
        )


__all__ = ["AnimationGenerator"]

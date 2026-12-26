"""Prepare upcoming lesson evidence while the learner reads or works.

Provider independent: it runs the ordinary ``prepare_lesson`` with the turn's own
model configuration and stores the same validated packet, only earlier.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from deeptutor.learning.policy import (
    due_reviews,
    find_knowledge_point,
    is_mastered,
    next_objective,
)

logger = logging.getLogger(__name__)

MAX_PREWARM_OBJECTIVES = 2
_FAILURE_BACKOFF_SECONDS = 30 * 60
_failures: dict[tuple[str, str, str], float] = {}


def upcoming_objectives(progress: Any, limit: int = MAX_PREWARM_OBJECTIVES) -> list[str]:
    """The current objective, then the ones the policy reaches once it is passed."""
    ordered = [next_objective(progress).knowledge_point_id]
    deferred = set(progress.deferred_objectives)
    ordered += [task.knowledge_point_id for task in due_reviews(progress)]
    ordered += [
        kp.id
        for module in sorted(progress.modules, key=lambda m: m.order)
        for kp in module.knowledge_points
        if not is_mastered(progress, kp)
    ]
    unique = list(dict.fromkeys(kp for kp in ordered if kp))
    return [kp for i, kp in enumerate(unique) if i == 0 or kp not in deferred][:limit]


def active_objective(events: list[dict[str, Any]]) -> str:
    """The objective the finished turn worked on last, e.g. a review question."""
    for event in reversed(events):
        if event.get("type") != "tool_call":
            continue
        args = (event.get("metadata") or {}).get("args")
        kp_id = args.get("knowledge_point_id") if isinstance(args, dict) else None
        if isinstance(kp_id, str) and kp_id:
            return kp_id
    return ""


async def prewarm_lessons(
    store: Any, path_id: str, config: Any, *, language: str = "en", active: str = ""
) -> None:
    """Best effort: a failure leaves the normal on-demand preparation in charge."""
    from deeptutor.learning.lesson_evidence import (
        LessonUnavailable,
        cached_lesson,
        prepare_lesson,
        selected_scope,
    )

    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None or not progress.modules:
        return
    topic = await asyncio.to_thread(store.get_topic, path_id, progress=progress)
    # The learner's next message is most likely about the active objective.
    wanted = upcoming_objectives(progress)
    if active and find_knowledge_point(progress, active)[0] is not None:
        wanted = list(dict.fromkeys([active, *wanted]))
    for kp_id in wanted:
        key = (path_id, kp_id, str(config.model))
        if _failures.get(key, 0) > time.monotonic():
            continue
        try:
            if not selected_scope(topic, progress, kp_id):
                continue
            try:
                # Any current packet counts, also a focused one: never replace
                # the evidence a running lesson or open question relies on.
                if await asyncio.to_thread(cached_lesson, store, progress, kp_id, config):
                    continue
            except LessonUnavailable:
                pass  # Stale evidence; prepare_lesson re-checks access itself.
            await prepare_lesson(store, path_id, kp_id, config, language=language, background=True)
            _failures.pop(key, None)
        except Exception as exc:
            if len(_failures) >= 256:
                _failures.clear()
            _failures[key] = time.monotonic() + _FAILURE_BACKOFF_SECONDS
            logger.info("Lesson prewarm skipped for %s (%s)", kp_id, type(exc).__name__)

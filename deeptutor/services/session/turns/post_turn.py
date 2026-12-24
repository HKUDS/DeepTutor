"""Work a tutoring turn would otherwise do before its next answer.

Runs after the reply is delivered, with the turn's own model selection, so it is
the same for every provider. Failures only mean the next turn does the work itself.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Any

logger = logging.getLogger(__name__)


class PostTurnPreparation:
    if TYPE_CHECKING:
        # Provided by the sibling services TurnRuntimeManager is composed of.
        _accepting_turns: bool
        _background: set[asyncio.Task[None]]
        _condensing: dict[str, asyncio.Task[None]]
        _create_context_builder: Any

    def _start_post_turn_preparation(
        self,
        *,
        session_id: str,
        leaf_message_id: Any,
        path_id: str,
        llm_config: Any,
        language: str,
        active_objective: str = "",
    ) -> None:
        """Condense history and prepare upcoming lessons in detached tasks."""
        if not self._accepting_turns:
            return
        condense = asyncio.create_task(
            self._condense_history(session_id, leaf_message_id, llm_config, language)
        )
        self._condensing[session_id] = condense
        self._track_background(condense)
        if path_id:
            # Overlapping runs are cheap: prepare_lesson shares work in flight.
            self._track_background(
                asyncio.create_task(
                    self._prewarm_path(path_id, llm_config, language, active_objective)
                )
            )

    def _track_background(self, task: asyncio.Task[None]) -> None:
        self._background.add(task)

        def finished(done: asyncio.Task[None]) -> None:
            self._background.discard(done)
            for key in [k for k, value in self._condensing.items() if value is done]:
                del self._condensing[key]

        task.add_done_callback(finished)

    async def _condense_history(self, session_id, leaf_message_id, llm_config, language) -> None:
        from deeptutor.services.workspace.activity import workspace_writer

        try:
            # build() stores the condensed memory; the next turn finds it ready.
            await workspace_writer(self._create_context_builder(tutoring=True).build)(
                session_id=session_id,
                llm_config=llm_config,
                language=language,
                leaf_message_id=leaf_message_id,
            )
        except Exception as exc:
            logger.info("Background history condensation skipped (%s)", type(exc).__name__)

    async def _prewarm_path(self, path_id, llm_config, language, active) -> None:
        from deeptutor.learning.lesson_prewarm import prewarm_lessons
        from deeptutor.learning.storage import LearningStore
        from deeptutor.services.workspace.activity import workspace_writer

        try:
            await workspace_writer(prewarm_lessons)(
                LearningStore(), path_id, llm_config, language=language, active=active
            )
        except Exception as exc:
            logger.info("Lesson prewarm skipped (%s)", type(exc).__name__)

    async def _await_condensation(self, session_id: str) -> None:
        """Join a condensation still running for this session; never do it twice."""
        task = self._condensing.get(session_id)
        if task is not None:
            await asyncio.wait({task})

    async def _stop_background(self) -> None:
        tasks = list(self._background)
        for task in tasks:
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*tasks, return_exceptions=True)

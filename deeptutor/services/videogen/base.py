"""Base abstraction for video-generation adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.videogen.config import VideogenConfig

# Optional async progress callback invoked during long renders. Receives a short
# human-readable status line (the tool layer forwards it to the chat stream).
ProgressFn = Callable[[str], Awaitable[None]]


@asynccontextmanager
async def video_poll_budget(seconds: float, task_id: str) -> AsyncIterator[None]:
    """Bound the complete polling loop, including HTTP, progress and sleeps."""
    budget = asyncio.timeout(seconds)
    try:
        async with budget:
            yield
    except TimeoutError as exc:
        if not budget.expired():
            raise
        raise GenerationProviderError(f"Video task {task_id} timed out after {seconds}s.") from exc


class BaseVideogenAdapter(ABC):
    """Abstract text-to-video adapter."""

    @abstractmethod
    async def probe(self, prompt: str, config: VideogenConfig) -> str:
        """Check endpoint, key and model for the Settings "Test connection" button.

        Returns what the provider answered with, usually a task id. Vendors
        without a free check start a real, billed render and do not wait for it.
        """

    @abstractmethod
    async def generate(
        self,
        prompt: str,
        config: VideogenConfig,
        *,
        progress: ProgressFn | None = None,
    ) -> tuple[bytes, str]:
        """Generate one video for ``prompt``.

        Returns ``(video_bytes, content_type)`` — content type is best-effort,
        e.g. ``video/mp4``.
        """


__all__ = ["BaseVideogenAdapter", "ProgressFn", "video_poll_budget"]

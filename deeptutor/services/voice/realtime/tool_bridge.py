"""Async task runner with barge-in policy (keep vs cancel) for realtime voice."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
from typing import Any, Literal

logger = logging.getLogger(__name__)

FillerCallback = Callable[[str], Awaitable[None]]
BargeInMode = Literal["keep", "cancel"]


class RealtimeToolBridge:
    """Runs background DeepTutor tools asynchronously with selective barge-in cancellation."""

    def __init__(self, filler_delay_ms: int = 500) -> None:
        self._filler_delay_s = max(0.05, filler_delay_ms / 1000.0)
        self._active_tasks: dict[asyncio.Task[Any], BargeInMode] = {}

    @property
    def active_count(self) -> int:
        return sum(1 for task in self._active_tasks if not task.done())

    @property
    def kept_count(self) -> int:
        return sum(
            1 for task, policy in self._active_tasks.items() if not task.done() and policy == "keep"
        )

    async def run(
        self,
        tool_name: str,
        coro_factory: Callable[[], Awaitable[dict[str, Any]]],
        *,
        on_filler: FillerCallback | None = None,
        filler_text: str = "我先在后台核对一下数据，马上就好…",
        on_barge_in: BargeInMode = "cancel",
    ) -> dict[str, Any]:
        """Execute ``coro_factory`` while respecting ``on_barge_in`` policy."""
        task = asyncio.create_task(coro_factory(), name=f"realtime-tool:{tool_name}")
        self._active_tasks[task] = on_barge_in
        filler_sent = False
        try:
            while not task.done():
                timeout = None if filler_sent or on_filler is None else self._filler_delay_s
                done, _ = await asyncio.wait({task}, timeout=timeout)
                if done:
                    break
                if on_filler is not None and not filler_sent:
                    filler_sent = True
                    await on_filler(filler_text)
            return await task
        finally:
            self._active_tasks.pop(task, None)

    async def invoke_registry_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        on_filler: FillerCallback | None = None,
        on_barge_in: BargeInMode = "cancel",
    ) -> dict[str, Any]:
        """Invoke a DeepTutor runtime tool if registered, or fall back safely."""

        async def _execute() -> dict[str, Any]:
            try:
                from deeptutor.runtime.registry.tool_registry import get_tool_registry

                registry = get_tool_registry()
                tool = registry.get(tool_name)
                if tool is not None and hasattr(tool, "execute"):
                    result = await tool.execute(**arguments)
                    return {"ok": True, "tool": tool_name, "result": result}
                return {
                    "ok": False,
                    "tool": tool_name,
                    "error": f"Tool '{tool_name}' is not registered in runtime registry",
                }
            except Exception as exc:  # noqa: BLE001
                logger.debug("Tool registry execution failed for %s: %s", tool_name, exc)
                return {
                    "ok": False,
                    "tool": tool_name,
                    "error": str(exc) or exc.__class__.__name__,
                }

        return await self.run(tool_name, _execute, on_filler=on_filler, on_barge_in=on_barge_in)

    async def cancel_on_barge_in(self) -> int:
        """Cancel only tasks marked ``on_barge_in='cancel'``; keep background builds alive."""
        pending = [
            task
            for task, policy in list(self._active_tasks.items())
            if policy == "cancel" and not task.done()
        ]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for task in pending:
            self._active_tasks.pop(task, None)
        return len(pending)

    async def cancel_active(self) -> int:
        """Cancel all in-flight background tool tasks immediately (used on shutdown/reset)."""
        pending = [task for task in list(self._active_tasks) if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._active_tasks.clear()
        return len(pending)

"""Async tool bridge with cancellation support for realtime voice turns."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
from typing import Any

logger = logging.getLogger(__name__)

FillerCallback = Callable[[str], Awaitable[None]]


class RealtimeToolBridge:
    """Runs background DeepTutor tools asynchronously and cancels on barge-in."""

    def __init__(self, filler_delay_ms: int = 500) -> None:
        self._filler_delay_s = max(0.05, filler_delay_ms / 1000.0)
        self._active_tasks: set[asyncio.Task[Any]] = set()

    @property
    def active_count(self) -> int:
        return sum(1 for task in self._active_tasks if not task.done())

    async def run(
        self,
        tool_name: str,
        coro_factory: Callable[[], Awaitable[dict[str, Any]]],
        *,
        on_filler: FillerCallback | None = None,
        filler_text: str = "我先在后台核对一下数据，马上就好…",
    ) -> dict[str, Any]:
        """Execute ``coro_factory`` while emitting a filler notice if slow."""
        task = asyncio.create_task(coro_factory(), name=f"realtime-tool:{tool_name}")
        self._active_tasks.add(task)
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
            self._active_tasks.discard(task)

    async def invoke_registry_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        on_filler: FillerCallback | None = None,
    ) -> dict[str, Any]:
        """Invoke a DeepTutor runtime tool if registered, or fall back safely."""

        async def _execute() -> dict[str, Any]:
            try:
                from deeptutor.runtime.registry.tool_registry import get_tool_registry

                registry = get_tool_registry()
                tool = registry.get_tool(tool_name)
                if tool is not None and hasattr(tool, "execute"):
                    result = await tool.execute(**arguments)
                    return {"ok": True, "tool": tool_name, "result": result}
                return {
                    "ok": False,
                    "tool": tool_name,
                    "error": f"Tool '{tool_name}' is not registered in runtime registry",
                }
            except Exception as exc:
                logger.debug("Tool registry execution failed for %s: %s", tool_name, exc)
                return {
                    "ok": False,
                    "tool": tool_name,
                    "error": str(exc) or exc.__class__.__name__,
                }

        return await self.run(tool_name, _execute, on_filler=on_filler)

    async def cancel_active(self) -> int:
        """Cancel all in-flight background tool tasks immediately."""
        pending = [task for task in list(self._active_tasks) if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._active_tasks.clear()
        return len(pending)

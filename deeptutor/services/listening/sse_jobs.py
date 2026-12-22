"""Shared SSE streaming helpers and broadcast job base for listening background tasks."""

import asyncio
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
import json
from typing import Literal

from fastapi import Request
from fastapi.responses import StreamingResponse

# Prevent Next.js proxy from gzip-buffering SSE chunks until the stream closes.
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Content-Encoding": "identity",
    "X-Accel-Buffering": "no",
}


def sse_event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def sse_response(stream: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(stream, media_type="text/event-stream", headers=SSE_HEADERS)


def sse_static_response(events: Iterable[dict]) -> StreamingResponse:
    snapshot = list(events)

    async def _stream() -> AsyncIterator[str]:
        for event in snapshot:
            yield sse_event(event)

    return sse_response(_stream())


@dataclass
class BroadcastJob:
    session_id: str
    status: Literal["running", "done", "error", "cancelled"] = "running"
    error_code: str | None = None
    error_message: str | None = None
    task: asyncio.Task[None] | None = None
    subscribers: set[asyncio.Queue[dict | None]] = field(default_factory=set)

    def broadcast(self, event: dict | None) -> None:
        for queue in list(self.subscribers):
            queue.put_nowait(event)

    async def cancel(self) -> None:
        self.status = "cancelled"
        if self.task is not None and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.broadcast(None)


def subscribe_job_stream(
    job: BroadcastJob,
    request: Request,
    *,
    initial_events: Iterable[dict],
) -> StreamingResponse:
    queue: asyncio.Queue[dict | None] = asyncio.Queue()
    job.subscribers.add(queue)
    prelude = list(initial_events)

    async def _stream() -> AsyncIterator[str]:
        try:
            for event in prelude:
                yield sse_event(event)
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=1.0)
                except TimeoutError:
                    continue
                if event is None:
                    return
                yield sse_event(event)
        finally:
            job.subscribers.discard(queue)

    return sse_response(_stream())

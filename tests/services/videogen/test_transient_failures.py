"""A short provider failure must not abandon a render that is already paid for."""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from deeptutor.services.generation_http import MAX_GET_ATTEMPTS, GenerationProviderError
from deeptutor.services.videogen.adapters import get_videogen_adapter
from deeptutor.services.videogen.config import VideogenConfig

VIDEO_URL = "https://cdn.invalid/v.mp4"
SUBMITTED = {
    "async_task": {"id": "task-1"},
    "atlascloud": {"data": {"id": "task-1"}},
    "dashscope": {"output": {"task_id": "task-1"}},
    "xai": {"request_id": "task-1"},
}
FINISHED = {
    "async_task": {"status": "succeeded", "content": {"video_url": VIDEO_URL}},
    "atlascloud": {"data": {"status": "completed", "outputs": [VIDEO_URL]}},
    "dashscope": {"output": {"task_status": "SUCCEEDED", "video_url": VIDEO_URL}},
    "xai": {"status": "done", "video": {"url": VIDEO_URL}},
}
ADAPTERS = sorted(SUBMITTED)


def _provider(
    monkeypatch: pytest.MonkeyPatch, adapter: str, answer: Callable[[str, int], httpx.Response]
) -> list[str]:
    """Serve one accepted task; ``answer(kind, n)`` handles the n-th status check or download."""
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            seen.append("submit")
            return httpx.Response(200, json=SUBMITTED[adapter])
        kind = "download" if request.url.host == "cdn.invalid" else "status"
        seen.append(kind)
        return answer(kind, seen.count(kind))

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs),
    )
    return seen


def _config(adapter: str) -> VideogenConfig:
    return VideogenConfig(
        model="m", adapter=adapter, base_url="https://api.invalid/v1", poll_interval=0
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter", ADAPTERS)
async def test_render_survives_a_short_provider_failure(
    monkeypatch: pytest.MonkeyPatch, adapter: str
) -> None:
    def answer(kind: str, attempt: int) -> httpx.Response:
        if attempt == 1:
            raise httpx.ConnectError("connection reset")
        if attempt == 2:
            return httpx.Response(502, text="<html>Bad Gateway</html>")
        if kind == "status":
            return httpx.Response(200, json=FINISHED[adapter])
        return httpx.Response(200, content=b"MP4", headers={"content-type": "video/mp4"})

    seen = _provider(monkeypatch, adapter, answer)
    result = await get_videogen_adapter(adapter).generate("A wave", _config(adapter))

    assert result == (b"MP4", "video/mp4")
    assert seen == ["submit", *["status"] * 3, *["download"] * 3]


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize(("status", "checks"), [(503, MAX_GET_ATTEMPTS), (401, 1)])
async def test_lasting_and_final_failures_are_still_reported(
    monkeypatch: pytest.MonkeyPatch, adapter: str, status: int, checks: int
) -> None:
    seen = _provider(monkeypatch, adapter, lambda _kind, _n: httpx.Response(status, text="no"))

    with pytest.raises(GenerationProviderError, match=f"HTTP {status}: no"):
        await get_videogen_adapter(adapter).generate("A wave", _config(adapter))

    assert seen == ["submit", *["status"] * checks]

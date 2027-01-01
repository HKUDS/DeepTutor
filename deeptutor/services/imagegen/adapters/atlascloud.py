"""Atlas Cloud native text-to-image adapter.

Atlas Cloud serves image models through an asynchronous prediction API rather
than the OpenAI Images route:

* ``POST {base}/model/generateImage`` → ``{"data": {"id": ..., "status": ...}}``
* ``GET  {base}/model/prediction/{id}`` → ``{"data": {"status": "completed",
  "outputs": [<image url>, ...]}}``

One prediction makes one picture.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    MediaSource,
    get_with_retries,
    join_api_path,
    json_object,
)
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_RESULT_PATH = "model/prediction"
_SUCCESS_STATES = {"completed", "succeeded", "success"}
_FAILURE_STATES = {"failed", "error", "canceled", "cancelled", "timeout"}
_SIZE_PATTERN = re.compile(r"^(\d+)\s*[x*×]\s*(\d+)$", re.IGNORECASE)


class AtlasCloudImagegenAdapter(JsonImagegenAdapter):
    """Submit Atlas Cloud image predictions, poll them, and download the bytes."""

    path = "model/generateImage"
    action = "Atlas Cloud image generation"

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": config.model, "prompt": prompt}
        size = (config.size or "").strip()
        if size:
            # Atlas Cloud writes pixel sizes as ``W*H``; Settings may hold ``WxH``.
            pixels = _SIZE_PATTERN.match(size)
            payload["size"] = f"{int(pixels.group(1))}*{int(pixels.group(2))}" if pixels else size
        return payload

    @staticmethod
    def _data(body: Any, action: str) -> dict[str, Any]:
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            detail = body.get("msg") if isinstance(body, dict) else ""
            raise GenerationProviderError(
                f"Malformed Atlas Cloud response for {action}{f': {detail}' if detail else ''}."
            )
        return data

    async def collect(
        self, client: httpx.AsyncClient, config: ImagegenConfig, body: Any
    ) -> list[MediaSource]:
        task_id = self._data(body, "image submission").get("id")
        if not isinstance(task_id, str) or not task_id:
            raise GenerationProviderError("Atlas Cloud image submission returned no prediction id.")
        poll_url = join_api_path(config.base_url, f"{_RESULT_PATH}/{task_id}", submit=self.path)
        deadline = time.monotonic() + config.poll_timeout
        while True:
            resp = await get_with_retries(
                client,
                poll_url,
                "Atlas Cloud image status",
                delay=config.poll_interval,
                headers=self.headers(config),
            )
            data = self._data(json_object(resp, "Atlas Cloud image status"), "image status")
            status = str(data.get("status") or "").lower()
            if status in _SUCCESS_STATES:
                outputs = data.get("outputs")
                urls = (
                    [u for u in outputs if isinstance(u, str) and u]
                    if isinstance(outputs, list)
                    else []
                )
                if not urls:
                    raise GenerationProviderError("Atlas Cloud image prediction had no outputs.")
                return [MediaSource(url=url) for url in urls]
            if status in _FAILURE_STATES:
                raise GenerationProviderError(
                    f"Atlas Cloud image prediction {status}: "
                    f"{data.get('error') or 'no detail provided'}"
                )
            if time.monotonic() >= deadline:
                raise GenerationProviderError(
                    f"Atlas Cloud image prediction {task_id} timed out after "
                    f"{config.poll_timeout}s (last status: {status or 'unknown'})."
                )
            await asyncio.sleep(config.poll_interval)


__all__ = ["AtlasCloudImagegenAdapter"]

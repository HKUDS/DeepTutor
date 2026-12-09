"""Atlas Cloud native text-to-image adapter.

Atlas Cloud serves image models through an asynchronous prediction API rather
than the OpenAI Images route:

* ``POST {base}/model/generateImage`` → ``{"data": {"id": ..., "status": ...}}``
* ``GET  {base}/model/prediction/{id}`` → ``{"data": {"status": "completed",
  "outputs": [<image url>, ...]}}``

The adapter submits one prediction per requested image, polls each to a
terminal state and downloads the result so callers always receive raw bytes.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    build_auth_headers,
    join_api_path,
    raise_for_provider,
)
from deeptutor.services.imagegen.base import BaseImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

logger = logging.getLogger(__name__)

_SUBMIT_PATH = "model/generateImage"
_RESULT_PATH = "model/prediction"
_SUCCESS_STATES = {"completed", "succeeded", "success"}
_FAILURE_STATES = {"failed", "error", "canceled", "cancelled"}
_SIZE_PATTERN = re.compile(r"^(\d+)\s*[x*×]\s*(\d+)$", re.IGNORECASE)


class AtlasCloudImagegenAdapter(BaseImagegenAdapter):
    """Submit Atlas Cloud image predictions, poll them, and download the bytes."""

    async def generate(
        self, prompt: str, config: ImagegenConfig, *, n: int = 1
    ) -> list[tuple[bytes, str]]:
        if not config.base_url:
            raise GenerationProviderError("No endpoint URL configured for image generation.")
        headers = {
            "Content-Type": "application/json",
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }
        try:
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                # One prediction per image: the API returns a single output per call.
                results = await asyncio.gather(
                    *(self._generate_one(client, prompt, config, headers) for _ in range(max(1, n)))
                )
        except httpx.TimeoutException as exc:
            raise GenerationProviderError(
                f"Atlas Cloud image request timed out after {config.request_timeout} s. "
                "If this backend legitimately needs longer, raise the model's "
                "request timeout in Settings > Media Generation."
            ) from exc
        except httpx.HTTPError as exc:
            raise GenerationProviderError(f"Atlas Cloud image request error: {exc}") from exc
        return [image for batch in results for image in batch]

    async def _generate_one(
        self,
        client: httpx.AsyncClient,
        prompt: str,
        config: ImagegenConfig,
        headers: dict[str, str],
    ) -> list[tuple[bytes, str]]:
        submit_url = join_api_path(config.base_url, _SUBMIT_PATH)
        logger.debug("Atlas Cloud image submit url=%s model=%s", submit_url, config.model)
        resp = await client.post(
            submit_url, headers=headers, json=self._submit_payload(prompt, config)
        )
        raise_for_provider(resp, "Atlas Cloud image submission")
        task_id = self._task_id(resp)
        urls = await self._poll(client, config, headers, task_id)
        return [await self._materialize(client, url) for url in urls]

    @staticmethod
    def _submit_payload(prompt: str, config: ImagegenConfig) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": config.model, "prompt": prompt}
        size = (config.size or "").strip()
        if size:
            # Atlas Cloud writes pixel sizes as ``W*H``; Settings may hold ``WxH``.
            pixels = _SIZE_PATTERN.match(size)
            payload["size"] = f"{int(pixels.group(1))}*{int(pixels.group(2))}" if pixels else size
        return payload

    @staticmethod
    def _data(resp: httpx.Response, action: str) -> dict[str, Any]:
        body = resp.json()
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise GenerationProviderError(f"Malformed Atlas Cloud response for {action}.")
        return data

    @classmethod
    def _task_id(cls, resp: httpx.Response) -> str:
        task_id = cls._data(resp, "image submission").get("id")
        if not isinstance(task_id, str) or not task_id:
            raise GenerationProviderError("Atlas Cloud image submission returned no prediction id.")
        return task_id

    async def _poll(
        self,
        client: httpx.AsyncClient,
        config: ImagegenConfig,
        headers: dict[str, str],
        task_id: str,
    ) -> list[str]:
        poll_url = join_api_path(config.base_url, f"{_RESULT_PATH}/{task_id}")
        deadline = time.monotonic() + config.poll_timeout
        while True:
            resp = await client.get(poll_url, headers=headers)
            raise_for_provider(resp, "Atlas Cloud image status")
            data = self._data(resp, "image status")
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
                return urls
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

    @staticmethod
    async def _materialize(client: httpx.AsyncClient, url: str) -> tuple[bytes, str]:
        resp = await client.get(url)
        raise_for_provider(resp, "Atlas Cloud image download")
        if not resp.content:
            raise GenerationProviderError("Atlas Cloud image download returned empty data.")
        content_type = resp.headers.get("content-type", "").partition(";")[0].strip().lower()
        if not content_type.startswith("image/"):
            raise GenerationProviderError("Atlas Cloud image download returned non-image data.")
        return resp.content, content_type


__all__ = ["AtlasCloudImagegenAdapter"]

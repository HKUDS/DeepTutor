"""Vidu image adapter: submit a task, then read its creations."""

from __future__ import annotations

import asyncio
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
from deeptutor.services.generation_shapes import parse_shape
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_RATIOS = ("16:9", "9:16", "1:1", "3:4", "4:3", "21:9", "2:3", "3:2")


class ViduImagegenAdapter(JsonImagegenAdapter):
    path = "reference2image"

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        shape = parse_shape(config.size)
        payload = {"model": config.model, "prompt": prompt}
        if ratio := shape.nearest_ratio(_RATIOS):
            payload["aspect_ratio"] = ratio
        if tier := shape.tier_of(("1K", "2K", "4K")):
            payload["resolution"] = "1080p" if tier == "1K" else tier
        return payload

    async def collect(
        self, client: httpx.AsyncClient, config: ImagegenConfig, body: Any
    ) -> list[MediaSource]:
        task_id = body.get("task_id") if isinstance(body, dict) else None
        if not isinstance(task_id, str) or not task_id:
            raise GenerationProviderError("Vidu returned no task id.")
        url = join_api_path(config.base_url, f"tasks/{task_id}/creations", submit=self.path)
        deadline = time.monotonic() + config.poll_timeout
        while True:
            resp = await get_with_retries(
                client,
                url,
                "Vidu task status",
                delay=config.poll_interval,
                headers=self.headers(config),
            )
            task = json_object(resp, "Vidu task status")
            state = task.get("state")
            if state == "success":
                links = [item.get("url") for item in task.get("creations") or []]
                return [MediaSource(url=link) for link in links if isinstance(link, str) and link]
            if state == "failed":
                raise GenerationProviderError(
                    f"Vidu task failed: {task.get('err_code') or 'no detail provided'}"
                )
            if time.monotonic() >= deadline:
                raise GenerationProviderError(
                    f"Vidu task {task_id} timed out after {config.poll_timeout}s."
                )
            await asyncio.sleep(config.poll_interval)


__all__ = ["ViduImagegenAdapter"]

"""Atlas Cloud video-generation adapter.

Atlas Cloud uses the same submit → poll → download lifecycle as the generic
async-task adapter, with its own paths and payload shape:

* ``POST {base}/model/generateVideo`` → ``{"data": {"id": ...}}``
* ``GET  {base}/model/prediction/{id}`` → ``{"data": {"status": "completed",
  "outputs": [<video url>]}}``

Only the provider-specific shaping is overridden; polling and downloading stay
in :class:`AsyncTaskVideogenAdapter`.
"""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import GenerationProviderError, join_api_path
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter
from deeptutor.services.videogen.config import VideogenConfig


class AtlasCloudVideogenAdapter(AsyncTaskVideogenAdapter):
    """Submit an Atlas Cloud video prediction, poll it, and download the result."""

    @staticmethod
    def _submit_path() -> str:
        return "model/generateVideo"

    @staticmethod
    def _status_url(config: VideogenConfig, task_id: str) -> str:
        return join_api_path(config.base_url, f"model/prediction/{task_id}")

    @staticmethod
    def _build_submit_payload(prompt: str, config: VideogenConfig) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": config.model, "prompt": prompt}
        if config.duration:
            try:
                payload["duration"] = int(config.duration)
            except ValueError:
                payload["duration"] = config.duration
        if config.aspect_ratio:
            payload["ratio"] = config.aspect_ratio
        if config.resolution:
            payload["resolution"] = config.resolution
        return payload

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        body = resp.json()
        data = body.get("data") if isinstance(body, dict) else None
        task_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(task_id, str) or not task_id:
            raise GenerationProviderError("Atlas Cloud video submission returned no prediction id.")
        return task_id

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        body = resp.json()
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise GenerationProviderError("Atlas Cloud video status returned an invalid payload.")
        outputs = data.get("outputs")
        if outputs is not None and not isinstance(outputs, list):
            raise GenerationProviderError("Atlas Cloud video outputs must be a list.")
        url = next((u for u in outputs or [] if isinstance(u, str) and u), "")
        return str(data.get("status") or "").lower(), url, str(data.get("error") or "")


__all__ = ["AtlasCloudVideogenAdapter"]

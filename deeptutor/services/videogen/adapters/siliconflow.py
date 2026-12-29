"""SiliconFlow video adapter. Its status check is a POST with the request ID."""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    get_with_retries,
    join_api_path,
    json_object,
)
from deeptutor.services.generation_shapes import VideoLimits
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter, first_url
from deeptutor.services.videogen.config import VideogenConfig

_SUBMIT_PATH = "video/submit"


class SiliconFlowVideogenAdapter(AsyncTaskVideogenAdapter):
    label = "SiliconFlow video"
    limits = {
        "minimaxai/minimax-h3": VideoLimits(
            ("480p", "768p"), ("16:9", "1:1", "3:4", "4:3", "9:16", "21:9"), range(5, 16)
        ),
    }

    def _submit_path(self, config: VideogenConfig) -> str:
        return _SUBMIT_PATH

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        ask = cls._ask(config)
        fields = {"duration": ask.seconds, "resolution": ask.tier, "ratio": ask.ratio}
        return {
            "model": config.model,
            "prompt": prompt,
            **{name: value for name, value in fields.items() if value},
        }

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        request_id = json_object(resp, "SiliconFlow video submission").get("requestId")
        if not isinstance(request_id, str) or not request_id:
            raise GenerationProviderError("SiliconFlow video submission returned no requestId.")
        return request_id

    async def _check(
        self, client: httpx.AsyncClient, config: VideogenConfig, task_id: str
    ) -> httpx.Response:
        return await get_with_retries(
            client,
            join_api_path(config.base_url, "video/status", submit=_SUBMIT_PATH),
            "SiliconFlow video status",
            delay=config.poll_interval,
            headers=self._headers(config),
            body={"requestId": task_id},
        )

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        data = json_object(resp, "SiliconFlow video status")
        results = data.get("results")
        videos = results.get("videos") if isinstance(results, dict) else None
        return (
            str(data.get("status") or "").lower(),
            first_url(videos),
            str(data.get("reason") or ""),
        )


__all__ = ["SiliconFlowVideogenAdapter"]

"""Tencent TokenHub adapter for Hunyuan video: five seconds of 720p, any ratio."""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import GenerationProviderError, json_object
from deeptutor.services.generation_shapes import VideoLimits
from deeptutor.services.videogen.adapters.async_task import (
    AsyncTaskVideogenAdapter,
    error_text,
    first_url,
)
from deeptutor.services.videogen.config import VideogenConfig


class TencentVideogenAdapter(AsyncTaskVideogenAdapter):
    label = "Tencent video"
    limits = {
        "hy-video-v1.5": VideoLimits(("720p",), ("16:9", "9:16", "1:1", "4:3", "3:4"), (5,)),
    }

    def _submit_path(self, config: VideogenConfig) -> str:
        return "wand/hunyuan-video/generation"

    def _status_path(self, config: VideogenConfig, task_id: str) -> str:
        return f"wand/hunyuan-video/tasks/{task_id}"

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        # Length and resolution are fixed: checked, but there is no field for them.
        ask = cls._ask(config)
        payload = {"model": config.model, "prompt": prompt}
        return payload | ({"aspect_ratio": ask.ratio} if ask.ratio else {})

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        data = json_object(resp, "Tencent video submission")
        task_id = data.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise GenerationProviderError(
                f"Tencent video submission failed: {error_text(data.get('error')) or 'no task id'}"
            )
        return task_id

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        data = json_object(resp, "Tencent video status")
        return (
            str(data.get("status") or "").lower(),
            first_url(data.get("videos")),
            error_text(data.get("error")),
        )


__all__ = ["TencentVideogenAdapter"]

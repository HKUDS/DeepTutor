"""xAI Grok Imagine video-generation adapter.

xAI uses the same submit → poll → download lifecycle as the generic async-task
adapter, but with different paths and payload shapes:

* ``POST {base}/videos/generations`` → ``{"request_id": ...}``
* ``GET  {base}/videos/{request_id}`` → ``{"status": "done", "video": {"url": ...}}``

Only the provider-specific shaping is overridden; polling and downloading stay
in :class:`AsyncTaskVideogenAdapter`.
"""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import GenerationProviderError, json_object
from deeptutor.services.generation_shapes import VideoLimits
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter, error_text
from deeptutor.services.videogen.config import VideogenConfig

_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9", "5:2")
_GROK_1_5 = VideoLimits(("480p", "720p", "1080p"), _RATIOS, range(1, 16))


class XaiVideogenAdapter(AsyncTaskVideogenAdapter):
    """Submit a Grok Imagine video task, poll it, and download the result."""

    label = "xAI video"
    limits = {
        "grok-imagine-video-1.5": _GROK_1_5,
        "grok-imagine-video-1.5-lite": _GROK_1_5,
        "grok-imagine-video": VideoLimits(("480p", "720p"), _RATIOS, range(1, 16)),
    }

    def _submit_path(self, config: VideogenConfig) -> str:
        return "videos/generations"

    def _status_path(self, config: VideogenConfig, task_id: str) -> str:
        return f"videos/{task_id}"

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        ask = cls._ask(config)
        fields = {"duration": ask.seconds, "aspect_ratio": ask.ratio, "resolution": ask.tier}
        return {
            "model": config.model,
            "prompt": prompt,
            **{name: value for name, value in fields.items() if value},
        }

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        request_id = json_object(resp, "xAI video submission").get("request_id")
        if not isinstance(request_id, str) or not request_id:
            raise GenerationProviderError("xAI video submission returned no request_id.")
        return request_id

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        data = json_object(resp, "xAI video status")
        video = data.get("video")
        video = video if isinstance(video, dict) else {}
        if video.get("respect_moderation") is False:
            raise GenerationProviderError("xAI withheld the video because of its content rules.")
        url = video.get("url")
        error = error_text(data.get("error")) or str(data.get("message") or "")
        return str(data.get("status") or ""), url if isinstance(url, str) else "", error


__all__ = ["XaiVideogenAdapter"]

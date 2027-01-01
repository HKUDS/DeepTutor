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

from dataclasses import replace
from typing import Any

import httpx

from deeptutor.services.generation_http import GenerationProviderError, json_object
from deeptutor.services.generation_shapes import VideoAsk, VideoLimits, read_video_ask
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter
from deeptutor.services.videogen.config import VideogenConfig

_SEEDANCE_2 = VideoLimits(
    ratios=("16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive"),
    seconds=range(4, 16),
    auto_length=True,
)


class AtlasCloudVideogenAdapter(AsyncTaskVideogenAdapter):
    """Submit an Atlas Cloud video prediction, poll it, and download the result."""

    label = "Atlas Cloud video"
    limits = {
        "bytedance/seedance-2.0/text-to-video": _SEEDANCE_2,
        # The fast model has no native 1080p, only upscaled output.
        "bytedance/seedance-2.0-fast/text-to-video": replace(
            _SEEDANCE_2, tiers=("480p", "720p", "720p-SR", "1080p-SR", "1440p-SR")
        ),
    }

    def _submit_path(self, config: VideogenConfig) -> str:
        return "model/generateVideo"

    def _status_path(self, config: VideogenConfig, task_id: str) -> str:
        return f"model/prediction/{task_id}"

    @classmethod
    def _ask(cls, config: VideogenConfig) -> VideoAsk:
        # Resolutions such as ``1080p-SR`` name an upscaler: keep them whole.
        ask = read_video_ask(config.aspect_ratio, config.duration, "")
        ask = replace(ask, tier=config.resolution.strip())
        return cls._limits(config).check(ask, config.model)

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        ask = cls._ask(config)
        fields = {"duration": ask.seconds, "ratio": ask.ratio, "resolution": ask.tier}
        return {
            "model": config.model,
            "prompt": prompt,
            **{name: value for name, value in fields.items() if value},
        }

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        data = json_object(resp, "Atlas Cloud video submission").get("data")
        task_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(task_id, str) or not task_id:
            raise GenerationProviderError("Atlas Cloud video submission returned no prediction id.")
        return task_id

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        data = json_object(resp, "Atlas Cloud video status").get("data")
        if not isinstance(data, dict):
            raise GenerationProviderError("Atlas Cloud video status returned an invalid payload.")
        outputs = data.get("outputs")
        if outputs is not None and not isinstance(outputs, list):
            raise GenerationProviderError("Atlas Cloud video outputs must be a list.")
        url = next((u for u in outputs or [] if isinstance(u, str) and u), "")
        return str(data.get("status") or "").lower(), url, str(data.get("error") or "")


__all__ = ["AtlasCloudVideogenAdapter"]

"""Zhipu BigModel adapter for CogVideoX: exact sizes, one shared result route."""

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

_SIZES = {
    ("720p", "16:9"): "1280x720",
    ("720p", "9:16"): "720x1280",
    ("720p", "1:1"): "1024x1024",
    ("1080p", "16:9"): "1920x1080",
    ("1080p", "9:16"): "1080x1920",
    ("4k", "16:9"): "3840x2160",
}


class ZhipuVideogenAdapter(AsyncTaskVideogenAdapter):
    label = "Zhipu video"
    limits = {"cogvideox-3": VideoLimits(("720p", "1080p", "4k"), seconds=(5, 10))}

    def _submit_path(self, config: VideogenConfig) -> str:
        return "videos/generations"

    def _status_path(self, config: VideogenConfig, task_id: str) -> str:
        return f"async-result/{task_id}"

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        ask = cls._ask(config)
        payload: dict[str, Any] = {"model": config.model, "prompt": prompt}
        if ask.tier or ask.ratio:
            wanted = (ask.tier or "720p", ask.ratio or "16:9")
            if wanted not in _SIZES:
                offered = ", ".join(f"{tier} {ratio}" for tier, ratio in _SIZES)
                raise GenerationProviderError(
                    f"{config.model} does not make {' '.join(wanted)} videos. "
                    f"Choose one of: {offered}."
                )
            payload["size"] = _SIZES[wanted]
        if ask.seconds:
            payload["duration"] = ask.seconds
        return payload

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        data = json_object(resp, "Zhipu video status")
        return (
            str(data.get("task_status") or "").lower(),
            first_url(data.get("video_result")),
            error_text(data.get("error")),
        )


__all__ = ["ZhipuVideogenAdapter"]

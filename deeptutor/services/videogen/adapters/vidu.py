"""Vidu video adapter."""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import json_object
from deeptutor.services.generation_shapes import VideoLimits
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter, first_url
from deeptutor.services.videogen.config import VideogenConfig

_RATIOS = ("16:9", "9:16", "3:4", "4:3", "1:1")
_TIERS = ("540p", "720p", "1080p")


class ViduVideogenAdapter(AsyncTaskVideogenAdapter):
    label = "Vidu video"
    limits = {
        "viduq4-preview": VideoLimits((*_TIERS, "2K", "4K"), _RATIOS, range(3, 17)),
        "viduq3-pro": VideoLimits(_TIERS, _RATIOS, range(1, 17)),
        "viduq3-turbo": VideoLimits(_TIERS, _RATIOS, range(1, 17)),
        "viduq2": VideoLimits(_TIERS, _RATIOS, range(1, 11)),
        "viduq1": VideoLimits(("1080p",), _RATIOS, (5,)),
    }

    def _submit_path(self, config: VideogenConfig) -> str:
        return "text2video"

    def _status_path(self, config: VideogenConfig, task_id: str) -> str:
        return f"tasks/{task_id}/creations"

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
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        data = json_object(resp, "Vidu video status")
        return (
            str(data.get("state") or "").lower(),
            first_url(data.get("creations")),
            str(data.get("err_code") or ""),
        )


__all__ = ["ViduVideogenAdapter"]

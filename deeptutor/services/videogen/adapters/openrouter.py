"""OpenRouter video adapter. Every model has its own limits, listed by the gateway."""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import json_object
from deeptutor.services.generation_shapes import VideoLimits
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter, error_text
from deeptutor.services.videogen.config import VideogenConfig


class OpenRouterVideogenAdapter(AsyncTaskVideogenAdapter):
    label = "OpenRouter video"
    limits: dict[str, VideoLimits] = {}

    def _submit_path(self, config: VideogenConfig) -> str:
        return "videos"

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        ask = cls._ask(config)
        fields = {
            "duration": ask.seconds,
            "aspect_ratio": ask.ratio,
            # Tiers are spelled 720p, 1080p and 4K.
            "resolution": ask.tier.upper() if ask.tier.endswith("k") else ask.tier,
        }
        return {
            "model": config.model,
            "prompt": prompt,
            **{name: value for name, value in fields.items() if value},
        }

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        data = json_object(resp, "OpenRouter video status")
        links = data.get("unsigned_urls") or data.get("urls") or []
        url = next((link for link in links if isinstance(link, str) and link), "")
        return str(data.get("status") or "").lower(), url, error_text(data.get("error"))


__all__ = ["OpenRouterVideogenAdapter"]

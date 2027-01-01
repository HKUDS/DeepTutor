"""Google Gemini image adapter (Interactions API)."""

from __future__ import annotations

import re
from typing import Any

from deeptutor.services.generation_http import MediaSource
from deeptutor.services.generation_shapes import parse_shape
from deeptutor.services.generation_vendors import GEMINI_HEADERS, gemini_media, gemini_url
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_RATIOS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")
_WIDE_RATIOS = (*_RATIOS, "1:4", "4:1", "1:8", "8:1")
# Older and lite models draw one size only and take no tier.
_ONE_SIZE = re.compile(r"flash-lite-image|gemini-2\.5-")
_STANDARD_RATIOS_ONLY = re.compile(r"gemini-2\.5-|gemini-3-pro-image")
_TIERS = ("1K", "2K", "4K")


def gemini_shape(model: str, size: str) -> tuple[str, str]:
    """The aspect ratio and tier *model* takes for a configured size, empty when unset."""
    shape = parse_shape(size)
    ratios = _RATIOS if _STANDARD_RATIOS_ONLY.search(model) else _WIDE_RATIOS
    return shape.nearest_ratio(ratios), "" if _ONE_SIZE.search(model) else shape.tier_of(_TIERS)


class GeminiImagegenAdapter(JsonImagegenAdapter):
    def url(self, config: ImagegenConfig) -> str:
        return gemini_url(config.base_url, "interactions")

    def headers(self, config: ImagegenConfig) -> dict[str, str]:
        return {**GEMINI_HEADERS, **super().headers(config)}

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        model = config.model.removeprefix("models/")
        ratio, tier = gemini_shape(model, config.size)
        wanted = {"type": "image"}
        if ratio:
            wanted["aspect_ratio"] = ratio
        if tier:
            wanted["image_size"] = tier
        return {
            "model": model,
            "input": [{"type": "text", "text": prompt}],
            "response_format": wanted,
        }

    def sources(self, body: Any) -> list[MediaSource]:
        return gemini_media(body, "image")


__all__ = ["GeminiImagegenAdapter", "gemini_shape"]

"""xAI Grok Imagine adapter: a ratio and a tier instead of pixels, and no style."""

from __future__ import annotations

from typing import Any

from deeptutor.services.generation_shapes import parse_shape
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_RATIOS = (
    "1:1",
    "16:9",
    "9:16",
    "4:3",
    "3:4",
    "3:2",
    "2:3",
    "2:1",
    "1:2",
    "20:9",
    "9:20",
    "21:9",
    "5:2",
)
_QUALITIES = {"low": "low", "medium": "medium", "standard": "medium", "hd": "medium"}


class XaiImagegenAdapter(JsonImagegenAdapter):
    batch = 10

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        shape = parse_shape(config.size)
        settings = {
            "aspect_ratio": shape.nearest_ratio(_RATIOS),
            "resolution": shape.tier_of(("1k", "2k")),
            "response_format": config.response_format,
        }
        if config.model.lower().endswith("-2.0"):
            settings["quality"] = _QUALITIES.get(config.quality.lower(), "")
        return {
            "model": config.model,
            "prompt": prompt,
            "n": n,
            **{name: value for name, value in settings.items() if value},
        }


__all__ = ["XaiImagegenAdapter"]

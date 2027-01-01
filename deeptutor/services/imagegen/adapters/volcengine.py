"""Volcengine Ark adapter for Seedream.

The route is OpenAI's, the request is not: one request makes one picture, there
is no ``n``, quality or style, and each generation takes its own range of sizes.
"""

from __future__ import annotations

import re
from typing import Any

from deeptutor.services.generation_shapes import PixelLimits, parse_shape
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_VERSION = re.compile(r"seedream-(\d)-(\d)")
_MIN_AREA = 921_600
# Largest area and named tiers per generation. Others get the size as typed.
_GENERATIONS: dict[str, tuple[int, tuple[str, ...]]] = {
    "5-5": (8_294_400, ("1K", "1.5K", "2K")),
    "5-0": (4_624_220, ("1K", "1.5K", "2K")),
    "4-0": (16_777_216, ("1K", "2K", "4K")),
}
_DEFAULT_AREA = 2048 * 2048


class VolcengineImagegenAdapter(JsonImagegenAdapter):
    """POST ``{base}/images/generations`` with Seedream's own fields."""

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        payload = {"model": config.model, "prompt": prompt}
        if size := self.size(config.model, config.size):
            payload["size"] = size
        if config.response_format:
            payload["response_format"] = config.response_format
        return payload

    @staticmethod
    def size(model: str, configured: str) -> str:
        version = _VERSION.search(model.lower())
        generation = _GENERATIONS.get("-".join(version.groups())) if version else None
        shape = parse_shape(configured) if generation else None
        if not generation or not shape or not (shape.aspect or shape.tier):
            return "" if configured.lower() == "auto" else configured
        max_area, tiers = generation
        if shape.tier in tiers and not shape.aspect:
            return shape.tier
        limits = PixelLimits(min_area=_MIN_AREA, max_area=max_area, max_ratio=16)
        width, height = limits.fit(shape, _DEFAULT_AREA)
        return f"{width}x{height}"


__all__ = ["VolcengineImagegenAdapter"]

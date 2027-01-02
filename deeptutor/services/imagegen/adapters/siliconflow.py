"""SiliconFlow adapter: ``image_size``, ``batch_size`` and an ``images`` array.

Every model lists the sizes it draws best, so a requested size becomes the
closest one from that list.
"""

from __future__ import annotations

from typing import Any

from deeptutor.services.generation_http import GenerationProviderError, MediaSource
from deeptutor.services.generation_shapes import PixelLimits, parse_shape
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter, image_source
from deeptutor.services.imagegen.config import ImagegenConfig

# The first size is sent when none is configured: these models expect one.
_SIZES: dict[str, tuple[str, ...]] = {
    "qwen/qwen-image": (
        "1328x1328",
        "1664x928",
        "928x1664",
        "1472x1140",
        "1140x1472",
        "1584x1056",
        "1056x1584",
    ),
    "tongyi-mai/z-image-turbo": ("512x512", "768x1024", "1024x576", "576x1024"),
    "black-forest-labs/flux.2-pro": (
        "512x512",
        "768x1024",
        "1024x768",
        "576x1024",
        "1024x576",
    ),
    "black-forest-labs/flux.1-schnell": (
        "1024x1024",
        "512x1024",
        "768x512",
        "768x1024",
        "1024x576",
        "576x1024",
    ),
    "black-forest-labs/flux.1-dev": (
        "1024x1024",
        "960x1280",
        "768x1024",
        "720x1440",
        "720x1280",
    ),
}
_SIZES["black-forest-labs/flux.2-flex"] = _SIZES["black-forest-labs/flux.2-pro"]
_BATCHES = {"qwen/qwen-image": 4, "kwai-kolors/kolors": 4}
_WIDTH_HEIGHT_MODELS = {"black-forest-labs/flux-1.1-pro"}
_WIDTH_HEIGHT_LIMITS = PixelLimits(min_edge=256, max_edge=1440, multiple=32)
_RATIO_MODELS = {
    "black-forest-labs/flux.1-kontext-max",
    "black-forest-labs/flux.1-kontext-pro",
}
_RATIOS = ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9", "9:21")


class SiliconFlowImagegenAdapter(JsonImagegenAdapter):
    def batch_size(self, config: ImagegenConfig) -> int:
        return _BATCHES.get(config.model.lower(), 1)

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": config.model, "prompt": prompt}
        if n > 1:
            payload["batch_size"] = n
        return payload | self.size(config.model.lower(), config.size)

    @staticmethod
    def size(model: str, configured: str) -> dict[str, Any]:
        shape = parse_shape(configured)
        if model in _RATIO_MODELS:
            ratio = shape.nearest_ratio(_RATIOS)
            return {"aspect_ratio": ratio} if ratio else {}
        if model in _WIDTH_HEIGHT_MODELS:
            if not (shape.aspect or shape.tier):
                return {}
            width, height = _WIDTH_HEIGHT_LIMITS.fit(shape)
            return {"width": width, "height": height}
        if sizes := _SIZES.get(model):
            return {"image_size": shape.nearest_size(sizes) or sizes[0]}
        width, height = PixelLimits(multiple=8).fit(shape)
        return {"image_size": f"{width}x{height}"}

    def sources(self, body: Any) -> list[MediaSource]:
        items = (body.get("images") or body.get("data")) if isinstance(body, dict) else None
        if not isinstance(items, list) or not items:
            raise GenerationProviderError("SiliconFlow returned no `images`.")
        return [image_source(item) for item in items if isinstance(item, dict)]


__all__ = ["SiliconFlowImagegenAdapter"]

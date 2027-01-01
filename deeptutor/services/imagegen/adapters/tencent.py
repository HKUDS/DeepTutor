"""Tencent TokenHub adapter for Hunyuan image models."""

from __future__ import annotations

from typing import Any

from deeptutor.services.generation_http import GenerationProviderError, MediaSource
from deeptutor.services.generation_shapes import PixelLimits, parse_shape
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_LIMITS = PixelLimits(min_edge=256, max_edge=8192, multiple=16, max_area=4_194_304)


class TencentImagegenAdapter(JsonImagegenAdapter):
    path = "wand/hunyuan-image/generation"

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        width, height = _LIMITS.fit(parse_shape(config.size))
        return {
            "model": config.model,
            "task_type": "text2image",
            "messages": [{"role": "user", "content": prompt}],
            "size": f"{width}x{height}",
        }

    def sources(self, body: Any) -> list[MediaSource]:
        choices = body.get("choices") if isinstance(body, dict) else None
        found: list[MediaSource] = []
        for choice in choices or []:
            delta = choice.get("delta") or choice.get("message") or {}
            image = delta.get("image") if isinstance(delta, dict) else None
            if isinstance(image, dict) and image.get("url"):
                found.append(MediaSource.from_uri(str(image["url"])))
        if not found:
            error = body.get("error") if isinstance(body, dict) else None
            detail = error.get("message") if isinstance(error, dict) else ""
            raise GenerationProviderError(
                f"Tencent returned no image{f': {detail}' if detail else ''}."
            )
        return found


__all__ = ["TencentImagegenAdapter"]

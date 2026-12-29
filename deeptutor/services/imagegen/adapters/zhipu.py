"""Zhipu BigModel adapter for GLM-Image and CogView."""

from __future__ import annotations

from typing import Any

from deeptutor.services.generation_shapes import PixelLimits, parse_shape
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_GLM_LIMITS = PixelLimits(min_edge=1024, max_edge=2048, multiple=32, max_area=2**22)
_COGVIEW_LIMITS = PixelLimits(min_edge=512, max_edge=2048, multiple=16, max_area=2**21)


class ZhipuImagegenAdapter(JsonImagegenAdapter):
    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        payload = {"model": config.model, "prompt": prompt}
        glm = config.model.lower().startswith("glm-image")
        shape = parse_shape(config.size)
        if shape.aspect or shape.tier:
            limits, area = (_GLM_LIMITS, 1280**2) if glm else (_COGVIEW_LIMITS, 1024**2)
            width, height = limits.fit(shape, area)
            payload["size"] = f"{width}x{height}"
        quality = {"high": "hd", "hd": "hd", "standard": "standard"}.get(config.quality.lower())
        # GLM-Image has a single grade and no field worth sending for it.
        if quality and not glm:
            payload["quality"] = quality
        return payload


__all__ = ["ZhipuImagegenAdapter"]

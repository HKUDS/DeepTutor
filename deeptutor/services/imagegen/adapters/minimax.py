"""MiniMax adapter for H3 Image and the older image-01 route."""

from __future__ import annotations

from typing import Any

from deeptutor.services.generation_http import MediaSource, join_api_path
from deeptutor.services.generation_shapes import PixelLimits, parse_shape
from deeptutor.services.generation_vendors import raise_for_minimax
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_H3_LIMITS = PixelLimits(min_area=655_360, max_area=20_000_000, max_ratio=3)
_OLD_LIMITS = PixelLimits(min_edge=512, max_edge=2048, multiple=8)
_OLD_RATIOS = ("1:1", "16:9", "4:3", "3:2", "2:3", "3:4", "9:16")


def _is_old(config: ImagegenConfig) -> bool:
    return config.model.lower().startswith("image-01")


class MiniMaxImagegenAdapter(JsonImagegenAdapter):
    def batch_size(self, config: ImagegenConfig) -> int:
        return 9 if _is_old(config) else 10

    def url(self, config: ImagegenConfig) -> str:
        return join_api_path(
            config.base_url, "image_generation" if _is_old(config) else "images/generations"
        )

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": config.model, "prompt": prompt, "n": n}
        shape = parse_shape(config.size)
        if _is_old(config):
            if config.model.lower() == "image-01" and shape.width:
                width, height = _OLD_LIMITS.fit(shape)
                payload |= {"width": width, "height": height}
            elif ratio := shape.nearest_ratio(_OLD_RATIOS):
                payload["aspect_ratio"] = ratio
            if config.response_format:
                inline = config.response_format == "b64_json"
                payload["response_format"] = "base64" if inline else "url"
            return payload
        if shape.width:
            width, height = _H3_LIMITS.fit(shape)
            payload["size"] = f"{width}x{height}"
        else:
            # An exact size and a tier with a ratio exclude each other.
            if shape.tier:
                payload["area"] = shape.tier_of(("1K", "2K", "4K"))
            if shape.ratio:
                payload["aspect_ratio"] = shape.ratio
        if config.response_format:
            payload["response_format"] = config.response_format
        return payload

    def sources(self, body: Any) -> list[MediaSource]:
        raise_for_minimax(body, self.action)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            return super().sources(body)
        return [
            *(MediaSource(data=item) for item in data.get("image_base64") or []),
            *(MediaSource(url=item) for item in data.get("image_urls") or []),
        ]


__all__ = ["MiniMaxImagegenAdapter"]

"""Modelflare image adapter: one gateway, three request formats.

OpenAI's own GPT Image models keep OpenAI's fields and Google's own Gemini models
keep ``generateContent``. Everything else, including the variants of those two
that carry a suffix such as ``-mf`` or ``-ext``, takes a size tier next to an
aspect ratio on ``images/generations``.
"""

from __future__ import annotations

import re
from typing import Any

from deeptutor.services.generation_http import (
    GenerationProviderError,
    MediaSource,
    join_api_path,
)
from deeptutor.services.generation_shapes import Shape, parse_shape
from deeptutor.services.imagegen.adapters.gemini import gemini_shape
from deeptutor.services.imagegen.adapters.openai_compat import OpenAICompatImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_OPENAI_NATIVE = re.compile(r"^gpt-image-[\d.]+(?:-(?:flare|sunburst))?$")
_GEMINI_NATIVE = re.compile(r"^gemini-(?:[\w.-]+-image|nano-banana-[\d.]+)$")
# Takes exact pixels or a tier, and up to four pictures at once.
_WAN_NATIVE = re.compile(r"^wan2\.7-image(?:-pro)?$")
_RATIOS = ("1:1", "16:9", "9:16")
_NO_RATIO = {
    "grok-imagine-image",
    "grok-imagine-image-quality",
    "kling-v4-long-image",
    "seedream-5-5",
    "z-image-turbo",
}
_NO_SIZE = {"grok-imagine-2.0-ext"}
_TIERS = {"kling-v4-image": ("2K", "4K", "8K")}
_MEGAPIXELS = {
    **dict.fromkeys(("flux-2-flex", "flux-2-max", "flux-2-pro"), (1, 2, 3, 4)),
    "flux-3.1-image": (1, 2, 4, 8, 12, 16),
}


class ModelflareImagegenAdapter(OpenAICompatImagegenAdapter):
    def batch_size(self, config: ImagegenConfig) -> int:
        if _OPENAI_NATIVE.match(config.model):
            return self.batch
        return 4 if _WAN_NATIVE.match(config.model) else 1

    def url(self, config: ImagegenConfig) -> str:
        if _GEMINI_NATIVE.match(config.model):
            path = f"models/{config.model}:generateContent"
            return join_api_path(config.base_url, path, submit=self.path)
        return super().url(config)

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        if _OPENAI_NATIVE.match(config.model):
            return super().payload(prompt, config, n)
        if _GEMINI_NATIVE.match(config.model):
            return self._gemini_payload(prompt, config)
        shape = parse_shape(config.size)
        fields: dict[str, Any] = {"size": self._size(config.model, shape)}
        if _WAN_NATIVE.match(config.model):
            if shape.width:
                fields["size"] = f"{shape.width}x{shape.height}"
        elif config.model not in _NO_RATIO:
            fields["ratio"] = shape.nearest_ratio(_RATIOS)
        if self.is_gpt_image(config):
            fields["quality"] = self.gpt_quality(config)
        return {
            "model": config.model,
            "prompt": prompt,
            "n": n,
            **{name: value for name, value in fields.items() if value},
        }

    @staticmethod
    def _size(model: str, shape: Shape) -> str:
        if model in _NO_SIZE:
            return ""
        if steps := _MEGAPIXELS.get(model):
            area = shape.area(0)
            # A tier bounds the area only roughly: 1024x1024 is a 1MP picture.
            step = next((step for step in steps if area <= step * 1.1e6), steps[-1])
            return f"{step}MP" if area else ""
        return shape.tier_of(_TIERS.get(model, ("1K", "2K", "4K")))

    @staticmethod
    def _gemini_payload(prompt: str, config: ImagegenConfig) -> dict[str, Any]:
        ratio, tier = gemini_shape(config.model, config.size)
        settings: dict[str, Any] = {"responseModalities": ["TEXT", "IMAGE"]}
        image = {"aspectRatio": ratio, "imageSize": tier}
        if image := {name: value for name, value in image.items() if value}:
            settings["imageConfig"] = image
        return {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": settings,
        }

    def sources(self, body: Any) -> list[MediaSource]:
        if not isinstance(body, dict) or "candidates" not in body:
            return super().sources(body)
        found: list[MediaSource] = []
        said: list[str] = []
        for candidate in body["candidates"] or []:
            parts = (candidate.get("content") or {}).get("parts") or []
            for part in parts:
                image = part.get("inlineData") or part.get("inline_data") or {}
                if data := image.get("data"):
                    kind = image.get("mimeType") or image.get("mime_type") or "image/png"
                    found.append(MediaSource(data=data, content_type=kind))
                elif part.get("text"):
                    said.append(str(part["text"]))
            if not parts and candidate.get("finishReason"):
                said.append(str(candidate["finishReason"]))
        if not found:
            reason = " ".join(said)[:300] or "no detail provided"
            raise GenerationProviderError(f"Modelflare returned no image ({reason}).")
        return found


__all__ = ["ModelflareImagegenAdapter"]

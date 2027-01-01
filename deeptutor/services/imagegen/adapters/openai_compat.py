"""OpenAI Images API adapter, also used by Azure OpenAI and compatible gateways.

``POST {base}/images/generations`` answers with ``data[].b64_json`` or
``data[].url``. Gateways get the settings as they are configured. GPT Image
models get the values they still accept: they always answer in base64, know no
style, and grade quality as low, medium or high rather than standard or hd.
"""

from __future__ import annotations

import re
from typing import Any

from deeptutor.services.azure_openai import azure_openai_url
from deeptutor.services.generation_shapes import PixelLimits, parse_shape
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_GPT_IMAGE = re.compile(r"(?:^|/)(?:chat)?gpt-image\b", re.IGNORECASE)
# From the second generation on, any size within these limits works.
_FLEXIBLE_GPT_IMAGE = re.compile(r"(?:^|/)gpt-image-[2-9]", re.IGNORECASE)
_GPT_IMAGE_LIMITS = PixelLimits(
    min_area=655_360, max_area=8_294_400, max_edge=3840, multiple=16, max_ratio=3
)
_GPT_IMAGE_QUALITY = {"standard": "medium", "hd": "high"}


class OpenAICompatImagegenAdapter(JsonImagegenAdapter):
    """POST ``{base}/images/generations`` the way OpenAI documents it."""

    batch = 10

    def is_gpt_image(self, config: ImagegenConfig) -> bool:
        return bool(_GPT_IMAGE.search(config.model))

    @staticmethod
    def gpt_quality(config: ImagegenConfig) -> str:
        quality = config.quality.lower()
        return _GPT_IMAGE_QUALITY.get(quality, quality)

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": config.model, "prompt": prompt, "n": n}
        if self.is_gpt_image(config):
            size = config.size
            if size and size.lower() != "auto" and _FLEXIBLE_GPT_IMAGE.search(config.model):
                width, height = _GPT_IMAGE_LIMITS.fit(parse_shape(size))
                size = f"{width}x{height}"
            settings = {"size": size, "quality": self.gpt_quality(config)}
        else:
            settings = {
                "size": config.size,
                "quality": config.quality,
                "style": config.style,
                "response_format": config.response_format,
            }
        return payload | {name: value for name, value in settings.items() if value}


class AzureImagegenAdapter(OpenAICompatImagegenAdapter):
    """Azure OpenAI, where the model is the name of the user's own deployment."""

    def url(self, config: ImagegenConfig) -> str:
        return azure_openai_url(
            config.base_url, self.path, deployment=config.model, api_version=config.api_version
        )


__all__ = ["AzureImagegenAdapter", "OpenAICompatImagegenAdapter"]

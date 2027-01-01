"""OpenRouter adapter: its Images API, or a chat answer for models outside it.

Some image models are only served by one of the two, and the catalog does not
say which, so a refusal of the first request moves on to the second. A refused
request is not billed.
"""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import MediaSource, json_object, raise_for_provider
from deeptutor.services.generation_shapes import parse_shape
from deeptutor.services.imagegen.adapters.chat_completions import ChatCompletionsImagegenAdapter
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

_RATIOS = ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "4:5", "5:4", "21:9")
_TIERS = ("1K", "2K", "4K")
_QUALITIES = {"standard": "medium", "hd": "high"}


class OpenRouterImagegenAdapter(JsonImagegenAdapter):
    path = "images"

    def __init__(self) -> None:
        self._chat = ChatCompletionsImagegenAdapter()

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        shape = parse_shape(config.size)
        quality = config.quality.lower()
        settings = {
            "aspect_ratio": shape.nearest_ratio(_RATIOS),
            "resolution": shape.tier_of(_TIERS),
            "quality": _QUALITIES.get(quality, quality),
        }
        return {
            "model": config.model,
            "prompt": prompt,
            **{name: value for name, value in settings.items() if value},
        }

    async def request(
        self, client: httpx.AsyncClient, prompt: str, config: ImagegenConfig, n: int
    ) -> Any:
        resp = await client.post(
            self.url(config), headers=self.headers(config), json=self.payload(prompt, config, n)
        )
        if resp.status_code not in {400, 404}:
            raise_for_provider(resp, self.action)
            return json_object(resp, self.action)
        shape = parse_shape(config.size)
        wanted = {
            "aspect_ratio": shape.nearest_ratio(_RATIOS),
            "image_size": shape.tier_of(_TIERS),
        }
        wanted = {name: value for name, value in wanted.items() if value}
        answer = await self._chat.ask(
            client, prompt, config, {"image_config": wanted} if wanted else {}
        )
        if answer.status_code >= 300:
            raise_for_provider(resp, self.action)
        return json_object(answer, self.action)

    def sources(self, body: Any) -> list[MediaSource]:
        if isinstance(body, dict) and "choices" in body:
            return self._chat.sources(body)
        return super().sources(body)


__all__ = ["OpenRouterImagegenAdapter"]

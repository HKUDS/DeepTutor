"""Chat-completions image-generation adapter (OpenRouter-style gateways).

Some gateways generate images through the chat endpoint rather than the OpenAI
Images API: ``POST {base}/chat/completions`` with ``modalities: ["image",
"text"]`` returns the image inside the assistant message::

    {"choices": [{"message": {"images": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}
    ]}}]}

Images are usually base64 data URIs; an http URL is downloaded as a fallback.
"""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    MediaSource,
    join_api_path,
    json_object,
    raise_for_provider,
)
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig


class ChatCompletionsImagegenAdapter(JsonImagegenAdapter):
    """POST ``{base}/chat/completions`` with image modalities; collect image bytes."""

    path = "chat/completions"

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        return {"model": config.model, "messages": [{"role": "user", "content": prompt}]}

    async def ask(
        self,
        client: httpx.AsyncClient,
        prompt: str,
        config: ImagegenConfig,
        extra: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Ask for a picture, without the text half when the router has no such pair.

        A router that has no endpoint for the pair answers 404 naming the
        modalities. The last response is the one to report, so a second refusal
        reaches the caller as the error.
        """
        url = join_api_path(config.base_url, self.path)
        payload = self.payload(prompt, config, 1) | (extra or {})
        headers = self.headers(config)
        resp = await client.post(
            url, headers=headers, json={**payload, "modalities": ["image", "text"]}
        )
        if resp.status_code == 404 and "modalit" in resp.text.lower():
            resp = await client.post(
                url, headers=headers, json={**payload, "modalities": ["image"]}
            )
        return resp

    async def request(
        self, client: httpx.AsyncClient, prompt: str, config: ImagegenConfig, n: int
    ) -> Any:
        resp = await self.ask(client, prompt, config)
        raise_for_provider(resp, self.action)
        return json_object(resp, self.action)

    def sources(self, body: Any) -> list[MediaSource]:
        """Pull image URLs / data URIs out of the assistant message."""
        sources: list[str] = []
        choices = body.get("choices") if isinstance(body, dict) else None
        for choice in choices or []:
            message = (choice or {}).get("message") or {}
            for image in message.get("images") or []:
                if not isinstance(image, dict):
                    continue
                src = (image.get("image_url") or {}).get("url") or image.get("url")
                if isinstance(src, str) and src:
                    sources.append(src)
            # Fallback: some variants nest images in the content parts array.
            content = message.get("content")
            if isinstance(content, list):
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    src = (part.get("image_url") or {}).get("url") or part.get("url")
                    if isinstance(src, str) and src.startswith(("data:image", "http")):
                        sources.append(src)
        if not sources:
            raise GenerationProviderError(
                "Chat model returned no image. Check the model supports image output "
                "(its output modalities must include `image`)."
            )
        return [MediaSource.from_uri(src) for src in sources]


__all__ = ["ChatCompletionsImagegenAdapter"]

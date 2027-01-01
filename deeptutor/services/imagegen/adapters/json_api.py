"""Shared lifecycle of image adapters: send the request, collect, download.

A vendor adapter says where to post, how its request is spelled and where its
answer keeps the pictures. Splitting ``n`` pictures over several requests,
timeouts, downloads and file types are the same for everyone and live here.
"""

from __future__ import annotations

from abc import abstractmethod
import asyncio
import logging
from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    MediaSource,
    build_auth_headers,
    fetch_media,
    join_api_path,
    json_object,
    own_headers,
    provider_errors,
    raise_for_provider,
)
from deeptutor.services.imagegen.base import BaseImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

logger = logging.getLogger(__name__)

_MAX_PARALLEL_REQUESTS = 4


class JsonImagegenAdapter(BaseImagegenAdapter):
    """POST a JSON body and read the pictures out of the answer."""

    # Path below the API base, and the most pictures one request can return.
    path = "images/generations"
    batch = 1
    action = "Image generation"

    @abstractmethod
    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        """The vendor's request for ``n`` pictures, ``n`` never above the batch."""

    def batch_size(self, config: ImagegenConfig) -> int:
        return self.batch

    def url(self, config: ImagegenConfig) -> str:
        return join_api_path(config.base_url, self.path)

    def headers(self, config: ImagegenConfig) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }

    def sources(self, body: Any) -> list[MediaSource]:
        """Read the OpenAI shape: ``data[]`` with ``b64_json`` or ``url``."""
        items = body.get("data") if isinstance(body, dict) else None
        if not isinstance(items, list) or not items:
            raise GenerationProviderError("Image response had no `data` array.")
        return [image_source(item) for item in items if isinstance(item, dict)]

    async def collect(
        self, client: httpx.AsyncClient, config: ImagegenConfig, body: Any
    ) -> list[MediaSource]:
        """The finished pictures. Vendors that answer with a task wait for it here."""
        return self.sources(body)

    async def request(
        self, client: httpx.AsyncClient, prompt: str, config: ImagegenConfig, n: int
    ) -> Any:
        resp = await client.post(
            self.url(config), headers=self.headers(config), json=self.payload(prompt, config, n)
        )
        raise_for_provider(resp, self.action)
        return json_object(resp, self.action)

    async def generate(
        self, prompt: str, config: ImagegenConfig, *, n: int = 1
    ) -> list[tuple[bytes, str]]:
        if not config.base_url:
            raise GenerationProviderError("No endpoint URL configured for image generation.")
        logger.debug("%s url=%s model=%s n=%d", self.action, self.url(config), config.model, n)
        gate = asyncio.Semaphore(_MAX_PARALLEL_REQUESTS)
        auth = build_auth_headers(config.auth_style, config.api_key)

        async def one(client: httpx.AsyncClient, count: int) -> list[tuple[bytes, str]]:
            async with gate:
                body = await self.request(client, prompt, config, count)
                sources = await self.collect(client, config, body)
                return [
                    await fetch_media(
                        client,
                        source,
                        "image",
                        self.action,
                        delay=config.poll_interval,
                        headers=own_headers(source.url, config.base_url, auth),
                    )
                    for source in sources
                ]

        batch = self.batch_size(config)
        counts = [min(batch, n - done) for done in range(0, max(1, n), batch)]
        with provider_errors(self.action, config.request_timeout):
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                results = await asyncio.gather(
                    *(one(client, count) for count in counts), return_exceptions=True
                )
                failures = [result for result in results if isinstance(result, BaseException)]
                images = [
                    image for result in results if isinstance(result, list) for image in result
                ]
                if failures and not images:
                    raise failures[0]
        for failure in failures:
            # The finished pictures are paid for: hand them over all the same.
            logger.warning("%s: one of %d requests failed: %s", self.action, len(counts), failure)
        if not images:
            raise GenerationProviderError(f"{self.action} returned no images.")
        return images


def image_source(item: dict[str, Any]) -> MediaSource:
    """One entry of an OpenAI-style ``data`` array."""
    error = item.get("error")
    if isinstance(error, dict):
        raise GenerationProviderError(f"Image generation failed: {error.get('message') or error}")
    data, url = item.get("b64_json"), item.get("url")
    declared = item.get("media_type") or item.get("mime_type") or ""
    if isinstance(data, str) and data:
        return MediaSource(data=data, content_type=str(declared) or "image/png")
    if isinstance(url, str) and url:
        return MediaSource.from_uri(url)
    raise GenerationProviderError("Image item had neither `b64_json` nor `url`.")


__all__ = ["JsonImagegenAdapter", "image_source"]

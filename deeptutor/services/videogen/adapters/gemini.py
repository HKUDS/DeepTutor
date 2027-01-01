"""Google Gemini Omni video adapter (Interactions API).

The request stays open until the clip is ready and answers with the file itself,
so there is no task to follow.
"""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    build_auth_headers,
    fetch_media,
    json_object,
    own_headers,
    provider_errors,
    raise_for_provider,
)
from deeptutor.services.generation_shapes import VideoLimits, model_family, read_video_ask
from deeptutor.services.generation_vendors import GEMINI_HEADERS, gemini_media, gemini_url
from deeptutor.services.videogen.base import BaseVideogenAdapter, ProgressFn
from deeptutor.services.videogen.config import VideogenConfig

_LIMITS = {
    "gemini-omni-1.2-flash": VideoLimits(("360p", "720p", "1080p"), ("16:9", "9:16"), range(3, 16))
}


class GeminiVideogenAdapter(BaseVideogenAdapter):
    @staticmethod
    def _headers(config: VideogenConfig) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            **GEMINI_HEADERS,
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }

    @staticmethod
    def _payload(prompt: str, config: VideogenConfig) -> dict[str, Any]:
        model = config.model.removeprefix("models/")
        ask = read_video_ask(config.aspect_ratio, config.duration, config.resolution)
        ask = _LIMITS.get(model_family(model), VideoLimits()).check(ask, model)
        wanted = {
            "aspect_ratio": ask.ratio,
            "duration": f"{ask.seconds}s" if ask.seconds else "",
            "resolution": ask.tier,
        }
        return {
            "model": model,
            "input": prompt,
            "response_format": {
                "type": "video",
                **{name: value for name, value in wanted.items() if value},
            },
        }

    async def probe(self, prompt: str, config: VideogenConfig) -> str:
        """Look the model up, which is free. There is no task to submit and leave."""
        model = config.model.removeprefix("models/")
        action = "Gemini model lookup"
        with provider_errors(action, config.request_timeout):
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                resp = await client.get(
                    gemini_url(config.base_url, f"models/{model}"), headers=self._headers(config)
                )
                raise_for_provider(resp, action)
                return str(json_object(resp, action).get("name") or model)

    async def generate(
        self,
        prompt: str,
        config: VideogenConfig,
        *,
        progress: ProgressFn | None = None,
    ) -> tuple[bytes, str]:
        if not config.base_url:
            raise GenerationProviderError("No endpoint URL configured for video generation.")
        payload = self._payload(prompt, config)
        if progress is not None:
            await progress("Gemini is rendering the video…")
        action = "Gemini video generation"
        with provider_errors(action, config.poll_timeout):
            async with httpx.AsyncClient(timeout=config.poll_timeout) as client:
                resp = await client.post(
                    gemini_url(config.base_url, "interactions"),
                    headers=self._headers(config),
                    json=payload,
                )
                raise_for_provider(resp, action)
                source = gemini_media(json_object(resp, action), "video")[0]
                return await fetch_media(
                    client,
                    source,
                    "video",
                    action,
                    delay=config.poll_interval,
                    headers=own_headers(
                        source.url,
                        config.base_url,
                        build_auth_headers(config.auth_style, config.api_key),
                    ),
                )


__all__ = ["GeminiVideogenAdapter"]

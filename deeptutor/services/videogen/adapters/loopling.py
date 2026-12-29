"""loopling video adapter.

An accepted clip is made and charged even when nobody collects it. So a repeated
submission carries the key of the first, and an error about a clip says where it is.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
from typing import Any
import uuid

import httpx

from deeptutor.services.generation_http import (
    MAX_GET_ATTEMPTS,
    GenerationProviderError,
    provider_errors,
    raise_for_provider,
)
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter
from deeptutor.services.videogen.base import ProgressFn
from deeptutor.services.videogen.config import VideogenConfig

logger = logging.getLogger(__name__)

_SUBMIT_URL = "https://loopling.ai/v1/video/generations"
_USAGE_PAGE = "https://loopling.ai/developers/usage"
# Raised before the request leaves, so no clip can have been started.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError)


class LooplingVideogenAdapter(AsyncTaskVideogenAdapter):
    label = "loopling video"

    def _submit_path(self, config: VideogenConfig) -> str:
        return "video/generations"

    def _submit_url(self, config: VideogenConfig) -> str:
        url = super()._submit_url(config)
        if url != _SUBMIT_URL:
            raise GenerationProviderError(
                'A loopling key is sent to https://loopling.ai/v1 only. Leave "Provider URL" empty.'
            )
        return url

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        ask = cls._ask(config)
        fields = {"aspect_ratio": ask.ratio, "resolution": ask.tier}
        return {
            "model": config.model,
            "prompt": prompt,
            # Not every model has a default length. All of them make five seconds.
            "duration": ask.seconds or 5,
            # Names the app and nothing about its user.
            "metadata": {"client": "DeepTutor"},
            **{name: value for name, value in fields.items() if value},
        }

    async def submit_task(self, prompt: str, config: VideogenConfig) -> str:
        """Submit one clip, asking again under the same key while the answer is unclear."""
        url, payload = self._submit_url(config), self._payload(prompt, config)
        headers = {**self._submit_headers(config), "Idempotency-Key": uuid.uuid4().hex}
        action = f"{self.label} task submission"
        unclear = ""
        with provider_errors(action, config.request_timeout):
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                for attempt in range(MAX_GET_ATTEMPTS):
                    if attempt:
                        logger.warning("%s unclear (%s); asking again", action, unclear)
                        await asyncio.sleep(config.poll_interval)
                    try:
                        resp = await client.post(url, headers=headers, json=payload)
                    except httpx.RequestError as exc:
                        if not unclear and isinstance(exc, _NOT_SENT):
                            raise
                        # The error's text can quote the headers, the key among them.
                        unclear = type(exc).__name__
                        continue
                    if resp.is_success:
                        # A proxy's own page can come with a 200. It names no task.
                        with suppress(GenerationProviderError):
                            return self._extract_task_id(resp)
                    if not unclear and _is_refusal(resp):
                        raise_for_provider(resp, action)
                    unclear = f"HTTP {resp.status_code}"
        raise GenerationProviderError(
            f"loopling did not confirm the video ({unclear}). It may still be made and charged. "
            f"Ask the user to look at {_USAGE_PAGE} before generating it again."
        )

    async def _collect(
        self, config: VideogenConfig, task_id: str, progress: ProgressFn | None
    ) -> tuple[bytes, str]:
        try:
            return await super()._collect(config, task_id, progress)
        except GenerationProviderError as exc:
            note = "If the clip is made, it is charged."
            if isinstance(exc.__cause__, TimeoutError):  # The wait ended, the clip did not.
                note = (
                    "The clip goes on and may still be charged. To wait longer, raise "
                    '"Video wait (seconds)" in Settings > Model configuration.'
                )
            raise GenerationProviderError(
                f"{str(exc).rstrip('.')}. {note} Ask the user to look at "
                f"{_USAGE_PAGE}?request={task_id} before generating it again."
            ) from exc


def _is_refusal(resp: httpx.Response) -> bool:
    """Whether loopling itself said no. A gateway's page, a 409 or a 500 leave it open."""
    try:
        return resp.status_code not in (409, 500) and bool(resp.json()["error"]["type"])
    except (KeyError, TypeError, ValueError):
        return False


__all__ = ["LooplingVideogenAdapter"]

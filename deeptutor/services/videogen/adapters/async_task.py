"""Async task-based video-generation adapter.

Text-to-video providers don't share a synchronous standard. The common shape —
used by Volcengine Ark (Seedance) and most others — is a task lifecycle::

    POST {base}/contents/generations/tasks        -> {"id": ...}
    GET  {base}/contents/generations/tasks/{id}   -> {"status": ..., "content": {"video_url": ...}}

This adapter submits the task, polls until it reaches a terminal state, then
downloads the resulting video to bytes. Vendors differ in their paths, request
fields and replies: a subclass overrides those hooks and nothing else, so the
polling, the time limits and the download stay the same for all of them.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
import logging
import time
from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    MediaSource,
    build_auth_headers,
    fetch_media,
    get_with_retries,
    join_api_path,
    json_object,
    own_headers,
    provider_errors,
    raise_for_provider,
)
from deeptutor.services.generation_shapes import (
    VideoAsk,
    VideoLimits,
    model_family,
    read_video_ask,
)
from deeptutor.services.videogen.base import BaseVideogenAdapter, ProgressFn, video_poll_budget
from deeptutor.services.videogen.config import VideogenConfig

logger = logging.getLogger(__name__)

_SUBMIT_PATH = "contents/generations/tasks"
_SUCCESS_STATES = {"succeeded", "succeed", "success", "completed", "done"}
_FAILURE_STATES = {"failed", "fail", "error", "cancelled", "canceled", "expired", "timeout"}

_SEEDANCE_RATIOS = ("16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive")


def _seedance(longest: int, *tiers: str) -> VideoLimits:
    return VideoLimits(
        tiers=tiers, ratios=_SEEDANCE_RATIOS, seconds=range(4, longest + 1), auto_length=True
    )


class AsyncTaskVideogenAdapter(BaseVideogenAdapter):
    """Submit a generation task, poll to completion, download the video bytes."""

    # How messages name the service, and what each model accepts.
    label = "Video"
    limits: dict[str, VideoLimits] = {
        "doubao-seedance-2-6-flash": _seedance(30, "480p", "720p", "1080p"),
        "doubao-seedance-2-6": _seedance(30, "720p", "1080p", "4k"),
        "doubao-seedance-2-5": _seedance(30, "480p", "720p", "1080p", "4k"),
        "doubao-seedance-2-5-flash": _seedance(30, "480p", "720p"),
        "doubao-seedance-2-0": _seedance(15, "480p", "720p", "1080p", "4k"),
        "doubao-seedance-2-0-fast": _seedance(15, "480p", "720p"),
        "doubao-seedance-2-0-mini": _seedance(15, "480p", "720p"),
    }
    failure_states = _FAILURE_STATES

    async def probe(self, prompt: str, config: VideogenConfig) -> str:
        """Submit the shortest video the model makes. It is rendered and billed."""
        lengths = self._limits(config).seconds
        if lengths and not config.duration:
            config = replace(config, duration=str(lengths[0]))
        return await self.submit_task(prompt, config)

    async def submit_task(self, prompt: str, config: VideogenConfig) -> str:
        """Submit a generation task and return its provider task id."""
        if not config.base_url:
            raise GenerationProviderError("No endpoint URL configured for video generation.")
        url, payload = self._submit_url(config), self._payload(prompt, config)
        action = f"{self.label} task submission"
        logger.debug("%s url=%s model=%s", action, url, config.model)
        with provider_errors(action, config.request_timeout):
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                resp = await client.post(url, headers=self._submit_headers(config), json=payload)
                raise_for_provider(resp, action)
                return self._extract_task_id(resp)

    async def generate(
        self,
        prompt: str,
        config: VideogenConfig,
        *,
        progress: ProgressFn | None = None,
    ) -> tuple[bytes, str]:
        task_id = await self.submit_task(prompt, config)
        await self._notify(progress, f"Submitted {self._noun()} task; rendering… (id={task_id})")
        return await self._collect(config, task_id, progress)

    async def _collect(
        self, config: VideogenConfig, task_id: str, progress: ProgressFn | None
    ) -> tuple[bytes, str]:
        """Wait for an accepted task and fetch its video."""
        with provider_errors(f"{self.label} generation", config.request_timeout):
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                result = await self._poll(client, config, task_id, progress)
                await self._notify(progress, "Downloading rendered video…")
                return await self._download(client, config, result)

    async def _poll(
        self,
        client: httpx.AsyncClient,
        config: VideogenConfig,
        task_id: str,
        progress: ProgressFn | None,
    ) -> str:
        """Wait for the task, within its budget, and return where its video is."""
        async with video_poll_budget(config.poll_timeout, task_id):
            return await self._poll_until_complete(client, config, task_id, progress)

    async def _poll_until_complete(
        self,
        client: httpx.AsyncClient,
        config: VideogenConfig,
        task_id: str,
        progress: ProgressFn | None,
    ) -> str:
        deadline = time.monotonic() + config.poll_timeout
        polls = 0
        while True:
            resp = await self._check(client, config, task_id)
            status, result, error = self._extract_status(resp)
            if status in _SUCCESS_STATES:
                if not result:
                    raise GenerationProviderError(
                        f"{self.label} task {task_id} finished without a video"
                        f"{f': {error}' if error else '.'}"
                    )
                return result
            if status in self.failure_states:
                raise GenerationProviderError(
                    f"{self.label} task {task_id} {status}: {error or 'no detail provided'}"
                )
            if time.monotonic() >= deadline:
                raise GenerationProviderError(
                    f"{self.label} task {task_id} timed out after {config.poll_timeout}s "
                    f"(last status: {status or 'unknown'})."
                )
            polls += 1
            if progress and polls % 3 == 0:
                await self._notify(progress, f"Still rendering video… (status: {status or '…'})")
            await asyncio.sleep(config.poll_interval)

    # --- provider-specific shaping -------------------------------------------

    def _submit_path(self, config: VideogenConfig) -> str:
        """Path below the API base that work is submitted to."""
        return _SUBMIT_PATH

    def _status_path(self, config: VideogenConfig, task_id: str) -> str:
        """Path below the API base that reports on a submitted task."""
        return f"{self._submit_path(config)}/{task_id}"

    def _submit_url(self, config: VideogenConfig) -> str:
        return join_api_path(config.base_url, self._submit_path(config))

    def _headers(self, config: VideogenConfig) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }

    def _submit_headers(self, config: VideogenConfig) -> dict[str, str]:
        return self._headers(config)

    @classmethod
    def _ask(cls, config: VideogenConfig) -> VideoAsk:
        """The shape, length and resolution to send, checked for this model."""
        ask = read_video_ask(config.aspect_ratio, config.duration, config.resolution)
        return cls._limits(config).check(ask, config.model)

    @classmethod
    def _limits(cls, config: VideogenConfig) -> VideoLimits:
        return cls.limits.get(model_family(config.model), VideoLimits())

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        """Build the submit body (Volcengine Seedance convention)."""
        ask = cls._ask(config)
        fields = {"ratio": ask.ratio, "resolution": ask.tier, "duration": ask.seconds}
        return {
            "model": config.model,
            "content": [{"type": "text", "text": prompt}],
            **{name: value for name, value in fields.items() if value},
        }

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        data = json_object(resp, "Video task submission")
        nested = data.get("data")
        for container in (data, nested if isinstance(nested, dict) else {}):
            for key in ("id", "task_id"):
                value = container.get(key)
                if isinstance(value, str) and value:
                    return value
        raise GenerationProviderError("Video task submission returned no task id.")

    async def _check(
        self, client: httpx.AsyncClient, config: VideogenConfig, task_id: str
    ) -> httpx.Response:
        """Ask how the task is doing."""
        url = join_api_path(
            config.base_url,
            self._status_path(config, task_id),
            submit=self._submit_path(config),
        )
        return await get_with_retries(
            client,
            url,
            f"{self.label} task status",
            delay=config.poll_interval,
            headers=self._headers(config),
        )

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        """Return ``(status, video_url, error_message)`` from a status payload."""
        data = json_object(resp, "Video task status")
        status = str(data.get("status") or data.get("state") or "").lower()
        video_url = ""
        for container in (data.get("content"), data.get("data"), data):
            if isinstance(container, dict):
                video_url = str(container.get("video_url") or container.get("url") or "")
                if video_url:
                    break
        return status, video_url, error_text(data.get("error"))

    async def _download(
        self, client: httpx.AsyncClient, config: VideogenConfig, result: str
    ) -> tuple[bytes, str]:
        """Fetch what :meth:`_extract_status` named as the finished video."""
        source = MediaSource.from_uri(result)
        auth = build_auth_headers(config.auth_style, config.api_key)
        return await fetch_media(
            client,
            source,
            "video",
            self.label,
            delay=config.poll_interval,
            headers=own_headers(source.url, config.base_url, auth),
        )

    def _noun(self) -> str:
        return "video" if self.label == "Video" else self.label

    @staticmethod
    async def _notify(progress: ProgressFn | None, message: str) -> None:
        if progress is not None:
            await progress(message)


def error_text(error: Any) -> str:
    """The readable part of a vendor's ``error`` field, whatever its shape."""
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or "")
    return str(error or "")


def first_url(items: Any) -> str:
    """The first ``url`` in a list of results."""
    for item in items if isinstance(items, list) else []:
        url = item.get("url") if isinstance(item, dict) else None
        if isinstance(url, str) and url:
            return url
    return ""


__all__ = ["AsyncTaskVideogenAdapter", "error_text", "first_url"]

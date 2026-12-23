"""loopling video-generation adapter.

Same submit → poll → download lifecycle as the generic async-task adapter:

* ``POST {base}/video/generations`` → ``{"id": ..., "status": "queued"}``
* ``GET  {base}/video/generations/{id}`` → ``{"status": "succeeded",
  "deadline_at": ..., "video": {"url": <signed link>}}``

An accepted clip is finished and charged even when nobody collects it, so:

* one ``Idempotency-Key`` covers a submission and its repeats: after an unclear
  answer the same request returns the first clip instead of starting another;
* polling lasts until ``deadline_at``, the latest moment the clip can end;
* an error after acceptance says where the clip can still be opened.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import time
from typing import Any
import uuid

import httpx

from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter
from deeptutor.services.videogen.base import ProgressFn
from deeptutor.services.videogen.config import VideogenConfig

logger = logging.getLogger(__name__)

_BASE_URL = "https://loopling.ai/v1"
_CONSOLE_URL = "https://loopling.ai/developers/usage"
_ATTEMPTS = 5
_DEADLINE_GRACE = 60


class LooplingVideogenAdapter(AsyncTaskVideogenAdapter):
    """Submit a loopling clip once, follow it to its deadline, and download it."""

    async def submit_task(self, prompt: str, config: VideogenConfig) -> str:
        if config.base_url.strip().rstrip("/") != _BASE_URL:
            raise GenerationProviderError(
                f"Set the loopling base URL to {_BASE_URL}; the API key is sent nowhere else."
            )
        headers = {**self._headers(config), "Idempotency-Key": uuid.uuid4().hex}
        payload = self._build_submit_payload(prompt, config)
        unclear = ""
        async with httpx.AsyncClient(timeout=config.request_timeout) as client:
            for attempt in range(_ATTEMPTS):
                if attempt:
                    logger.warning("loopling submission unclear (%s); repeating it", unclear)
                    await asyncio.sleep(config.poll_interval)
                try:
                    resp = await client.post(
                        f"{_BASE_URL}/video/generations", headers=headers, json=payload
                    )
                except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                    if not unclear:  # nothing has been sent yet
                        raise GenerationProviderError(f"Could not reach loopling: {exc}") from exc
                    continue
                except httpx.TransportError as exc:
                    unclear = str(exc) or type(exc).__name__
                    continue
                body = _json(resp)
                task_id = body.get("id")
                if resp.is_success and isinstance(task_id, str) and task_id:
                    return task_id
                refusal = _error_message(body)
                if refusal and resp.status_code not in (409, 500) and not unclear:
                    raise GenerationProviderError(
                        f"loopling refused the video (HTTP {resp.status_code}): {refusal}"
                    )
                unclear = refusal or f"HTTP {resp.status_code}"
        raise GenerationProviderError(
            f"loopling did not confirm the video ({unclear}). It may still be made and charged: "
            f"check {_CONSOLE_URL} before generating it again."
        )

    async def generate(
        self,
        prompt: str,
        config: VideogenConfig,
        *,
        progress: ProgressFn | None = None,
    ) -> tuple[bytes, str]:
        task_id = await self.submit_task(prompt, config)
        await self._notify(progress, f"Submitted video task; rendering… (id={task_id})")
        async with httpx.AsyncClient(timeout=config.request_timeout) as client:
            video_url = await self._poll(client, config, self._headers(config), task_id, progress)
            await self._notify(progress, "Downloading rendered video…")
            problem = ""
            for attempt in range(_ATTEMPTS):
                if attempt:
                    await asyncio.sleep(config.poll_interval)
                try:
                    # A signed storage link: the API key does not belong in this request.
                    resp = await client.get(video_url, follow_redirects=True)
                except httpx.TransportError as exc:
                    problem = str(exc) or type(exc).__name__
                    continue
                if resp.is_success and resp.content:
                    content_type = resp.headers.get("content-type") or ""
                    return resp.content, (
                        content_type if content_type.startswith("video/") else "video/mp4"
                    )
                problem = "empty file" if resp.is_success else f"HTTP {resp.status_code}"
        raise GenerationProviderError(
            f"The finished video could not be downloaded ({problem}). {_kept(task_id)}"
        )

    async def _poll(
        self,
        client: httpx.AsyncClient,
        config: VideogenConfig,
        headers: dict[str, str],
        task_id: str,
        progress: ProgressFn | None,
    ) -> str:
        give_up_at = time.time() + config.poll_timeout
        status = "queued"
        polls = 0
        while time.time() < give_up_at:
            try:
                resp = await client.get(f"{_BASE_URL}/video/generations/{task_id}", headers=headers)
                body = _json(resp)
            except httpx.TransportError as exc:
                logger.warning("loopling status check failed (%s); trying again", exc)
            else:
                error = _error_message(body)
                if resp.is_success and body.get("status"):
                    status = str(body["status"])
                    if status == "succeeded":
                        video = body.get("video")
                        url = video.get("url") if isinstance(video, dict) else None
                        if isinstance(url, str) and url:
                            return url
                        raise GenerationProviderError(f"loopling sent no link. {_kept(task_id)}")
                    if status in ("failed", "cancelled", "canceled"):
                        raise GenerationProviderError(
                            f"Video task {task_id} {status}: {error or 'no detail provided'}"
                        )
                    give_up_at = max(give_up_at, _deadline(body))
                elif error and resp.status_code < 500 and resp.status_code != 429:
                    raise GenerationProviderError(
                        f"loopling refused the status check: {error} {_kept(task_id)}"
                    )
                else:
                    logger.warning("loopling status check: HTTP %s", resp.status_code)
            polls += 1
            if polls % 3 == 0:
                await self._notify(progress, f"Still rendering video… (status: {status})")
            await asyncio.sleep(config.poll_interval)
        raise GenerationProviderError(f"Video task {task_id} has not ended. {_kept(task_id)}")

    @staticmethod
    def _build_submit_payload(prompt: str, config: VideogenConfig) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": config.model,
            "prompt": prompt,
            # Tells loopling which app a request comes from; nothing about the user.
            "metadata": {"client": "DeepTutor"},
        }
        if config.duration:
            try:
                payload["duration"] = int(config.duration)
            except ValueError:
                payload["duration"] = config.duration
        if config.aspect_ratio:
            payload["aspect_ratio"] = config.aspect_ratio
        if config.resolution:
            payload["resolution"] = config.resolution
        return payload


def _json(resp: httpx.Response) -> dict[str, Any]:
    """The answer as an object; ``{}`` for anything the API did not write itself."""
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _error_message(body: dict[str, Any]) -> str:
    error = body.get("error")
    message = error.get("message") if isinstance(error, dict) else None
    return message.strip()[:400] if isinstance(message, str) else ""


def _deadline(body: dict[str, Any]) -> float:
    try:
        return datetime.fromisoformat(body["deadline_at"]).timestamp() + _DEADLINE_GRACE
    except (KeyError, TypeError, ValueError):
        return 0.0


def _kept(task_id: str) -> str:
    return (
        f"Do not generate it again, that is a second charge: loopling keeps the clip at "
        f"{_CONSOLE_URL}?request={task_id}"
    )


__all__ = ["LooplingVideogenAdapter"]

"""Yir video-generation adapter.

Yir uses the same submit → poll → download lifecycle as the generic async-task
adapter, with its own paths and payload shape:

* ``POST {base}/videos/generations`` (with an ``Idempotency-Key`` header)
  → ``{"id": ..., "status": "queued"}``
* ``GET  {base}/jobs/{id}`` → ``{"status": "succeeded",
  "result": {"files": [{"url": <short-lived HTTPS URL>}]}}``

Only the provider-specific shaping is overridden; polling and downloading stay
in :class:`AsyncTaskVideogenAdapter`.
"""

from __future__ import annotations

import dataclasses
from typing import Any
import uuid

import httpx

from deeptutor.__version__ import __version__
from deeptutor.services.generation_http import GenerationProviderError, join_api_path
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter
from deeptutor.services.videogen.config import VideogenConfig


class YirVideogenAdapter(AsyncTaskVideogenAdapter):
    """Submit a Yir video job, poll it, and download the result."""

    async def submit_task(self, prompt: str, config: VideogenConfig) -> str:
        # Yir requires an Idempotency-Key on every submission; one key per job.
        headers = {**(config.extra_headers or {}), "Idempotency-Key": uuid.uuid4().hex}
        return await super().submit_task(prompt, dataclasses.replace(config, extra_headers=headers))

    @staticmethod
    def _headers(config: VideogenConfig) -> dict[str, str]:
        # Lets Yir tell which integration a request comes from; no user data.
        return {
            "User-Agent": f"DeepTutor/{__version__}",
            **AsyncTaskVideogenAdapter._headers(config),
        }

    @staticmethod
    def _submit_path() -> str:
        return "videos/generations"

    @staticmethod
    def _download_media_type(resp: httpx.Response) -> str:
        # Yir serves complete files with an explicit media type. A redirect or
        # an error page from a signed URL must not be saved as a rendered video.
        if resp.status_code != 200:
            raise GenerationProviderError(f"Yir video download returned HTTP {resp.status_code}.")
        media_type = resp.headers.get("content-type", "").partition(";")[0].strip().lower()
        prefix = resp.content[:512].removeprefix(b"\xef\xbb\xbf").lstrip()
        if not media_type.startswith("video/") or media_type == "video/" or prefix.startswith(b"<"):
            raise GenerationProviderError("Yir video download returned non-video data.")
        return media_type

    @staticmethod
    def _status_url(config: VideogenConfig, task_id: str) -> str:
        # Jobs live at the API root, also when Settings holds the full submit URL.
        root = config.base_url.partition("?")[0].rstrip("/").removesuffix("/videos/generations")
        return join_api_path(root, f"jobs/{task_id}")

    @staticmethod
    def _build_submit_payload(prompt: str, config: VideogenConfig) -> dict[str, Any]:
        parameters: dict[str, Any] = {}
        if config.duration:
            try:
                parameters["duration"] = int(config.duration)
            except ValueError:
                parameters["duration"] = config.duration
        if config.aspect_ratio:
            parameters["aspect_ratio"] = config.aspect_ratio
        if config.resolution:
            parameters["resolution"] = config.resolution
        return {
            "model": config.model,
            "input": {"type": "text", "prompt": prompt},
            "parameters": parameters,
        }

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        job_id = _job(resp).get("id")
        if not isinstance(job_id, str) or not job_id:
            raise GenerationProviderError("Yir video submission returned no job id.")
        return job_id

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        job = _job(resp)
        status = str(job.get("status") or "").lower()
        result = job.get("result")
        files = result.get("files") if isinstance(result, dict) else None
        if not isinstance(files, list):
            files = []
        urls = [f.get("url") for f in files if isinstance(f, dict)]
        url = next((u for u in urls if isinstance(u, str) and u), "")
        if status == "succeeded" and not url:
            # Report it as a failure instead of polling a finished job until timeout.
            return "failed", "", "the job succeeded but returned no files"
        error = job.get("error")
        if not isinstance(error, dict):
            error = {}
        detail = ": ".join(str(error[k]) for k in ("code", "message") if error.get(k))
        return status, url, detail


def _job(resp: httpx.Response) -> dict[str, Any]:
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise GenerationProviderError("Malformed Yir video job response.")
    return body


__all__ = ["YirVideogenAdapter"]

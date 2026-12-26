"""Yir image-generation adapter.

Yir routes image and video models across several upstream channels behind one
API key. Generation runs as an asynchronous job rather than the OpenAI Images
route:

* ``POST {base}/images/generations`` (with an ``Idempotency-Key`` header)
  → ``{"id": ..., "status": "queued"}``
* ``GET  {base}/jobs/{id}`` → ``{"status": "succeeded",
  "result": {"files": [{"url": <short-lived HTTPS URL>}]}}``

The adapter submits one job per requested image, polls each to a terminal state
and downloads the files so callers always receive raw bytes.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from typing import Any
import uuid

import httpx

from deeptutor.__version__ import __version__
from deeptutor.services.generation_http import (
    GenerationProviderError,
    build_auth_headers,
    join_api_path,
    raise_for_provider,
)
from deeptutor.services.imagegen.base import BaseImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

logger = logging.getLogger(__name__)

_PIXEL_SIZE = re.compile(r"^([1-9]\d*)\s*[x*×]\s*([1-9]\d*)$", re.IGNORECASE)
_RESOLUTION_TIER = re.compile(r"^\d+(\.\d+)?k$", re.IGNORECASE)
_ASPECT_RATIO = re.compile(r"^[1-9]\d*:[1-9]\d*$")
# Most Yir image models size their output with ``resolution`` + ``aspect_ratio``
# and reject exact pixels, so a ``WxH`` size is sent as the closest of these.
_COMMON_RATIOS = {"1:1": 1, "16:9": 16 / 9, "9:16": 9 / 16, "3:2": 3 / 2, "2:3": 2 / 3}


class YirImagegenAdapter(BaseImagegenAdapter):
    """Submit Yir image jobs, poll them, and download the bytes."""

    async def generate(
        self, prompt: str, config: ImagegenConfig, *, n: int = 1
    ) -> list[tuple[bytes, str]]:
        if not config.base_url:
            raise GenerationProviderError("No endpoint URL configured for image generation.")
        headers = {
            "Content-Type": "application/json",
            # Lets Yir tell which integration a request comes from; no user data.
            "User-Agent": f"DeepTutor/{__version__}",
            **build_auth_headers(config.auth_style, config.api_key),
            **(config.extra_headers or {}),
        }
        try:
            async with httpx.AsyncClient(timeout=config.request_timeout) as client:
                # Each job is billed independently. Keep the client open for siblings
                # and return delivered images even if another job fails.
                results = await asyncio.gather(
                    *(
                        self._generate_one(client, prompt, config, headers)
                        for _ in range(max(1, n))
                    ),
                    return_exceptions=True,
                )
            images: list[tuple[bytes, str]] = []
            failures: list[Exception] = []
            for batch in results:
                if isinstance(batch, (GenerationProviderError, httpx.HTTPError)):
                    failures.append(batch)
                elif isinstance(batch, BaseException):
                    raise batch
                else:
                    images.extend(batch)
            if failures and not images:
                raise failures[0]
        except httpx.TimeoutException as exc:
            raise GenerationProviderError(
                f"Yir image request timed out after {config.request_timeout} s. "
                "If this backend legitimately needs longer, raise the model's "
                "request timeout in Settings > Media Generation."
            ) from exc
        except httpx.HTTPError as exc:
            raise GenerationProviderError(f"Yir image request error: {exc}") from exc
        if failures:
            logger.warning(
                "Some Yir images failed. Check the Yir console before retrying missing images."
            )
        return images

    async def _generate_one(
        self,
        client: httpx.AsyncClient,
        prompt: str,
        config: ImagegenConfig,
        headers: dict[str, str],
    ) -> list[tuple[bytes, str]]:
        submit_url = join_api_path(config.base_url, "images/generations")
        logger.debug("Yir image submit url=%s model=%s", submit_url, config.model)
        parameters = self._size_parameters(config.size)
        payload = {
            "model": config.model,
            "input": {"type": "text", "prompt": prompt},
            "parameters": parameters,
        }
        # Yir requires an Idempotency-Key on every submission; one key per job.
        resp = await client.post(
            submit_url, headers={**headers, "Idempotency-Key": uuid.uuid4().hex}, json=payload
        )
        raise_for_provider(resp, "Yir image submission")
        job_id = _job(resp).get("id")
        if not isinstance(job_id, str) or not job_id:
            raise GenerationProviderError("Yir image submission returned no job id.")
        urls = await self._poll(client, config, headers, job_id)
        return [await self._materialize(client, url) for url in urls]

    @staticmethod
    def _size_parameters(size: str) -> dict[str, Any]:
        """Map the one Settings ``size`` string onto Yir parameters: ``2K`` →
        ``resolution``, ``16:9`` → ``aspect_ratio``, ``WxH`` → nearest common
        ratio; anything else goes as ``size`` for Yir to accept or reject."""
        raw = (size or "").strip()
        if not raw:
            return {}
        if pixels := _PIXEL_SIZE.match(raw):
            ratio = int(pixels.group(1)) / int(pixels.group(2))
            nearest = min(_COMMON_RATIOS, key=lambda r: abs(math.log(ratio / _COMMON_RATIOS[r])))
            return {"aspect_ratio": nearest}
        if _RESOLUTION_TIER.match(raw):
            return {"resolution": raw.upper()}
        if _ASPECT_RATIO.match(raw) or raw.lower() == "auto":
            return {"aspect_ratio": raw.lower()}
        return {"size": raw}

    async def _poll(
        self,
        client: httpx.AsyncClient,
        config: ImagegenConfig,
        headers: dict[str, str],
        job_id: str,
    ) -> list[str]:
        # Jobs live at the API root, also when Settings holds the full submit URL.
        root = config.base_url.partition("?")[0].rstrip("/").removesuffix("/images/generations")
        poll_url = join_api_path(root, f"jobs/{job_id}")
        deadline = time.monotonic() + config.poll_timeout
        while True:
            resp = await client.get(poll_url, headers=headers)
            raise_for_provider(resp, "Yir image status")
            job = _job(resp)
            status = str(job.get("status") or "").lower()
            if status == "succeeded":
                result = job.get("result")
                files = result.get("files") if isinstance(result, dict) else None
                if not isinstance(files, list):
                    files = []
                urls = [f.get("url") for f in files if isinstance(f, dict)]
                urls = [u for u in urls if isinstance(u, str) and u]
                if not urls:
                    raise GenerationProviderError(f"Yir image job {job_id} returned no files.")
                return urls
            if status in {"failed", "cancelled"}:
                error = job.get("error")
                if not isinstance(error, dict):
                    error = {}
                detail = ": ".join(str(error[k]) for k in ("code", "message") if error.get(k))
                raise GenerationProviderError(
                    f"Yir image job {status}: {detail or 'no detail provided'}"
                )
            if time.monotonic() >= deadline:
                raise GenerationProviderError(
                    f"Yir image job {job_id} timed out after "
                    f"{config.poll_timeout}s (last status: {status or 'unknown'})."
                )
            await asyncio.sleep(config.poll_interval)

    @staticmethod
    async def _materialize(client: httpx.AsyncClient, url: str) -> tuple[bytes, str]:
        # Result URLs are pre-signed, so the download carries no Yir credentials.
        resp = await client.get(url)
        raise_for_provider(resp, "Yir image download")
        if not resp.content:
            raise GenerationProviderError("Yir image download returned empty data.")
        content_type = resp.headers.get("content-type", "").partition(";")[0].strip().lower()
        if not content_type.startswith("image/"):
            raise GenerationProviderError("Yir image download returned non-image data.")
        return resp.content, content_type


def _job(resp: httpx.Response) -> dict[str, Any]:
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise GenerationProviderError("Malformed Yir job response.")
    return body


__all__ = ["YirImagegenAdapter"]

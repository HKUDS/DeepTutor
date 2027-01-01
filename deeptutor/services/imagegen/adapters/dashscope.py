"""Aliyun DashScope native text-to-image adapter.

DashScope serves image models through three request protocols:

* **Legacy ``text2image``** (``wan2.5`` and earlier): ``POST
  .../services/aigc/text2image/image-synthesis`` with ``input.prompt``; polled
  results carry ``output.results[].url``.
* **Multimodal generation** (``wan2.6`` / ``wan2.7``, ``qwen-image-3.0`` and
  ``qwen-image-2.1``): ``POST .../services/aigc/image-generation/generation``
  with a single ``input.messages`` user turn; polled results carry
  ``output.choices[].message.content[].image``.
* **Synchronous multimodal** (``qwen-image-2.0`` and ``z-image``): the same turn
  sent to ``.../services/aigc/multimodal-generation/generation``, which answers
  with the choices right away.

The first two are asynchronous and share ``GET .../tasks/{task_id}``. Sending a
model to another protocol's route answers ``400 InvalidParameter: url error``
(issue #2422).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    MediaSource,
    get_with_retries,
    join_api_path,
    json_object,
)
from deeptutor.services.generation_shapes import PixelLimits, model_family, parse_shape
from deeptutor.services.generation_vendors import raise_for_dashscope
from deeptutor.services.imagegen.adapters.json_api import JsonImagegenAdapter
from deeptutor.services.imagegen.config import ImagegenConfig

# The prompt-style image API lives under the ``text2image`` namespace; dropping
# that segment falls through to a generic async route that answers
# 400 "task can not be null" for every model.
_LEGACY_SUBMIT_PATH = "services/aigc/text2image/image-synthesis"
# The newer models use the shared multimodal-generation route. It is async-only
# for HTTP callers, so the request keeps the ``X-DashScope-Async`` header.
_MULTIMODAL_SUBMIT_PATH = "services/aigc/image-generation/generation"
_SYNC_SUBMIT_PATH = "services/aigc/multimodal-generation/generation"

#: Model families served by the multimodal-generation protocol. IDs are matched
#: by prefix so dated snapshots (``wan2.7-image-2026xxxx``) route the same way; a
#: new family is one entry here. Everything else stays on the legacy route, so a
#: configuration that works today never changes protocol silently.
_MULTIMODAL_MODEL_PREFIXES = ("wan2.6", "wan2.7", "qwen-image-3", "qwen-image-2.1")
_SYNC_MODEL_PREFIXES = ("qwen-image-2.0", "z-image")

#: Only wan2.7 accepts resolution tiers; wan2.6 and qwen-image take pixels.
_TIER_MODEL_PREFIX = "wan2.7"
#: Within wan2.7, 4K text-to-image is Pro only — ``wan2.7-image`` stops at 2K.
_PRO_4K_MODEL = "wan2.7-image-pro"
_SIZE_TIERS = {"1K", "2K", "4K"}

_QWEN_SIZES = PixelLimits(min_area=512**2, max_area=2048**2, max_ratio=8)
_WAN_MID_SIZES = PixelLimits(min_area=1280**2, max_area=1440**2, max_ratio=4)
_WAN_OLD_SIZES = PixelLimits(min_edge=512, max_edge=1440)
#: Accepted pixels per model. Unlisted models get the size as it was asked for.
_SIZES: dict[str, PixelLimits] = {
    "wan2.7-image": PixelLimits(min_area=768**2, max_area=2048**2, max_ratio=8),
    "wan2.7-image-pro": PixelLimits(min_area=768**2, max_area=4096**2, max_ratio=8),
    "wan2.6-t2i": _WAN_MID_SIZES,
    "wan2.5-t2i-preview": _WAN_MID_SIZES,
    **dict.fromkeys(
        (
            "wan2.2-t2i-flash",
            "wan2.2-t2i-plus",
            "wanx2.1-t2i-plus",
            "wan2.1-t2i-plus",
            "wanx2.1-t2i-turbo",
            "wan2.1-t2i-turbo",
            "wanx2.0-t2i-turbo",
        ),
        _WAN_OLD_SIZES,
    ),
    **dict.fromkeys(
        (
            "qwen-image-3.0",
            "qwen-image-3.0-pro",
            "qwen-image-2.1-turbo",
            "qwen-image-2.1-pro",
            "qwen-image-2.0",
            "qwen-image-2.0-pro",
            "z-image-turbo",
        ),
        _QWEN_SIZES,
    ),
}


def _is_multimodal(model: str) -> bool:
    """Whether ``model`` takes the prompt as a user turn."""
    return model.strip().lower().startswith((*_MULTIMODAL_MODEL_PREFIXES, *_SYNC_MODEL_PREFIXES))


def _is_sync(model: str) -> bool:
    """Whether ``model`` answers the request itself instead of starting a task."""
    return model.strip().lower().startswith(_SYNC_MODEL_PREFIXES)


class DashScopeImagegenAdapter(JsonImagegenAdapter):
    """Submit a DashScope image request, wait for its task if it starts one."""

    action = "DashScope image task submission"

    def batch_size(self, config: ImagegenConfig) -> int:
        return 1 if model_family(config.model).startswith("z-image") else 4

    def url(self, config: ImagegenConfig) -> str:
        return join_api_path(config.base_url, self._submit_path(config.model))

    def headers(self, config: ImagegenConfig) -> dict[str, str]:
        """Headers for the submit POST — task protocols need the async switch."""
        headers = super().headers(config)
        return headers if _is_sync(config.model) else {"X-DashScope-Async": "enable", **headers}

    def _poll_headers(self, config: ImagegenConfig) -> dict[str, str]:
        """Headers for the poll GET — never carry the async switch.

        ``X-DashScope-Async`` selects the asynchronous submission mode, which
        only the POST routes implement. Replaying it on ``GET /tasks/{id}`` makes
        the gateway look for an async capability the caller may not have: some
        workspace-scoped keys answer ``403 AccessDenied: current user api does
        not support asynchronous calls`` for every poll, so a task that succeeded
        upstream is reported as a failure.
        """
        return super().headers(config)

    def payload(self, prompt: str, config: ImagegenConfig, n: int) -> dict[str, Any]:
        return self._submit_payload(prompt, config, n=n)

    @staticmethod
    def _submit_path(model: str) -> str:
        """The submit route for ``model``'s protocol."""
        if _is_sync(model):
            return _SYNC_SUBMIT_PATH
        return _MULTIMODAL_SUBMIT_PATH if _is_multimodal(model) else _LEGACY_SUBMIT_PATH

    @staticmethod
    def _submit_payload(prompt: str, config: ImagegenConfig, *, n: int) -> dict[str, Any]:
        parameters: dict[str, Any] = {"n": max(1, n)}
        size = DashScopeImagegenAdapter._size(config.model, config.size)
        if size:
            parameters["size"] = size
        if _is_multimodal(config.model):
            # The prompt is the single text part of one user turn. ``style`` is
            # not a parameter on this protocol and is dropped; the thinking
            # switch is left at the upstream default rather than sent, because
            # its name differs per family (``thinking_mode`` on wan2.7,
            # ``enable_thinking`` on qwen-image) and wan2.6 rejects both.
            return {
                "model": config.model,
                "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
                "parameters": parameters,
            }
        if config.style:
            parameters["style"] = config.style
        return {
            "model": config.model,
            "input": {"prompt": prompt},
            "parameters": parameters,
        }

    @staticmethod
    def _size(model: str, size: str) -> str:
        """Spell a configured size the way ``model`` accepts it.

        Settings keeps one ``size`` string for every image provider, so it can
        arrive as ``1024x1024`` (the OpenAI spelling) or as a ``1K``/``2K`` tier.
        DashScope writes pixels as ``W*H``, only wan2.7 takes tiers, and each
        generation has its own range: 1024x1024 is too small for wan2.6.
        """
        shape = parse_shape(size)
        if shape.tier in _SIZE_TIERS and not shape.aspect:
            if not model.strip().lower().startswith(_TIER_MODEL_PREFIX):
                raise GenerationProviderError(
                    f"DashScope model {model} needs an explicit width*height size such as "
                    f"1280*1280; the {shape.tier} resolution tiers are wan2.7 only."
                )
            if shape.tier == "4K" and not model.strip().lower().startswith(_PRO_4K_MODEL):
                raise GenerationProviderError(
                    f"DashScope model {model} does not support 4K output; 4K text-to-image is "
                    "available only on wan2.7-image-pro. Use 1K or 2K, or a width*height size."
                )
            return shape.tier
        if not (shape.aspect or shape.tier):
            return ""
        width, height = _SIZES.get(model_family(model), PixelLimits()).fit(shape)
        return f"{width}*{height}"

    @staticmethod
    def _result_urls(output: dict[str, Any]) -> list[str]:
        """Image URLs from a completed task under either protocol's ``output``."""
        results = output.get("results")
        if isinstance(results, list):
            # Legacy text2image: successful entries carry a URL, failed ones a
            # code/message pair.
            urls: list[str] = []
            for item in results:
                url = item.get("url") if isinstance(item, dict) else None
                if isinstance(url, str) and url:
                    urls.append(url)
            if urls:
                return urls
        urls = []
        for choice in output.get("choices") or []:
            message = choice.get("message") if isinstance(choice, dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            for part in content or []:
                url = part.get("image") if isinstance(part, dict) else None
                if isinstance(url, str) and url:
                    urls.append(url)
        return urls

    def _finished(self, output: dict[str, Any]) -> list[MediaSource]:
        urls = self._result_urls(output)
        if not urls:
            raise GenerationProviderError("Successful DashScope image task had no image URLs.")
        return [MediaSource.from_uri(url) for url in urls]

    async def collect(
        self, client: httpx.AsyncClient, config: ImagegenConfig, body: Any
    ) -> list[MediaSource]:
        raise_for_dashscope(body, self.action)
        output = body.get("output")
        if _is_sync(config.model):
            return self._finished(output if isinstance(output, dict) else {})
        task_id = output.get("task_id") if isinstance(output, dict) else None
        if not isinstance(task_id, str) or not task_id:
            raise GenerationProviderError("DashScope image submission returned no task id.")
        return self._finished(await self._poll(client, config, task_id))

    async def _poll(
        self, client: httpx.AsyncClient, config: ImagegenConfig, task_id: str
    ) -> dict[str, Any]:
        """The ``output`` of the finished task."""
        poll_url = join_api_path(
            config.base_url, f"tasks/{task_id}", submit=self._submit_path(config.model)
        )
        action = "DashScope image task status"
        deadline = time.monotonic() + config.poll_timeout
        while True:
            resp = await get_with_retries(
                client,
                poll_url,
                action,
                delay=config.poll_interval,
                headers=self._poll_headers(config),
            )
            data = json_object(resp, action)
            raise_for_dashscope(data, action)
            output = data.get("output")
            if not isinstance(output, dict):
                raise GenerationProviderError("Malformed DashScope image task response.")
            status = str(output.get("task_status") or "").lower()
            if status in {"succeeded", "success"}:
                return output
            if status in {"failed", "canceled", "cancelled", "expired", "unknown"}:
                message = output.get("message") or "no detail provided"
                raise GenerationProviderError(f"DashScope image task {status}: {message}")
            if time.monotonic() >= deadline:
                raise GenerationProviderError(
                    f"DashScope image task {task_id} timed out after {config.poll_timeout}s "
                    f"(last status: {status or 'unknown'})."
                )
            await asyncio.sleep(config.poll_interval)


__all__ = ["DashScopeImagegenAdapter"]

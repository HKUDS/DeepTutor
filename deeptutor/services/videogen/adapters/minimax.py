"""MiniMax adapter for the H3 video models and the older Hailuo route.

H3 lives under ``/v2`` and names the clip in the task. Hailuo stays under
``/v1`` and names a file ID, which one more request turns into a link.
"""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import (
    GenerationProviderError,
    get_with_retries,
    join_api_path,
    json_object,
)
from deeptutor.services.generation_shapes import VideoLimits, model_family
from deeptutor.services.generation_vendors import raise_for_minimax
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter, error_text
from deeptutor.services.videogen.config import VideogenConfig

_RATIOS = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")
_FILE = "file:"
_SUBMIT_PATH = "video_generation"


def _h3(first: int, *tiers: str) -> VideoLimits:
    return VideoLimits(tiers, _RATIOS, range(first, 16))


_HAILUO = VideoLimits(("768P", "1080P"), seconds=(6, 10))
_T2V_01 = VideoLimits(("720P",), seconds=(6,))


def _is_h3(config: VideogenConfig) -> bool:
    return not model_family(config.model).startswith(("minimax-hailuo", "t2v-01"))


class MiniMaxVideogenAdapter(AsyncTaskVideogenAdapter):
    label = "MiniMax video"
    limits = {
        "minimax-h3": _h3(4, "480P", "768P", "2K"),
        "minimax-h3-highspeed": _h3(4, "480P", "768P"),
        "minimax-h3-lite": _h3(4, "480P", "768P"),
        "minimax-h3-nc": _h3(4, "480P", "768P"),
        "minimax-h3-mg": _h3(4, "768P", "2K"),
        "minimax-h3-max": _h3(5, "480P", "768P", "1080P"),
        "minimax-h3-max-turbo": _h3(5, "480P", "768P", "1080P"),
        "minimax-hailuo-2.3": _HAILUO,
        "minimax-hailuo-02": _HAILUO,
        "t2v-01": _T2V_01,
        "t2v-01-director": _T2V_01,
    }

    @staticmethod
    def _url(config: VideogenConfig, path: str) -> str:
        """A route under the version this model is served from."""
        root = config.base_url.rstrip("/").removesuffix(f"/{_SUBMIT_PATH}")
        root = root.removesuffix("/v1").removesuffix("/v2")
        return join_api_path(f"{root}/{'v2' if _is_h3(config) else 'v1'}", path)

    def _submit_url(self, config: VideogenConfig) -> str:
        return self._url(config, _SUBMIT_PATH)

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        ask = cls._ask(config)
        if _is_h3(config):
            # Resolution, ratio and length are all required.
            return {
                "model": config.model,
                "content": [{"type": "text", "text": prompt}],
                "resolution": ask.tier.upper() or "768P",
                "ratio": ask.ratio or "16:9",
                "duration": ask.seconds or 5,
            }
        if ask.ratio:
            raise GenerationProviderError(
                f"{config.model} has no aspect ratio setting. Leave it out, or use MiniMax-H3."
            )
        if ask.seconds == 10 and ask.tier == "1080P":
            raise GenerationProviderError(f"{config.model} makes 10-second videos at 768P only.")
        fields = {"duration": ask.seconds, "resolution": ask.tier.upper()}
        return {
            "model": config.model,
            "prompt": prompt,
            **{name: value for name, value in fields.items() if value},
        }

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        action = "MiniMax video submission"
        data = json_object(resp, action)
        raise_for_minimax(data, action)
        task_id = data.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise GenerationProviderError("MiniMax video submission returned no task id.")
        return task_id

    async def _check(
        self, client: httpx.AsyncClient, config: VideogenConfig, task_id: str
    ) -> httpx.Response:
        query = f"query/{_SUBMIT_PATH}"
        path = f"{query}/{task_id}" if _is_h3(config) else f"{query}?task_id={task_id}"
        return await self._get(client, config, path, "MiniMax video status")

    async def _get(
        self, client: httpx.AsyncClient, config: VideogenConfig, path: str, action: str
    ) -> httpx.Response:
        return await get_with_retries(
            client,
            self._url(config, path),
            action,
            delay=config.poll_interval,
            headers=self._headers(config),
        )

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        action = "MiniMax video status"
        data = json_object(resp, action)
        raise_for_minimax(data, action)
        task = data.get("task")
        if isinstance(task, dict):
            content = task.get("content")
            url = content.get("url") if isinstance(content, dict) else None
            status = str(task.get("status") or "").lower()
            return status, url if isinstance(url, str) else "", error_text(task.get("error"))
        file_id = data.get("file_id")
        return str(data.get("status") or "").lower(), f"{_FILE}{file_id}" if file_id else "", ""

    async def _download(
        self, client: httpx.AsyncClient, config: VideogenConfig, result: str
    ) -> tuple[bytes, str]:
        if result.startswith(_FILE):
            action = "MiniMax video file"
            file_id = result.removeprefix(_FILE)
            resp = await self._get(client, config, f"files/retrieve?file_id={file_id}", action)
            data = json_object(resp, action)
            raise_for_minimax(data, action)
            stored = data.get("file")
            result = str(stored.get("download_url") or "") if isinstance(stored, dict) else ""
        return await super()._download(client, config, result)


__all__ = ["MiniMaxVideogenAdapter"]

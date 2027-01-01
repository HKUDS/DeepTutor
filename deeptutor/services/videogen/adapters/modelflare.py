"""Modelflare video adapter.

``POST {base}/videos`` creates a task, ``GET {base}/videos/{id}`` reports on it
and ``GET {base}/videos/{id}/content`` returns the clip. The gateway accepts flat
fields for most models; the original Seedance and HappyWan models keep their
vendors' envelopes.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from deeptutor.services.generation_http import json_object
from deeptutor.services.generation_shapes import VideoLimits
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter, error_text
from deeptutor.services.videogen.config import VideogenConfig

_SEEDANCE_NATIVE = re.compile(r"^seedance-2\.\d(?:-fast|-mini)?$")
_WAN_NATIVE = {"happywan", "happywan-prime"}
# These spell their tiers 1080P and 2K, the others 1080p and 4k.
_UPPER_TIERS = _WAN_NATIVE | {"minimax-h3", "wan3.0-video", "wan3.0-video-prime"}


def _seedance(longest: int, *tiers: str) -> VideoLimits:
    ratios = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16", "adaptive")
    return VideoLimits(tiers=tiers, ratios=ratios, seconds=range(4, longest + 1), auto_length=True)


class ModelflareVideogenAdapter(AsyncTaskVideogenAdapter):
    label = "Modelflare video"
    limits = {
        "seedance-2.6": _seedance(30, "720p", "1080p", "4k"),
        "seedance-2.0-fast": _seedance(15, "480p", "720p"),
        "seedance-2.0-mini": _seedance(15, "480p", "720p"),
    }

    def _submit_path(self, config: VideogenConfig) -> str:
        return "videos"

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        ask, model = cls._ask(config), config.model.lower()
        tier = ask.tier.upper() if model in _UPPER_TIERS else ask.tier
        fields = {"resolution": tier, "ratio": ask.ratio, "duration": ask.seconds}
        fields = {name: value for name, value in fields.items() if value}
        if model in _WAN_NATIVE:
            body: dict[str, Any] = {"input": {"prompt": prompt}}
            return {"model": config.model, **body, **({"parameters": fields} if fields else {})}
        if _SEEDANCE_NATIVE.match(model):
            body = {"content": [{"type": "text", "text": prompt}]}
        else:
            body = {"prompt": prompt}
        return {"model": config.model, **body, **fields}

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        """The finished video is named by its task: links in the reply can expire."""
        data = json_object(resp, "Modelflare video status")
        error = error_text(data.get("error")) or str(
            data.get("error_message") or data.get("error_code") or ""
        )
        task = resp.request.url
        content = str(task.copy_with(path=f"{task.path}/content"))
        return str(data.get("status") or "").lower(), content, error


__all__ = ["ModelflareVideogenAdapter"]

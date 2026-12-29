"""Aliyun DashScope native text-to-video adapter.

Every model uses one submit route and one task route. Wan up to 2.6 takes exact
pixels in ``size``; Wan 2.7 and later, HappyHorse and HappyWan take a
``resolution`` tier next to a ``ratio``.
"""

from __future__ import annotations

from typing import Any

import httpx

from deeptutor.services.generation_http import GenerationProviderError, json_object
from deeptutor.services.generation_shapes import VideoLimits, read_video_ask
from deeptutor.services.generation_vendors import raise_for_dashscope
from deeptutor.services.videogen.adapters.async_task import AsyncTaskVideogenAdapter
from deeptutor.services.videogen.config import VideogenConfig

# Same shape as the image adapter: the submit route is
# ``video-generation/video-synthesis``. Without the trailing segment the
# gateway answers 400 "task can not be null".
_SUBMIT_PATH = "services/aigc/video-generation/video-synthesis"

_SIZES_BY_TIER = {
    "480p": {"16:9": "832*480", "9:16": "480*832", "1:1": "624*624"},
    "720p": {
        "16:9": "1280*720",
        "9:16": "720*1280",
        "1:1": "960*960",
        "4:3": "1088*832",
        "3:4": "832*1088",
    },
    "1080p": {
        "16:9": "1920*1080",
        "9:16": "1080*1920",
        "1:1": "1440*1440",
        "4:3": "1632*1248",
        "3:4": "1248*1632",
    },
}

_WAN_21_TURBO = ("720p", {"480p", "720p"})
_WAN_21_PLUS = ("720p", {"720p"})
_MODEL_TIERS = {
    "wanx2.1-t2v-turbo": _WAN_21_TURBO,
    "wan2.1-t2v-turbo": _WAN_21_TURBO,
    "wanx2.1-t2v-plus": _WAN_21_PLUS,
    "wan2.1-t2v-plus": _WAN_21_PLUS,
    "wan2.2-t2v-plus": ("1080p", {"480p", "1080p"}),
    "wan2.5-t2v-preview": ("1080p", {"480p", "720p", "1080p"}),
    "wan2.6-t2v": ("1080p", {"720p", "1080p"}),
}
_FIXED_FIVE_SECOND_MODELS = {
    "wanx2.1-t2v-turbo",
    "wan2.1-t2v-turbo",
    "wanx2.1-t2v-plus",
    "wan2.1-t2v-plus",
    "wan2.2-t2v-plus",
}

#: Families that take ``resolution`` and ``ratio``. Matched by prefix, so a later
#: release of the same family works before its limits are listed below.
_TIER_AND_RATIO_PREFIXES = ("wan2.7", "wan3", "happyhorse", "happywan")
_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4")
_WIDE_RATIOS = (*_RATIOS, "21:9", "adaptive")
_HORSE_RATIOS = (*_RATIOS, "4:5", "5:4", "9:21", "21:9")
_ALL_TIERS = ("480P", "720P", "1080P")

_WAN_3 = VideoLimits(_ALL_TIERS, _WIDE_RATIOS, range(2, 31), auto_length=True)
_HORSE = VideoLimits(_ALL_TIERS, _HORSE_RATIOS, range(3, 16))
_HAPPYWAN = VideoLimits(_ALL_TIERS, _WIDE_RATIOS, range(2, 46), auto_length=True)
_HAPPYWAN_PRIME = VideoLimits(
    (*_ALL_TIERS, "4K"), (*_WIDE_RATIOS, "UHD", "DCI"), range(2, 46), auto_length=True
)


def _takes_ratio(model: str) -> bool:
    return model.strip().lower().startswith(_TIER_AND_RATIO_PREFIXES)


class DashScopeVideogenAdapter(AsyncTaskVideogenAdapter):
    """Run a DashScope video-generation task and download the rendered file."""

    label = "DashScope video"
    limits = {
        "wan2.5-t2v-preview": VideoLimits(seconds=(5, 10)),
        "wan2.6-t2v": VideoLimits(seconds=range(2, 16)),
        "wan2.7-t2v": VideoLimits(("720P", "1080P"), _RATIOS, range(2, 16)),
        "wan3.0-video": _WAN_3,
        "wan3.0-video-prime": _WAN_3,
        "happyhorse-1.0-t2v": _HORSE,
        "happyhorse-1.1-t2v": _HORSE,
        "happywan": _HAPPYWAN,
        "happywan-prime": _HAPPYWAN_PRIME,
        "happywan-prime-us": _HAPPYWAN_PRIME,
    }
    # The gateway answers UNKNOWN for a task that does not exist or has expired.
    failure_states = AsyncTaskVideogenAdapter.failure_states | {"unknown"}

    def _submit_path(self, config: VideogenConfig) -> str:
        return _SUBMIT_PATH

    def _status_path(self, config: VideogenConfig, task_id: str) -> str:
        return f"tasks/{task_id}"

    def _submit_headers(self, config: VideogenConfig) -> dict[str, str]:
        # Submitting only: some keys are refused when a status check carries it.
        return {"X-DashScope-Async": "enable", **self._headers(config)}

    @classmethod
    def _payload(cls, prompt: str, config: VideogenConfig) -> dict[str, Any]:
        parameters: dict[str, Any] = {}
        if _takes_ratio(config.model):
            ask = cls._ask(config)
            fields = {"resolution": ask.tier.upper(), "ratio": ask.ratio, "duration": ask.seconds}
            parameters = {name: value for name, value in fields.items() if value}
        else:
            if size := cls._size(config):
                parameters["size"] = size
            asked = read_video_ask("", config.duration, "")
            if config.model in _FIXED_FIVE_SECOND_MODELS:
                if asked.seconds not in (None, 5):
                    raise GenerationProviderError(
                        f"DashScope model {config.model} only supports a 5-second video."
                    )
            elif asked.seconds is not None:
                parameters["duration"] = cls._limits(config).check(asked, config.model).seconds
        return {
            "model": config.model,
            "input": {"prompt": prompt},
            "parameters": parameters,
        }

    @staticmethod
    def _size(config: VideogenConfig) -> str:
        if not config.resolution and not config.aspect_ratio:
            return ""

        model_sizes = _MODEL_TIERS.get(config.model)
        resolution = config.resolution.strip().lower().replace("x", "*")
        ratio = config.aspect_ratio.strip() or "16:9"

        # Settings has a shared resolution field: accept either its usual tier
        # ("720p") or an exact width*height.
        for tier, sizes in _SIZES_BY_TIER.items():
            if resolution in sizes.values():
                if config.aspect_ratio and sizes.get(ratio) != resolution:
                    raise GenerationProviderError(
                        f"DashScope video size {resolution!r} conflicts with aspect ratio {ratio!r}."
                    )
                selected_tier = tier
                selected_size = resolution
                break
        else:
            selected_tier = resolution or (model_sizes[0] if model_sizes else "")
            if not selected_tier:
                raise GenerationProviderError(
                    f"Set a video resolution when using aspect ratio with DashScope model {config.model}."
                )
            sizes = _SIZES_BY_TIER.get(selected_tier)
            if sizes is None or ratio not in sizes:
                raise GenerationProviderError(
                    f"Unsupported DashScope video resolution/aspect ratio: "
                    f"{selected_tier!r}, {ratio!r}."
                )
            selected_size = sizes[ratio]

        if model_sizes and selected_tier not in model_sizes[1]:
            raise GenerationProviderError(
                f"DashScope model {config.model} does not support {selected_tier} video."
            )
        return selected_size

    @staticmethod
    def _extract_task_id(resp: httpx.Response) -> str:
        action = "DashScope video task submission"
        data = json_object(resp, action)
        raise_for_dashscope(data, action)
        output = data.get("output")
        if isinstance(output, dict) and isinstance(output.get("task_id"), str):
            return output["task_id"]
        raise GenerationProviderError("DashScope video submission returned no task id.")

    @staticmethod
    def _extract_status(resp: httpx.Response) -> tuple[str, str, str]:
        action = "DashScope video task status"
        data = json_object(resp, action)
        raise_for_dashscope(data, action)
        output = data.get("output")
        if not isinstance(output, dict):
            raise GenerationProviderError("Malformed DashScope video task response.")
        url = output.get("video_url")
        return (
            str(output.get("task_status") or "").lower(),
            url if isinstance(url, str) else "",
            str(output.get("message") or output.get("code") or ""),
        )


__all__ = ["DashScopeVideogenAdapter"]

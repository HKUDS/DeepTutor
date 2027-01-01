"""Video-generation service — text-to-video via the active model catalog.

Public facade used by the chat tool, the API router and the config test runner.
Config is resolved from ``services.videogen`` exactly like llm/embedding/tts, so
video providers are configured through the same Settings catalog UI.

Generation is an async task (submit → poll → download); pass ``progress`` to
forward render status to the caller (e.g. the chat stream).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from deeptutor.services.generation_http import GenerationProviderError
from deeptutor.services.videogen.adapters import get_videogen_adapter
from deeptutor.services.videogen.base import ProgressFn
from deeptutor.services.videogen.config import VideogenConfig

if TYPE_CHECKING:
    from deeptutor.services.llm.service_usage import ServiceMeasurement


async def generate_video(
    prompt: str,
    *,
    catalog: dict[str, Any] | None = None,
    aspect_ratio: str | None = None,
    duration: str | None = None,
    resolution: str | None = None,
    progress: ProgressFn | None = None,
) -> tuple[bytes, str]:
    """Generate one video for ``prompt`` using the active videogen selection.

    Returns ``(video_bytes, content_type)``. ``aspect_ratio`` / ``duration`` /
    ``resolution`` override the catalog defaults for this call.
    """
    from deeptutor.services.config.provider_runtime import resolve_videogen_runtime_config
    from deeptutor.services.llm.service_usage import VIDEOS

    prompt = (prompt or "").strip()
    if not prompt:
        raise GenerationProviderError("Cannot generate a video from an empty prompt.")
    config = resolve_videogen_runtime_config(catalog=catalog)
    if aspect_ratio:
        config.aspect_ratio = aspect_ratio
    if duration:
        config.duration = duration
    if resolution:
        config.resolution = resolution
    adapter = get_videogen_adapter(config.adapter)
    meter = _video_meter(config)
    try:
        video = await adapter.generate(prompt, config, progress=progress)
    except BaseException:
        meter.finish(status="failed")
        raise
    meter.finish(units={VIDEOS: 1})
    return video


async def probe_video(prompt: str, *, catalog: dict[str, Any] | None = None) -> str:
    """Validate endpoint, key and model without waiting for a render.

    Used by the Settings "Test connection" button. Most vendors offer no free
    check, so this usually starts one short video that is billed like any other.
    """
    from deeptutor.services.config.provider_runtime import resolve_videogen_runtime_config

    prompt = (prompt or "").strip() or "A short test clip."
    config = resolve_videogen_runtime_config(catalog=catalog)
    adapter = get_videogen_adapter(config.adapter)
    meter = _video_meter(config)
    try:
        answer = await adapter.probe(prompt, config)
    except BaseException:
        meter.finish(status="failed")
        raise
    meter.finish()
    return answer


def _video_meter(config: VideogenConfig) -> ServiceMeasurement:
    """Start counting one video request in the account's usage ledger."""
    from deeptutor.services.config.provider_runtime import VIDEOGEN_PROVIDERS
    from deeptutor.services.llm.service_usage import ServiceMeasurement

    return ServiceMeasurement(
        "videogen",
        provider=config.provider_name,
        model=config.model,
        spec=VIDEOGEN_PROVIDERS.get(config.provider_name),
        base_url=config.base_url,
    )


__all__ = ["GenerationProviderError", "VideogenConfig", "generate_video", "probe_video"]

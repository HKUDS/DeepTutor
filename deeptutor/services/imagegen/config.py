"""Resolved runtime configuration for image-generation providers.

This dataclass is the read-side adapter between the model catalog
(``services.imagegen``) and the HTTP adapter. It mirrors the shape of
:class:`TTSConfig` so a single OpenAI-compatible adapter can cover OpenAI
DALL·E / gpt-image, Volcengine Ark Seedream and compatible gateways by swapping
``base_url`` + ``api_key`` + ``model``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from deeptutor.services.generation_http import (
    AUTH_BEARER,
    DEFAULT_IMAGEGEN_REQUEST_TIMEOUT,
)


@dataclass(slots=True)
class ImagegenConfig:
    """Resolved text-to-image configuration for one generation call."""

    model: str
    provider_name: str = "openai"
    adapter: str = "openai_compat"
    auth_style: str = AUTH_BEARER
    api_key: str = ""
    base_url: str = ""
    api_version: str | None = None
    extra_headers: dict[str, str] = field(default_factory=dict)
    # Provider/model-specific generation knobs. Empty → omit from the request
    # and let the provider use its default.
    size: str = ""  # e.g. "1024x1024"
    quality: str = ""  # e.g. "standard" | "hd"
    style: str = ""  # e.g. "natural" | "vivid"
    response_format: str = ""  # "" | "url" | "b64_json"
    # Image generation is slow. ``imagegen_timeout_seconds`` in the system
    # settings bounds one image, whether the provider answers the request itself
    # or has to be polled; the catalog's ``request_timeout`` can still narrow a
    # single request for one model (see resolve_imagegen_runtime_config).
    request_timeout: int = DEFAULT_IMAGEGEN_REQUEST_TIMEOUT
    poll_interval: float = 2.0
    poll_timeout: int = DEFAULT_IMAGEGEN_REQUEST_TIMEOUT


__all__ = ["ImagegenConfig"]

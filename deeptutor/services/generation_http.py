"""Shared HTTP plumbing for media-generation providers (imagegen / videogen).

Image- and video-generation endpoints across OpenAI, Volcengine Ark (Seedream /
Seedance) and compatible gateways share the same auth + base-URL conventions as
the rest of the OpenAI-compatible cluster. This module factors out the few
helpers both generation services need so each adapter stays thin.

Voice keeps its own copy in ``services/voice/base.py`` — this module is
deliberately scoped to image/video generation rather than refactoring voice.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging

import httpx

logger = logging.getLogger(__name__)

# Auth header styles understood by the generation adapters.
AUTH_BEARER = "bearer"  # Authorization: Bearer <key>  (OpenAI, Volcengine, gateways)
AUTH_API_KEY_HEADER = "api_key_header"  # api-key: <key>  (Azure OpenAI)

# Defaults for the per-request HTTP timeout of generation calls. Each can be
# overridden per model through the catalog field ``request_timeout`` (same
# convention as the voice services), bounded by these bounds.
DEFAULT_IMAGEGEN_REQUEST_TIMEOUT = 120
DEFAULT_VIDEOGEN_REQUEST_TIMEOUT = 60
GENERATION_REQUEST_TIMEOUT_MIN = 10
GENERATION_REQUEST_TIMEOUT_MAX = 3600

# Consecutive tries of one status check or download, and the HTTP answers worth
# another: they come from a busy or restarting gateway, not from the task.
MAX_GET_ATTEMPTS = 5
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def resolve_generation_request_timeout(value: object, *, default: int, label: str) -> int:
    """Resolve a catalog ``request_timeout`` override.

    An unset field keeps the service default; invalid edits fail loudly, and
    values are bounded so one typo cannot park a request thread indefinitely.
    """
    if value is None or value == "":
        return default
    try:
        timeout = int(str(value).strip())
    except (TypeError, ValueError):
        timeout = 0
    if not GENERATION_REQUEST_TIMEOUT_MIN <= timeout <= GENERATION_REQUEST_TIMEOUT_MAX:
        raise ValueError(
            f"{label} request timeout must be a whole number between "
            f"{GENERATION_REQUEST_TIMEOUT_MIN} and {GENERATION_REQUEST_TIMEOUT_MAX} seconds."
        )
    return timeout


class GenerationProviderError(RuntimeError):
    """Raised when an image/video provider request fails or is misconfigured."""


def decode_base64_media(payload: str, action: str) -> bytes:
    """Decode an inline provider result and reject malformed/empty media.

    Provider protocol failures should reach the model as an actionable tool
    failure, not bubble out as an unrelated ``binascii.Error`` or get published
    as a zero-byte image.
    """
    try:
        data = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise GenerationProviderError(f"{action} returned invalid base64 data.") from exc
    if not data:
        raise GenerationProviderError(f"{action} returned empty base64 data.")
    return data


def build_auth_headers(auth_style: str, api_key: str) -> dict[str, str]:
    """Map an ``auth_style`` + key onto request headers.

    ``bearer`` (default) → ``Authorization: Bearer``; ``api_key_header`` →
    ``api-key`` (Azure OpenAI).
    """
    if not api_key:
        return {}
    if auth_style == AUTH_API_KEY_HEADER:
        return {"api-key": api_key}
    return {"Authorization": f"Bearer {api_key}"}


def join_api_path(base_url: str, suffix: str) -> str:
    """Append an OpenAI-style path to a configured API base.

    ``base_url`` is the API base (e.g. ``https://api.openai.com/v1`` or
    ``https://ark.cn-beijing.volces.com/api/v3``); ``suffix`` is the relative
    path (e.g. ``images/generations``). If the admin already pasted a full
    endpoint ending in ``suffix`` it is returned verbatim, query string kept.
    """
    base = (base_url or "").strip()
    if not base:
        raise GenerationProviderError("No endpoint URL configured for this provider.")
    head, sep, query = base.partition("?")
    norm_suffix = suffix.strip("/")
    if head.rstrip("/").endswith(norm_suffix):
        return base
    joined = f"{head.rstrip('/')}/{norm_suffix}"
    return f"{joined}?{query}" if sep else joined


def raise_for_provider(resp: httpx.Response, action: str) -> None:
    """Surface a provider error with a trimmed body for diagnostics."""
    if resp.status_code < 400:
        return
    detail = (resp.text or "").strip()[:400]
    raise GenerationProviderError(
        f"{action} failed with HTTP {resp.status_code}" + (f": {detail}" if detail else ".")
    )


async def get_with_retries(
    client: httpx.AsyncClient,
    url: str,
    action: str,
    *,
    delay: float,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """GET the status or the result of an accepted task, through a short outage.

    The provider finishes and bills an accepted task whatever happens to one of
    these requests, so a dropped connection or a 502 must not abandon it. The
    last try reports its failure like a single request would.
    """
    attempt = 1
    while True:
        last = attempt == MAX_GET_ATTEMPTS
        try:
            resp = await client.get(url, headers=headers)
            if last or resp.status_code not in _RETRYABLE_STATUS_CODES:
                raise_for_provider(resp, action)
                return resp
            reason = f"HTTP {resp.status_code}"
        except httpx.TransportError as exc:
            if last:
                raise
            reason = str(exc) or type(exc).__name__
        logger.warning("%s failed (%s), attempt %d; trying again", action, reason, attempt)
        attempt += 1
        await asyncio.sleep(delay)


__all__ = [
    "AUTH_BEARER",
    "AUTH_API_KEY_HEADER",
    "MAX_GET_ATTEMPTS",
    "GenerationProviderError",
    "build_auth_headers",
    "decode_base64_media",
    "get_with_retries",
    "join_api_path",
    "raise_for_provider",
]

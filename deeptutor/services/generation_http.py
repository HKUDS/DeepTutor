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
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import logging
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

# Auth header styles understood by the generation adapters.
AUTH_BEARER = "bearer"  # Authorization: Bearer <key>  (OpenAI, Volcengine, gateways)
AUTH_API_KEY_HEADER = "api_key_header"  # api-key: <key>  (Azure OpenAI)
AUTH_GOOGLE = "google"  # x-goog-api-key: <key>  (Gemini API)
AUTH_TOKEN = "token"  # Authorization: Token <key>  (Vidu)

# Defaults for the per-request HTTP timeout of generation calls. Each can be
# overridden per model through the catalog field ``request_timeout`` (same
# convention as the voice services), bounded by these bounds. Most image APIs
# answer the request itself, so one request may use the whole wait for an image;
# a video request only submits or polls.
DEFAULT_IMAGEGEN_REQUEST_TIMEOUT = 300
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
    ``api-key`` (Azure OpenAI); ``google`` → ``x-goog-api-key``; ``token`` →
    ``Authorization: Token`` (Vidu).
    """
    if not api_key:
        return {}
    if auth_style == AUTH_GOOGLE:
        return {"x-goog-api-key": api_key}
    if auth_style == AUTH_TOKEN:
        return {"Authorization": f"Token {api_key}"}
    if auth_style == AUTH_API_KEY_HEADER:
        return {"api-key": api_key}
    return {"Authorization": f"Bearer {api_key}"}


def join_api_path(base_url: str, suffix: str, *, submit: str = "") -> str:
    """Append an OpenAI-style path to a configured API base.

    ``base_url`` is the API base (e.g. ``https://api.openai.com/v1`` or
    ``https://ark.cn-beijing.volces.com/api/v3``); ``suffix`` is the relative
    path (e.g. ``images/generations``). If the admin already pasted a full
    endpoint ending in ``suffix`` it is returned verbatim, query string kept.

    ``submit`` names the path work is submitted to, for building a sibling of it:
    an admin who pasted that endpoint still gets the right status address.
    """
    base = (base_url or "").strip()
    if not base:
        raise GenerationProviderError("No endpoint URL configured for this provider.")
    split_at = min(
        (index for index in (base.find("?"), base.find("#")) if index >= 0),
        default=len(base),
    )
    head, tail = base[:split_at], base[split_at:]
    norm_suffix = suffix.strip("/")
    if submit:
        head = head.rstrip("/").removesuffix("/" + submit.strip("/"))
    if head.rstrip("/").endswith(norm_suffix):
        return base
    joined = f"{head.rstrip('/')}/{norm_suffix}"
    return f"{joined}{tail}"


def raise_for_provider(resp: httpx.Response, action: str) -> None:
    """Surface a provider error with a trimmed body for diagnostics."""
    if resp.status_code < 300:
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
    body: object = None,
    follow_redirects: bool = False,
) -> httpx.Response:
    """Read the status or the result of an accepted task, through a short outage.

    The provider finishes and bills an accepted task whatever happens to one of
    these requests, so a dropped connection or a 502 must not abandon it. The
    last try reports its failure like a single request would. ``body`` is for the
    vendors whose status check is a POST.
    """
    attempt = 1
    while True:
        last = attempt == MAX_GET_ATTEMPTS
        try:
            if body is None:
                options = {"follow_redirects": True} if follow_redirects else {}
                resp = await client.get(url, headers=headers, **options)
            else:
                resp = await client.post(url, headers=headers, json=body)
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


def json_object(resp: httpx.Response, action: str) -> dict:
    """The answer as an object. A proxy's HTML page is an error, not a crash."""
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise GenerationProviderError(f"{action} returned a malformed response.")
    return body


@contextmanager
def provider_errors(action: str, timeout: int) -> Iterator[None]:
    """Report a failed request as a provider error that names the limit it hit."""
    try:
        yield
    except httpx.TimeoutException as exc:
        raise GenerationProviderError(
            f"{action} timed out after {timeout} s. If this provider needs longer, raise "
            "the wait in Settings > Model configuration."
        ) from exc
    except httpx.HTTPError as exc:
        raise GenerationProviderError(f"{action} request error: {exc}") from exc


@dataclass(frozen=True)
class MediaSource:
    """One finished picture or clip: inline base64, or where to download it."""

    url: str = ""
    data: str = ""
    content_type: str = ""

    @classmethod
    def from_uri(cls, uri: str) -> MediaSource:
        """Accept a link or a ``data:`` URI."""
        if not uri.startswith("data:"):
            return cls(url=uri)
        header, _, encoded = uri.partition(",")
        if not encoded:
            raise GenerationProviderError("Malformed media data URI.")
        return cls(data=encoded, content_type=header[5:].split(";", 1)[0].strip())


_SIGNATURES = (
    (0, b"\x89PNG\r\n", "image/png"),
    (0, b"\xff\xd8\xff", "image/jpeg"),
    (0, b"GIF8", "image/gif"),
    (8, b"WEBP", "image/webp"),
    (8, b"avif", "image/avif"),
    (4, b"ftyp", "video/mp4"),
    (0, b"\x1aE\xdf\xa3", "video/webm"),
)
_FALLBACK_TYPES = {"image": "image/png", "video": "video/mp4"}


def media_type(content: bytes, declared: str, kind: str, action: str) -> str:
    """The real type of *content*, which has to be an ``image`` or a ``video``.

    The bytes win over the label: several vendors call a JPEG a PNG, and a
    storage host can answer 200 with an error page.
    """
    if not content:
        raise GenerationProviderError(f"{action} returned empty data.")
    declared = declared.partition(";")[0].strip().lower()
    found = next(
        (name for at, mark, name in _SIGNATURES if content[at : at + len(mark)] == mark), ""
    )
    if found.startswith(f"{kind}/"):
        return found
    if declared.startswith(f"{kind}/"):
        return declared
    if declared in {"", "application/octet-stream", "binary/octet-stream"} and not found:
        if content.lstrip()[:1] not in (b"<", b"{"):
            return _FALLBACK_TYPES[kind]
    raise GenerationProviderError(f"{action} returned non-{kind} data.")


def own_headers(url: str, base_url: str, headers: dict[str, str]) -> dict[str, str] | None:
    """*headers* for a file on the vendor's own API, nothing for one stored elsewhere.

    Finished files usually sit in public storage behind a signed link. The key
    goes back to the service it belongs to and nowhere else.
    """
    link, base = urlsplit(url), urlsplit(base_url)
    return headers if (link.scheme, link.netloc) == (base.scheme, base.netloc) else None


async def fetch_media(
    client: httpx.AsyncClient,
    source: MediaSource,
    kind: str,
    action: str,
    *,
    delay: float,
    headers: dict[str, str] | None = None,
) -> tuple[bytes, str]:
    """The bytes and type of one result. See :func:`own_headers` for ``headers``."""
    if source.data:
        content = decode_base64_media(source.data, action)
        return content, media_type(content, source.content_type, kind, action)
    if not source.url:
        raise GenerationProviderError(f"{action} had neither data nor a link.")
    resp = await get_with_retries(
        client,
        source.url,
        f"{action} download",
        delay=delay,
        headers=headers,
        # httpx drops only ``Authorization`` when a redirect leaves the host.
        follow_redirects=not headers or set(headers) == {"Authorization"},
    )
    declared = source.content_type or resp.headers.get("content-type") or ""
    return resp.content, media_type(resp.content, declared, kind, f"{action} download")


__all__ = [
    "AUTH_BEARER",
    "AUTH_API_KEY_HEADER",
    "AUTH_GOOGLE",
    "AUTH_TOKEN",
    "MAX_GET_ATTEMPTS",
    "GenerationProviderError",
    "MediaSource",
    "build_auth_headers",
    "decode_base64_media",
    "fetch_media",
    "get_with_retries",
    "join_api_path",
    "json_object",
    "media_type",
    "own_headers",
    "provider_errors",
    "raise_for_provider",
]

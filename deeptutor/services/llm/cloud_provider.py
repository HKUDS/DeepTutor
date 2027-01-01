"""Model discovery for hosted OpenAI-compatible and Anthropic endpoints.

Chat traffic goes through :mod:`deeptutor.services.llm.factory` and the
``provider_core`` classes; this module only lists what an endpoint serves.
``complete`` / ``stream`` remain as deprecated shims for out-of-tree callers.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
import logging
import threading
from typing import Any
import warnings

import aiohttp

from deeptutor.services.config import load_system_settings

from .minimax_models import prioritize_model_names
from .model_listing import plan_listing, read_listing

logger = logging.getLogger(__name__)

# Thread-safe lock for SSL-warning state
_ssl_warning_lock = threading.Lock()
# Use lowercase to avoid constant redefinition warning
_ssl_warning_logged = False


def _get_aiohttp_connector() -> aiohttp.TCPConnector | None:
    """
    Build an optional aiohttp connector with SSL verification disabled.

    Returns:
        A TCPConnector with SSL verification disabled when DISABLE_SSL_VERIFY
        is truthy; otherwise None to use aiohttp defaults.
    """
    global _ssl_warning_logged

    # Thread-safe check and one-time warning emission
    disable_flag = bool(load_system_settings()["disable_ssl_verify"])
    if not disable_flag:
        return None

    # Emit warning once across threads
    with _ssl_warning_lock:
        if not _ssl_warning_logged:
            logger.warning(
                "SSL verification is disabled via DISABLE_SSL_VERIFY. This is unsafe and must "
                "not be used in production environments."
            )
            _ssl_warning_logged = True
    return aiohttp.TCPConnector(ssl=False)


async def fetch_models(
    base_url: str,
    api_key: str | None = None,
    binding: str = "openai",
    api_format: str = "auto",
) -> list[str]:
    """
    Fetch available models from cloud provider.

    Args:
        base_url: API endpoint URL
        api_key: API key
        binding: Provider type (openai, anthropic)
        api_format: The profile's API format; decides the auth header style

    Returns:
        List of available model names
    """
    binding = binding.lower()
    listing = plan_listing(binding, base_url.rstrip("/"), api_format=api_format)
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=30),
        connector=_get_aiohttp_connector(),
        trust_env=True,
    ) as session:
        found = await read_listing(session, listing, api_key)
    if found.status != "connected":
        logger.error("Could not list models from %s: %s", base_url, found.status)
    return prioritize_model_names(list(dict.fromkeys(row["id"] for row in found.rows)), binding)


def _warn_deprecated(name: str) -> None:
    warnings.warn(
        f"deeptutor.services.llm.cloud_provider.{name} is deprecated; "
        "use deeptutor.services.llm.complete / stream",
        DeprecationWarning,
        stacklevel=3,
    )


async def complete(prompt: str, **kwargs: Any) -> str:
    """Deprecated: forwards to :func:`deeptutor.services.llm.factory.complete`."""
    _warn_deprecated("complete")
    from . import factory

    return await factory.complete(prompt, **kwargs)


async def stream(prompt: str, **kwargs: Any) -> AsyncGenerator[str, None]:
    """Deprecated: forwards to :func:`deeptutor.services.llm.factory.stream`."""
    _warn_deprecated("stream")
    from . import factory

    async for chunk in factory.stream(prompt, **kwargs):
        yield chunk


__all__ = [
    "complete",
    "stream",
    "fetch_models",
]

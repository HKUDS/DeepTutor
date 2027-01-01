"""Runtime policy for provider stream liveness and HTTP timeouts."""

from __future__ import annotations

import httpx

from deeptutor.services.config.runtime_settings import get_runtime_settings_service


def get_stream_idle_timeout_seconds() -> int:
    """Read the effective, normalized timeout for the next provider call."""
    return get_runtime_settings_service().load_system()["llm_stream_idle_timeout_seconds"]


def get_http_timeout() -> httpx.Timeout:
    """The four limits of one provider HTTP request, read when the request is built.

    ``read`` is the stream idle timeout; the others bound opening the
    connection, sending the request and waiting for a free pooled connection.
    """
    system = get_runtime_settings_service().load_system()
    return httpx.Timeout(
        float(system["llm_connect_timeout_seconds"]),
        read=float(system["llm_stream_idle_timeout_seconds"]),
        write=float(system["llm_write_timeout_seconds"]),
        pool=float(system["llm_pool_timeout_seconds"]),
    )

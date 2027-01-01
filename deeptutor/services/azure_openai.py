"""Addresses on an Azure OpenAI resource, shared by the media and speech adapters."""

from __future__ import annotations

from urllib.parse import quote, urlsplit


def azure_openai_url(
    base_url: str, path: str, *, deployment: str, api_version: str | None = None
) -> str:
    """The address that serves *path* for the user's own *deployment*.

    ``.../openai/v1`` takes the deployment in the body. A bare resource address
    with an API version, or an address that already names a deployment, uses the
    older route that carries it in the path. A full endpoint is kept as it is.
    """
    head, _, query = base_url.strip().partition("?")
    head = head.rstrip("/")
    if urlsplit(head).path in {"", "/openai"}:
        head = head.removesuffix("/openai") + "/openai"
        head += f"/deployments/{quote(deployment, safe='')}" if api_version else "/v1"
    if not head.endswith(f"/{path}"):
        head = f"{head}/{path}"
    if api_version and "/deployments/" in head and "api-version=" not in query:
        query = f"{query}&" if query else ""
        query += f"api-version={api_version}"
    return f"{head}?{query}" if query else head


__all__ = ["azure_openai_url"]

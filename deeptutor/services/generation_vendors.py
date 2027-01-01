"""What one vendor's image and video APIs have in common.

Everything specific to pictures or clips stays in the adapters. This module only
holds the replies both of them have to read the same way.
"""

from __future__ import annotations

from typing import Any

from deeptutor.services.generation_http import (
    GenerationProviderError,
    MediaSource,
    join_api_path,
)

# ── Aliyun DashScope ──────────────────────────────────────────────────────────


def raise_for_dashscope(body: Any, action: str) -> None:
    """DashScope can refuse a request inside an HTTP 200."""
    if not isinstance(body, dict):
        raise GenerationProviderError(f"{action} returned a malformed response.")
    if body.get("code") not in (None, "", 0, "0") or body.get("success") is False:
        raise GenerationProviderError(
            f"{action} failed ({body.get('code') or 'unknown'}): "
            f"{body.get('message') or 'no detail provided'}"
        )


# ── MiniMax ───────────────────────────────────────────────────────────────────


def raise_for_minimax(body: Any, action: str) -> None:
    """MiniMax reports refusals in ``base_resp``, inside an HTTP 200."""
    status = body.get("base_resp") if isinstance(body, dict) else None
    if isinstance(status, dict) and status.get("status_code") not in (None, 0):
        raise GenerationProviderError(
            f"{action} failed ({status['status_code']}): "
            f"{status.get('status_msg') or 'no detail provided'}"
        )


# ── Google Gemini (Interactions API) ──────────────────────────────────────────

GEMINI_HEADERS = {"Api-Revision": "2026-05-20"}


def gemini_url(base_url: str, path: str) -> str:
    """A native route, also when the address on file is the OpenAI-compatible one."""
    return join_api_path(base_url.rstrip("/").removesuffix("/openai"), path, submit="interactions")


def gemini_media(body: Any, kind: str) -> list[MediaSource]:
    """The ``image`` or ``video`` parts of one interaction, or why there are none."""
    steps = body.get("steps") if isinstance(body, dict) else None
    found: list[MediaSource] = []
    said: list[str] = []
    for step in steps or []:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        for part in step.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == kind and (part.get("data") or part.get("uri")):
                found.append(
                    MediaSource(
                        data=str(part.get("data") or ""),
                        url=str(part.get("uri") or ""),
                        content_type=str(part.get("mime_type") or ""),
                    )
                )
            elif part.get("type") == "text" and part.get("text"):
                said.append(str(part["text"]))
    if not found:
        status = body.get("status") if isinstance(body, dict) else ""
        reason = " ".join(said)[:300] or f"status: {status or 'unknown'}"
        raise GenerationProviderError(f"Gemini returned no {kind} ({reason}).")
    return found


__all__ = [
    "GEMINI_HEADERS",
    "gemini_media",
    "gemini_url",
    "raise_for_dashscope",
    "raise_for_minimax",
]

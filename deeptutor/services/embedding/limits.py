"""How much fits into one embedding request.

Vendors cap a request by items, by tokens in total and by pictures or clips, and
the caps differ between models of the same vendor. A batch is closed as soon as
the next item would break any of them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
import math
from typing import Any

from deeptutor.services.config.provider_runtime import EMBEDDING_PROVIDERS


@dataclass(frozen=True)
class RequestLimits:
    """Caps on one request. Zero means the vendor names none."""

    items: int
    tokens: int = 0
    images: int = 0
    videos: int = 0


_UNLISTED_PROVIDER_ITEMS = 256
_OPENAI_TOKENS = 300_000

#: Where a model accepts less than its provider's entry in ``EMBEDDING_PROVIDERS``.
_MODEL_LIMITS: dict[tuple[str, str], RequestLimits] = {
    ("aliyun", "text-embedding-v4"): RequestLimits(10),
    ("aliyun", "text-embedding-v3"): RequestLimits(10),
    ("aliyun", "qwen3-vl-embedding"): RequestLimits(20, images=10, videos=1),
    ("aliyun", "multimodal-embedding-v1"): RequestLimits(20, images=1, videos=1),
    # One text, one picture and one clip at most, so nothing can be paired up.
    ("aliyun", "qwen2.5-vl-embedding"): RequestLimits(1),
    ("qianfan", "tao-8k"): RequestLimits(1),
}


def request_limits(binding: str | None, model: str | None) -> RequestLimits:
    """The caps for one request to *model*."""
    known = _MODEL_LIMITS.get((binding or "", (model or "").strip().lower()))
    if known:
        return known
    spec = EMBEDDING_PROVIDERS.get(binding or "")
    limits = RequestLimits(spec.max_batch_items if spec else _UNLISTED_PROVIDER_ITEMS)
    if binding in {"openai", "azure_openai"}:
        limits = replace(limits, tokens=_OPENAI_TOKENS)
    return limits


def _tokens(text: str) -> int:
    """A quick count that errs high: about 4 letters or 1 Chinese character a token."""
    plain = sum(character.isascii() for character in text)
    return math.ceil(plain / 3 + (len(text) - plain) * 1.5)


def split_batches(
    items: Sequence[str | dict[str, Any]], limits: RequestLimits, batch_size: int
) -> list[tuple[int, int]]:
    """Cut *items* into ``(start, end)`` ranges that each fit one request."""
    most = max(1, min(batch_size, limits.items))
    batches: list[tuple[int, int]] = []
    start = tokens = images = videos = 0
    for index, item in enumerate(items):
        parts = item if isinstance(item, dict) else {"text": item}
        cost = _tokens(str(parts.get("text") or "")) if limits.tokens else 0
        image, video = int("image" in parts), int("video" in parts)
        full = (
            index - start >= most
            or (limits.tokens and tokens + cost > limits.tokens)
            or (limits.images and images + image > limits.images)
            or (limits.videos and videos + video > limits.videos)
        )
        if full and index > start:
            batches.append((start, index))
            start, tokens, images, videos = index, 0, 0, 0
        tokens, images, videos = tokens + cost, images + image, videos + video
    if len(items) > start:
        batches.append((start, len(items)))
    return batches


__all__ = ["RequestLimits", "request_limits", "split_batches"]

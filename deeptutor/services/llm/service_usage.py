"""Meter for calls that are paid for without being model calls.

The usage ledger used to be written only at the model transport, so the
embeddings, web searches, generated images and speech an account paid for never
appeared in it. :class:`ServiceMeasurement` lets each of those adapters count
its calls in the same ledger: which service ran, through which provider, how it
is paid for, what the API reported using and how long it took. As with model
calls, only identifiers and numbers are kept, never a prompt, a key or a reply.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any
import uuid

from .usage_frame import usage_breakdown, usage_mapping

# The kinds of call the adapters count, in the order the Usage page lists them.
SERVICES = (
    "embedding",
    "web_search",
    "imagegen",
    "videogen",
    "tts",
    "stt",
    "moderation",
    "vector_store",
)

# How a call is paid for: billed to an API key, included in a subscription,
# run on this machine, or free of charge.
BILLING_ROUTES = ("api", "subscription", "local", "free")

# What an adapter may count besides its calls.
TOKENS, ITEMS, IMAGES, VIDEOS, CHARACTERS, BYTES = (
    "tokens",
    "items",
    "images",
    "videos",
    "characters",
    "bytes",
)

_logger = logging.getLogger(__name__)


def billing_route(spec: Any, base_url: str = "") -> str:
    """How calls to the provider behind *spec* are paid for; ``""`` if unknown.

    The answer comes off the provider's registry entry: local servers and
    endpoints on this machine cost nothing per call, a sign-in is paid for by
    subscription, and a provider that takes no key is free to call.
    """
    from deeptutor.services.config.provider_runtime import _is_local_base_url

    if (spec is not None and getattr(spec, "is_local", False)) or _is_local_base_url(base_url):
        return "local"
    if spec is None:
        return ""
    if getattr(spec, "is_oauth", False):
        return "subscription"
    return "free" if getattr(spec, "requires_api_key", True) is False else "api"


def reported_tokens(usage: Any) -> int:
    """Tokens an API says a call used, or ``0`` when it reported none.

    Each vendor reports in its own field names. Only a count the API itself
    returned counts; nothing is estimated here.
    """
    frame = usage_mapping(usage)
    if counts := usage_breakdown(frame):
        return _count(counts.get("prompt_tokens")) or _count(counts.get("total_tokens"))
    for key in ("promptTokenCount", "prompt_eval_count"):  # Gemini, Ollama
        if count := _count(frame.get(key)):
            return count
    billed = frame.get("billed_units")  # Cohere: {"input_tokens": {"value": 6.0}}
    if isinstance(billed, dict):
        value = billed.get("input_tokens")
        return _count(value.get("value") if isinstance(value, dict) else value)
    return 0


def _count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value) if math.isfinite(value) and value > 0 else 0


class ServiceMeasurement:
    """One call to a service that is paid for without being a model call.

    ``billing`` states the route outright. Left empty, it is read off ``spec``,
    the provider's registry entry, and ``base_url``, the endpoint called.
    """

    def __init__(
        self,
        service: str,
        *,
        provider: str = "",
        model: str = "",
        billing: str = "",
        spec: Any = None,
        base_url: str = "",
    ) -> None:
        if service not in SERVICES:
            raise ValueError(f"Unknown metered service {service!r}. Known: {', '.join(SERVICES)}")
        self.service = service
        self.provider, self.model = provider, model
        self.billing = billing or billing_route(spec, base_url)
        self.call_id = uuid.uuid4().hex
        self.started_at = time.time()
        self.started = time.perf_counter()
        # Whose call this is gets read before any await: the owner can change across one.
        from .metrics import current_usage
        from .usage_ledger import ledger_path

        self.collector = current_usage.get()
        self.ledger = None
        try:
            self.ledger = ledger_path()
        except Exception:
            _logger.exception("Unable to resolve usage ledger")
        self.finished = False

    def finish(
        self,
        *,
        status: str = "completed",
        units: dict[str, Any] | None = None,
        model: str = "",
    ) -> None:
        """Write the call once. ``status`` is completed, failed or interrupted.

        ``units`` names what the call used, such as ``{"tokens": 510}``; a count
        the API did not report, or reported as zero, is left out. ``model``
        names the model when only the reply says which one answered.
        """
        if self.finished:
            return
        self.finished = True
        if model:
            self.model = model
        if self.ledger is None:
            return
        owner = self.collector
        from .usage_ledger import record_service_call

        try:
            record_service_call(
                self.ledger,
                self.service,
                {
                    "call_id": self.call_id,
                    "provider": self.provider,
                    "model": self.model,
                    "billing": self.billing,
                    "status": status,
                    "duration_seconds": time.perf_counter() - self.started,
                    "units": {
                        key: int(value) if int(value) == value else value
                        for key, value in (units or {}).items()
                        if _count(value)
                    },
                },
                started_at=self.started_at,
                session_id=owner.session_id if owner else "",
                turn_id=owner.turn_id if owner else "",
                source=owner.source if owner else "",
            )
        except Exception:
            _logger.exception("Unable to persist service usage")


__all__ = [
    "BILLING_ROUTES",
    "BYTES",
    "CHARACTERS",
    "IMAGES",
    "ITEMS",
    "SERVICES",
    "ServiceMeasurement",
    "TOKENS",
    "VIDEOS",
    "billing_route",
    "reported_tokens",
]

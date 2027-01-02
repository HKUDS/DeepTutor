"""Filter the CodeBuddy catalog down to models the account can actually call.

The cached product config is a *product* catalog, not an account catalog: it
lists every model the product knows about. Picking a model the account cannot
use fails at request time with ``11102 service info not found``. There is no
public "list my models" route, so the only reliable check is a real request.

This module probes each candidate once with a one-token streaming request and
keeps only models that answer. It is deliberately conservative: a network
outage, an expired token, a rate limit or a 5xx is *not* evidence that a model
is missing, so those preserve the previous verdict instead of hiding anything.

No Agent SDK and no CLI subprocess are required; ``httpx`` is already a
project dependency (see ``probe_account`` in ``codebuddy_credentials``).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
import time
from typing import Any, Iterable

from deeptutor.services.codebuddy_credentials import (
    CodeBuddyCredentials,
    cached_model_catalog,
    load_credentials,
)

NOT_PROVISIONED = "11102"
REASONING_PARAMS = "11150"

OK_TTL_SECONDS = 6 * 3600
MISSING_TTL_SECONDS = 7 * 24 * 3600
TRANSIENT_TTL_SECONDS = 3600
CACHE_TTL_SECONDS = 6 * 3600

DEFAULT_CONCURRENCY = 6
DEFAULT_TIMEOUT = 6.0
DEFAULT_BUDGET = 20.0

AVAILABLE = "available"
MISSING = "not-provisioned"
NEEDS_REASONING = "needs-reasoning"
TRANSIENT = "transient"
INCONCLUSIVE = "inconclusive"

_ENV_SWITCH = "DEEPTUTOR_CODEBUDDY_PROBE_MODELS"

# Keyed by (user id, candidate tuple). Only conclusive results are cached.
_CACHE: dict[tuple[str, tuple[str, ...]], tuple[float, list[str]]] = {}


@dataclass(frozen=True)
class Verdict:
    status: str
    business_code: str | None = None
    at: float = 0.0

    @property
    def ttl(self) -> float:
        if self.status == AVAILABLE:
            return OK_TTL_SECONDS
        if self.status == MISSING:
            return MISSING_TTL_SECONDS
        return TRANSIENT_TTL_SECONDS

    def expired(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) - self.at >= self.ttl


def business_code(body: str) -> str | None:
    """Extract the cloud business code from a JSON or SSE error body."""
    for line in body.splitlines():
        text = line.strip()
        if text.startswith("data:"):
            text = text[5:].strip()
        if not text or text == "[DONE]":
            continue
        try:
            payload = json.loads(text)
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        for container in (payload, payload.get("error")):
            if not isinstance(container, dict):
                continue
            for key in ("businessCode", "code", "errorCode"):
                value = container.get(key)
                if isinstance(value, (str, int)) and str(value):
                    return str(value)
    return None


def classify(status_code: int | None, body: str = "") -> tuple[str, str | None]:
    """Classify one probe. Pure, so tests never need a network."""
    code = business_code(body)
    if code == NOT_PROVISIONED:
        return MISSING, code
    if code == REASONING_PARAMS:
        return NEEDS_REASONING, code
    if status_code is None:
        return INCONCLUSIVE, code
    if 200 <= status_code < 300 and code is None:
        return AVAILABLE, code
    if status_code in (401, 403, 408, 429) or status_code >= 500:
        return INCONCLUSIVE, code
    if code is None:
        # An unrecognised 4xx says nothing about whether the model exists.
        return INCONCLUSIVE, None
    return TRANSIENT, code


def select_available(
    candidates: Iterable[str],
    verdicts: dict[str, Verdict],
    previous: Iterable[str] | None = None,
) -> list[str]:
    """Keep usable models; keep uncertain ones only when visible before."""
    prior = set(previous or ())
    result: list[str] = []
    for model in candidates:
        verdict = verdicts.get(model)
        if verdict is None:
            if model in prior:
                result.append(model)
            continue
        if verdict.status == AVAILABLE:
            result.append(model)
        elif verdict.status in (INCONCLUSIVE, TRANSIENT, NEEDS_REASONING) and model in prior:
            result.append(model)
    return result


async def _probe_one(
    client: Any,
    url: str,
    headers: dict[str, str],
    model: str,
    reasoning_effort: str | None = None,
) -> tuple[str, str | None]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 1,
        "stream": True,
    }
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    response = await client.post(url, headers=headers, json=payload)
    return classify(response.status_code, response.text[:2000])


async def probe_models(
    credentials: CodeBuddyCredentials,
    candidates: list[str],
    *,
    concurrency: int = DEFAULT_CONCURRENCY,
    timeout: float = DEFAULT_TIMEOUT,
    budget: float = DEFAULT_BUDGET,
    client: Any | None = None,
) -> dict[str, Verdict]:
    """Probe every candidate, bounded by ``budget`` seconds in total."""
    import httpx

    url = f"{credentials.api_base.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {credentials.access_token}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if credentials.user_id:
        headers["X-User-Id"] = credentials.user_id

    async def run(active_client: Any) -> dict[str, Verdict]:
        semaphore = asyncio.Semaphore(max(1, concurrency))
        now = time.time()

        async def one(model: str) -> tuple[str, Verdict]:
            async with semaphore:
                try:
                    status, code = await _probe_one(active_client, url, headers, model)
                    if status == NEEDS_REASONING:
                        # Reasoning models reject a bare request but work with
                        # an explicit effort. They are not missing models.
                        retry, retry_code = await _probe_one(
                            active_client, url, headers, model, reasoning_effort="medium"
                        )
                        if retry == AVAILABLE:
                            status, code = retry, retry_code
                    return model, Verdict(status, code, now)
                except Exception:  # noqa: BLE001 - network/auth noise is inconclusive
                    return model, Verdict(INCONCLUSIVE, at=now)

        tasks = [asyncio.create_task(one(model)) for model in candidates]
        done, pending = await asyncio.wait(tasks, timeout=budget)
        for task in pending:
            task.cancel()
        return dict(task.result() for task in done if not task.cancelled() and not task.exception())

    if client is not None:
        return await run(client)
    async with httpx.AsyncClient(timeout=timeout) as owned:
        return await run(owned)


async def available_codebuddy_models(
    api_key: str | None = None,
    candidates: list[str] | None = None,
    *,
    ask: bool = True,
) -> list[str] | None:
    """Return the usable subset, or ``None`` when the verdict is not reliable.

    Finding out sends one small chat request per model. With ``ask`` off only
    an earlier verdict is used, and nothing is sent.

    ``None`` tells the caller to keep the catalog unchanged. That happens when
    nobody is signed in, the switch is off, or every probe was inconclusive
    (offline launch, expired token, cloud incident).
    """
    if os.environ.get(_ENV_SWITCH, "1").strip().lower() in {"0", "false", "no", "off"}:
        return None
    credentials = load_credentials()
    if credentials is None or not credentials.access_token:
        return None

    pool = list(candidates) if candidates is not None else cached_model_catalog()
    if not pool:
        return None

    uid = credentials.user_id or credentials.domain or "default"
    key = (uid, tuple(pool))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL_SECONDS:
        return list(hit[1])
    if not ask:
        return None

    verdicts = await probe_models(credentials, pool)
    if not verdicts or all(v.status == INCONCLUSIVE for v in verdicts.values()):
        return None

    result = select_available(pool, verdicts, previous=pool)
    _CACHE[key] = (time.time(), result)
    return result


__all__ = [
    "AVAILABLE",
    "INCONCLUSIVE",
    "MISSING",
    "NEEDS_REASONING",
    "TRANSIENT",
    "Verdict",
    "available_codebuddy_models",
    "business_code",
    "classify",
    "probe_models",
    "select_available",
]

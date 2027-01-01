"""Regression: 429 key rotation must not re-pick the key that just failed."""

from __future__ import annotations

import pytest

from deeptutor.runtime.agentic.client import _KeyRotatingCompletions
from deeptutor.services.keypool import KeyPool
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider


def test_next_prefers_non_excluded_keys() -> None:
    pool = KeyPool(["key-a", "key-b"])
    assert pool.next() == "key-a"
    # A concurrent caller advances the cursor back around to key-a.
    pool.next()
    assert pool.next(exclude={"key-a"}) == "key-b"


def test_next_falls_back_when_all_keys_excluded() -> None:
    pool = KeyPool(["only-key"])
    assert pool.next(exclude={"only-key"}) == "only-key"


@pytest.mark.asyncio
async def test_openai_compat_rotation_skips_failed_key() -> None:
    pool = KeyPool(["key-a", "key-b"])
    calls: list[str] = []

    async def fake_create(**kwargs):
        calls.append(kwargs["extra_headers"]["Authorization"])
        if len(calls) == 1:
            # A concurrent request takes the other key, wrapping the cursor
            # back to the key this request is about to abandon.
            pool.next()
            err = Exception("429 too many requests")
            err.status_code = 429  # type: ignore[attr-defined]
            raise err
        return "ok"

    provider = OpenAICompatProvider.__new__(OpenAICompatProvider)
    provider._key_pool = pool
    result = await provider._create_with_key_rotation(fake_create, {})

    assert result == "ok"
    assert len(calls) == 2
    assert calls[0] != calls[1], f"429 rotation re-tried {calls[0]}"


@pytest.mark.asyncio
async def test_key_rotating_completions_skips_failed_key() -> None:
    pool = KeyPool(["key-a", "key-b"])
    calls: list[str] = []

    class _Client:
        def __init__(self, tag: str) -> None:
            self.tag = tag
            self.chat = type("C", (), {"completions": type("P", (), {"create": self._create})()})()

        async def _create(self, **kwargs):
            calls.append(self.tag)
            if len(calls) == 1:
                pool.next()  # concurrent request advances the round-robin cursor
                err = Exception("rate limited")
                err.status_code = 429  # type: ignore[attr-defined]
                raise err
            return "ok"

    clients = {"key-a": _Client("key-a"), "key-b": _Client("key-b")}
    completions = _KeyRotatingCompletions(pool, clients)
    result = await completions.create(model="m", messages=[])

    assert result == "ok"
    assert len(calls) == 2
    assert calls[0] != calls[1], f"429 rotation re-tried {calls[0]}"

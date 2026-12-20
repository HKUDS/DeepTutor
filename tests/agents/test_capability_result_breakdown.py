"""Contract tests for the capability result envelope's stage-attributed costs.

``emit_capability_result`` must keep attaching the legacy ``cost_summary``
and, in the same envelope, expose the same tracker's per-stage rows as a
sibling ``cost_breakdown`` key. A tracker with no recorded calls must leave
the payload untouched.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from deeptutor.agents._shared.capability_result import emit_capability_result
from deeptutor.runtime.agentic.usage import UsageTracker, record_streamed_usage


class _ResultStream:
    def __init__(self) -> None:
        self.emitted: list[tuple[dict, str]] = []

    async def result(self, payload: dict, *, source: str = "") -> None:
        self.emitted.append((payload, source))


def _frame(prompt: int, completion: int) -> SimpleNamespace:
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
    )


@pytest.mark.asyncio
async def test_envelope_exposes_cost_breakdown_next_to_cost_summary() -> None:
    stream = _ResultStream()
    usage = UsageTracker(model="gpt-test")
    record_streamed_usage(usage, _frame(100, 20), agent_name="chat", stage="exploring")
    record_streamed_usage(usage, _frame(50, 10), agent_name="chat", stage="responding")

    payload: dict = {"response": "ok"}
    await emit_capability_result(stream, payload, source="chat", usage=usage)

    emitted, source = stream.emitted[0]
    assert source == "chat"
    meta = emitted["metadata"]
    assert "cost_summary" in meta
    rows = meta["cost_breakdown"]
    assert {(row["stage"], row["total_tokens"]) for row in rows} == {
        ("exploring", 120),
        ("responding", 60),
    }
    # The breakdown rows are the same objects the summary carries.
    assert meta["cost_summary"]["breakdown"] == rows


@pytest.mark.asyncio
async def test_envelope_leaves_payload_alone_without_usage() -> None:
    stream = _ResultStream()
    payload: dict = {"response": "ok", "metadata": {"keep": "me"}}

    await emit_capability_result(stream, payload, source="chat", usage=None)
    await emit_capability_result(
        stream, {"response": "empty"}, source="chat", usage=UsageTracker()
    )

    assert stream.emitted[0][0]["metadata"] == {"keep": "me"}
    assert "metadata" not in stream.emitted[1][0]

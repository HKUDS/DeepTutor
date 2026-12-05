"""Images dropped by the per-round cap must be announced to the model.

#3188: a dispatch round attaches at most two private images. Past that, a
tool's images were dropped without a word, so the model answered as if it
had seen pages it never received.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from deeptutor.core.context import UnifiedContext
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls
from deeptutor.runtime.stream_bus import StreamBus


def _two_images(tag: str) -> dict[str, Any]:
    return {
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{tag}1"}},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{tag}2"}},
        ],
    }


class _PageReader:
    async def execute(self, name: str, **kwargs: Any) -> ToolResult:
        tag = kwargs["pages"]
        return ToolResult(content=f"pages {tag}", model_message=_two_images(tag))


@pytest.mark.asyncio
async def test_over_cap_images_are_announced_not_dropped_silently() -> None:
    bus = StreamBus()
    outcome = await dispatch_tool_calls(
        tool_calls=[
            {"id": f"c{i}", "name": "read_pages", "arguments": json.dumps({"pages": tag})}
            for i, tag in enumerate(("A", "B"))
        ],
        context=UnifiedContext(session_id="s1", user_message="read both"),
        stream=bus,
        source="chat",
        stage="responding",
        iteration_index=0,
        registry=_PageReader(),
    )
    await bus.close()

    first, second = (str(message["content"]) for message in outcome.tool_messages)
    assert first == "pages A"
    assert second.startswith("pages B\n")
    assert "2 image(s) from this result were not attached" in second
    assert [message["_after_tool_call_id"] for message in outcome.model_messages] == ["c0"]

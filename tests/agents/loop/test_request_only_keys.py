"""Internal message markers stay out of the request sent to the provider."""

from types import SimpleNamespace

from deeptutor.agents.loop.agent_loop import AgentLoop


def _loop() -> AgentLoop:
    # No ``project_model_request``: the loop itself must strip the markers,
    # whichever capability added them.
    loop = AgentLoop.__new__(AgentLoop)
    loop.pipeline = SimpleNamespace()
    loop._transient_model_messages = []
    return loop


def test_request_only_markers_are_not_sent():
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "snapshot", "_context_snapshot": "workspace"},
        {"role": "user", "content": "packet", "_lesson_packet": True},
    ]
    pages = [
        {"role": "user", "content": [{"type": "text", "text": "pages"}], "_lesson_pages": True}
    ]

    request, wire = _loop()._project_request(messages, pages)

    assert [m["content"] for m in wire][-1] == pages[0]["content"]
    assert all(not key.startswith("_") for message in wire for key in message)
    # The canonical messages keep their markers; only the wire copy drops them.
    assert request[-1]["_lesson_pages"] is True
    assert messages[1]["_context_snapshot"] == "workspace"

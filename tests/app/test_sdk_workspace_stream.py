from contextlib import aclosing

import pytest

from deeptutor.app.container import ApplicationContainer
from deeptutor.app.facade import DeepTutorApp
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.path_service import PathService
from deeptutor.services.workspace import get_content_workspace_service
from deeptutor.services.workspace.context import current_workspace_id, workspace_context


@pytest.mark.asyncio
async def test_stream_and_regeneration_preserve_consumer_scope(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    PathService.reset_instance()
    container = ApplicationContainer.build()
    monkeypatch.setattr("deeptutor.app.facade.get_application_container", lambda: container)

    async def answer(context):
        yield StreamEvent(StreamEventType.CONTENT, content="Answer")
        yield StreamEvent(StreamEventType.DONE)

    monkeypatch.setattr(container.turn_engine, "execute", answer)
    sdk = DeepTutorApp()
    workspaces = get_content_workspace_service()
    workspace = workspaces.create_workspace("Course")["workspace_id"]
    consumer = workspaces.create_workspace("Practice")["workspace_id"]
    try:
        with workspace_context(workspace):
            session, turn = await sdk.start_turn({"content": "Practice"})
        with workspace_context(consumer):
            async with aclosing(sdk.stream_turn(turn["id"])) as stream:
                await anext(stream)
                assert current_workspace_id() == consumer
            assert current_workspace_id() == consumer
        events = [event async for event in sdk.stream_turn(turn["id"])]
        assert any(event["type"] == "done" for event in events)
        with workspace_context(workspace):
            _, regenerated = await sdk.regenerate_last_turn(session["id"])
        with workspace_context(consumer):
            events = [event async for event in sdk.stream_turn(regenerated["id"])]
            assert any(
                event["type"] == "content" and event["content"] == "Answer" for event in events
            )
            assert current_workspace_id() == consumer
    finally:
        await container.close()
        PathService.reset_instance()

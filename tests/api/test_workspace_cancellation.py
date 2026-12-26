"""A disconnected request must leave workspace operations running under their leases."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import HTTPException
import pytest

from deeptutor.api.routers import render_storage, workspace
from deeptutor.services import session
from deeptutor.services.workspace import WorkspaceError
from deeptutor.services.workspace.activity import data_activity
from tests.api.test_workspace_router import workspace_api as workspace_api


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["data", "migrate", "clean", "remove"])
async def test_cancelled_workspace_operation_keeps_ownership_until_failure(
    operation, workspace_api, monkeypatch
):
    _, service = workspace_api
    store = SimpleNamespace(list_nonterminal_turns=AsyncMock(return_value=[]))
    monkeypatch.setattr(session, "get_session_store", lambda: store)
    monkeypatch.setattr(render_storage, "get_content_workspace_service", lambda: service)
    request = SimpleNamespace(state=SimpleNamespace())
    payload = SimpleNamespace(fingerprint="a" * 64)

    def invoke():
        if operation == "data":
            return workspace._data_operation(lambda: None)
        if operation == "migrate":
            return workspace._migrate_workspaces("destination")
        action = (
            render_storage.clean_render_cache
            if operation == "clean"
            else render_storage.remove_chat_output_file
        )
        return action("workspace", "item", payload, request)

    loop = asyncio.get_running_loop()
    started = loop.create_future()
    result = loop.create_future()

    async def blocked_worker(*args):
        started.set_result(asyncio.current_task())
        return await result

    monkeypatch.setattr(asyncio, "to_thread", blocked_worker)
    errors = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _, context: errors.append(context))
    try:
        caller = asyncio.create_task(invoke())
        worker = await asyncio.wait_for(started, 2)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(caller, 2)
        assert not worker.done()
        if operation != "data":
            with pytest.raises(WorkspaceError, match="busy"), data_activity(exclusive=True):
                pytest.fail("released the lease before the worker finished")
        result.set_exception(OSError("late failure"))
        done, _ = await asyncio.wait({worker}, timeout=2)
        assert worker in done
        assert not errors
    finally:
        loop.set_exception_handler(previous)
        result.cancel()

    with data_activity(exclusive=True):
        pass
    monkeypatch.setattr(asyncio, "to_thread", AsyncMock(return_value={"ok": True}))
    assert await invoke() == {"ok": True}
    monkeypatch.setattr(asyncio, "to_thread", AsyncMock(side_effect=OSError("busy")))
    with pytest.raises(HTTPException) as error:
        await invoke()
    assert error.value.status_code == 409

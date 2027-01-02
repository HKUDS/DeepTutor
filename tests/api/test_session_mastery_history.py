import sys

import pytest

from deeptutor.api.routers import sessions


@pytest.mark.asyncio
async def test_disabled_mastery_keeps_history_without_loading_optional_module(monkeypatch):
    monkeypatch.setattr(sessions, "module_enabled", lambda _: False)
    monkeypatch.setitem(sys.modules, "deeptutor.learning.history", None)
    rows = [{"id": "session", "preferences": {"mastery_path_id": "topic"}}]
    assert await sessions.resolve_mastery_history(rows) is rows

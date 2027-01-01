"""Regression: generated session titles must not overwrite a manual rename."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import deeptutor.services.llm as llm_pkg
from deeptutor.services.session.turns.title_service import SessionTitleService


class _Store:
    def __init__(self, *, update_result: bool = True) -> None:
        self.session = {"session_id": "s1", "title": "New conversation"}
        self.messages = [
            {"role": "user", "content": "How to bake sourdough?"},
            {"role": "assistant", "content": "Use flour, water, salt and starter."},
        ]
        self.update_result = update_result

    async def get_session(self, session_id):
        return dict(self.session) if self.session is not None else None

    async def get_messages(self, session_id):
        return list(self.messages)

    async def update_session_title(self, session_id, title):
        if self.update_result is False:
            return False
        self.session["title"] = title
        return True


class _Service(SessionTitleService):
    def __init__(self, store: _Store) -> None:
        self.store = store
        self.published: list[dict] = []

    async def _publish_live_event(self, execution, event):
        self.published.append(event.to_dict())
        return event.to_dict()


@pytest.mark.asyncio
async def test_manual_rename_during_generation_wins(monkeypatch) -> None:
    store = _Store()
    service = _Service(store)

    async def fake_stream(*args, **kwargs):
        # User renames the session while the title LLM call is running.
        store.session["title"] = "My Manual Rename"
        yield "Sourdough Baking Guide"

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    await service._maybe_generate_session_title(
        execution=SimpleNamespace(), session_id="s1", ui_language="en"
    )

    assert store.session["title"] == "My Manual Rename"
    assert service.published == []


@pytest.mark.asyncio
async def test_failed_title_write_does_not_publish_session_meta(monkeypatch) -> None:
    store = _Store(update_result=False)
    service = _Service(store)

    async def fake_stream(*args, **kwargs):
        yield "Sourdough Baking Guide"

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    await service._maybe_generate_session_title(
        execution=SimpleNamespace(), session_id="s1", ui_language="en"
    )

    assert service.published == []


@pytest.mark.asyncio
async def test_placeholder_title_still_gets_generated_title(monkeypatch) -> None:
    store = _Store()
    service = _Service(store)

    async def fake_stream(*args, **kwargs):
        yield "Sourdough Baking Guide"

    monkeypatch.setattr(llm_pkg, "stream", fake_stream)
    await service._maybe_generate_session_title(
        execution=SimpleNamespace(), session_id="s1", ui_language="en"
    )

    assert store.session["title"] == "Sourdough Baking Guide"
    assert len(service.published) == 1


@pytest.mark.asyncio
async def test_sqlite_generated_title_requires_visible_placeholder(tmp_path) -> None:
    from deeptutor.services.session.sqlite_store import SQLiteSessionStore

    store = SQLiteSessionStore(tmp_path / "titles.db")
    await store.create_session(session_id="s1")
    assert await store.update_default_session_title("s1", "First")
    assert await store.update_session_title("s1", "Manual")
    assert not await store.update_default_session_title("s1", "Late")
    assert (await store.get_session("s1"))["title"] == "Manual"
    await store.create_session(session_id="s2")
    await store.soft_delete_session("s2")
    assert not await store.update_default_session_title("s2", "Late")

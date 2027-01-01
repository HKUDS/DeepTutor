from __future__ import annotations

import pytest

from deeptutor.book.inputs import _resolve_chat_selections
from deeptutor.book.models import ChatSelection


class _Store:
    async def get_messages(self, session_id: str):
        return [
            {
                "id": "pb0001",
                "role": "user",
                "content": "PocketBase question",
                "created_at": 1,
            },
            {
                "id": "pb0002",
                "role": "assistant",
                "content": "PocketBase answer",
                "created_at": 2,
            },
        ]


@pytest.mark.asyncio
async def test_chat_selection_accepts_pocketbase_string_ids(monkeypatch) -> None:
    monkeypatch.setattr("deeptutor.services.session.get_session_store", lambda: _Store())

    snapshots = await _resolve_chat_selections(
        [ChatSelection(session_id="s1", message_ids=["pb0002"])]
    )

    assert [snapshot.content for snapshot in snapshots] == ["PocketBase answer"]

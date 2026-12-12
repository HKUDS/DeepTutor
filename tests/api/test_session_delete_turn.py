from __future__ import annotations

import pytest

from deeptutor.api.routers import sessions as sessions_router


@pytest.mark.asyncio
async def test_delete_route_uses_active_store_and_accepts_pocketbase_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str]] = []

    class _Store:
        async def delete_turn_by_message(self, session_id: str, message_id: str):
            seen.append((session_id, message_id))
            return {
                "deleted": True,
                "attachment_ids": [],
                "turn_id": "turn-1",
                "was_active": False,
                "deleted_message_ids": [message_id],
                "detached_thread_ids": [],
            }

    monkeypatch.setattr(sessions_router, "get_session_store", lambda: _Store())

    result = await sessions_router.delete_turn_by_message("session-1", "pb0001")

    assert seen == [("session-1", "pb0001")]
    assert result["deleted"] is True
    assert result["deleted_message_ids"] == ["pb0001"]

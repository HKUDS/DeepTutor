from __future__ import annotations

import pytest

from deeptutor.api.routers import sessions as sessions_router
from deeptutor.api.routers.sessions import BranchSelectionRequest


def test_branch_selection_accepts_pocketbase_string_ids() -> None:
    payload = BranchSelectionRequest.model_validate(
        {"selected_branches": {"root": "pb_record_1", "tail": 12}}
    )

    assert payload.selected_branches == {"root": "pb_record_1", "tail": 12}


@pytest.mark.asyncio
async def test_branch_selection_route_uses_active_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved: list[dict[str, object]] = []

    class _Store:
        async def get_session(self, session_id: str):
            return {"session_id": session_id}

        async def update_session_preferences(self, session_id: str, updates):
            saved.append(updates)
            return True

    monkeypatch.setattr(sessions_router, "get_session_store", lambda: _Store())

    payload = BranchSelectionRequest.model_validate(
        {"selected_branches": {"root": "pb_record_1"}}
    )
    result = await sessions_router.update_branch_selection("session-1", payload)

    assert saved == [{"selected_branches": {"root": "pb_record_1"}}]
    assert result["selected_branches"] == {"root": "pb_record_1"}

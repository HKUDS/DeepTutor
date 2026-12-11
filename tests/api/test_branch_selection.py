from __future__ import annotations

from deeptutor.api.routers.sessions import BranchSelectionRequest


def test_branch_selection_accepts_pocketbase_string_ids() -> None:
    payload = BranchSelectionRequest.model_validate(
        {"selected_branches": {"root": "pb_record_1", "tail": 12}}
    )

    assert payload.selected_branches == {"root": "pb_record_1", "tail": 12}

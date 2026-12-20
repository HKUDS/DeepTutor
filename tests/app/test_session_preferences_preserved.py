"""Omitted turn fields must not reset stored session preferences."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from deeptutor.app.service import TurnApplicationService

_STORED_PREFERENCES = {
    "language": "zh",
    "notebook_references": [{"notebook_id": "nb1", "record_ids": ["r1"]}],
    "history_references": ["h1"],
    "book_references": [{"book_id": "b1", "page_ids": []}],
    "reading_references": [{"material_id": "m1", "revision": 1, "locators": []}],
    "question_notebook_references": [7],
    "partner_group_references": [{"group_id": "g1"}],
}


class _Store:
    def __init__(self) -> None:
        self.session: dict[str, Any] = {
            "id": "s1",
            "preferences": copy.deepcopy(_STORED_PREFERENCES),
        }

    async def get_session(self, session_id: str) -> dict[str, Any]:
        # The real store hands back a fresh row, not its live state.
        return copy.deepcopy(self.session)

    async def update_session_preferences(
        self, session_id: str, preferences: dict[str, Any]
    ) -> bool:
        self.session["preferences"] = {**self.session["preferences"], **preferences}
        return True


class _Runtime:
    async def start_turn(self, payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        return {"id": "s1", "preferences": {}}, {"id": "t1"}


class _Provider:
    def __init__(self, store: _Store) -> None:
        self._store = store

    def get(self) -> _Store:
        return self._store


class _Registry:
    def get(self, store: _Store) -> _Runtime:
        return _Runtime()


def _service(store: _Store) -> TurnApplicationService:
    return TurnApplicationService(_Provider(store), _Registry(), coordinator=None)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_omitted_language_and_references_keep_stored_preferences() -> None:
    store = _Store()

    await _service(store).start_turn({"content": "hello", "session_id": "s1"})

    preferences = store.session["preferences"]
    for key, value in _STORED_PREFERENCES.items():
        assert preferences[key] == value


@pytest.mark.asyncio
async def test_explicit_language_and_empty_references_still_apply() -> None:
    store = _Store()

    await _service(store).start_turn(
        {
            "content": "hello",
            "session_id": "s1",
            "language": "en",
            "history_references": [],
            "question_notebook_references": [9],
        }
    )

    preferences = store.session["preferences"]
    assert preferences["language"] == "en"
    assert preferences["history_references"] == []
    assert preferences["question_notebook_references"] == [9]
    # Fields the caller did not send are left alone.
    assert preferences["notebook_references"] == _STORED_PREFERENCES["notebook_references"]


@pytest.mark.asyncio
async def test_preserve_session_preferences_blocks_explicit_overwrite() -> None:
    store = _Store()

    await _service(store).start_turn(
        {
            "content": "hello",
            "session_id": "s1",
            "language": "en",
            "history_references": [],
            "preserve_session_preferences": True,
        }
    )

    preferences = store.session["preferences"]
    assert preferences["language"] == "zh"
    assert preferences["history_references"] == ["h1"]

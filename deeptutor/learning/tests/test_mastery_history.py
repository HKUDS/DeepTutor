import pytest

from deeptutor.learning import history as mastery_history
from deeptutor.learning.models import LearningProgress
from deeptutor.learning.storage import LearningStore, PathLeaseConflictError
from deeptutor.services.session.turns.request_preparer import _restore_ordinary_chat


@pytest.mark.asyncio
async def test_deleted_mastery_history_uses_normal_chat_after_reopening(tmp_path, monkeypatch):
    store = LearningStore(tmp_path)
    path_id = "topic_" + "a" * 32
    store.save(LearningProgress(book_id=path_id))
    store.bind_session(path_id, "bound")
    store.bind_session(path_id, "moved")
    store.bind_session("topic-next", "moved")
    store.delete(path_id)

    class WorkspaceStore(LearningStore):
        def __init__(self):
            super().__init__(tmp_path)

        @staticmethod
        def default_db_path():
            return store.db_path

    monkeypatch.setattr("deeptutor.learning.storage.LearningStore", WorkspaceStore)
    preferences = {
        "workspace_mode": "mastery_path",
        "mastery_path_id": path_id,
        "mastery_session_mode": "study",
        "capability": "mastery_path",
        "archived": True,
    }
    rows = [
        {"id": key, "preferences": preferences, "messages": [{"content": "Keep this"}]}
        for key in ("bound", "legacy", "moved")
    ]
    bound, legacy, moved = await mastery_history.resolve_mastery_history(rows)
    assert (
        bound["preferences"]
        == legacy["preferences"]
        == {
            "workspace_mode": "",
            "mastery_path_id": "",
            "mastery_session_mode": "",
            "capability": "chat",
            "former_mastery_path_id": path_id,
            "archived": True,
        }
    )
    assert bound["messages"] == rows[0]["messages"]
    assert moved == rows[2]
    assert rows[0]["preferences"]["mastery_path_id"] == path_id
    with pytest.raises(ValueError, match="Mastery topic not found"):
        store.bind_session(path_id, "late")

    request = {**preferences, "mastery_answer": {"question_id": "old"}, "regenerate": True}
    _restore_ordinary_chat(request, bound["preferences"])
    assert request["capability"] == "chat"
    assert request["workspace_mode"] == request["mastery_path_id"] == ""
    assert "mastery_answer" not in request


def test_api_lease_only_allows_its_own_session_binding(tmp_path):
    store = LearningStore(tmp_path)
    store.acquire_path_lease("path", "__path_api__", "owner", bind_session=False)
    with pytest.raises(PathLeaseConflictError):
        store.bind_session("path", "other")
    with pytest.raises(PathLeaseConflictError):
        store.bind_session("path", "other", lease_turn_id="another")
    store.bind_session("path", "review", lease_turn_id="owner")
    assert store.list_session_ids("path") == ["review"]

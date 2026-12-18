from fastapi import HTTPException
import pytest

from deeptutor.api.routers import dashboard


def _sessions(capability, count, start=0):
    return [
        {
            "session_id": f"{capability}-{index}",
            "capability": capability,
            "title": capability,
            "updated_at": 1000 - index,
        }
        for index in range(start, start + count)
    ]


class FakeStore:
    def __init__(self, sessions):
        self.sessions = sessions
        self.calls = []

    async def list_sessions(self, limit, offset):
        self.calls.append((limit, offset))
        return self.sessions[offset : offset + limit]


def _install_store(monkeypatch, sessions):
    store = FakeStore(sessions)
    monkeypatch.setattr(dashboard, "get_session_store", lambda: store)
    return store


@pytest.mark.asyncio
async def test_recent_type_filter_looks_past_the_newest_limit_sessions(monkeypatch):
    sessions = _sessions("chat", 50) + _sessions("deep_research", 5)
    store = _install_store(monkeypatch, sessions)

    result = await dashboard.get_recent_activities(limit=50, type="research")

    assert [row["id"] for row in result] == [f"deep_research-{index}" for index in range(5)]
    assert all(row["type"] == "research" for row in result)
    assert store.calls == [(50, 0), (50, 50)]


@pytest.mark.asyncio
async def test_recent_limit_counts_only_matching_sessions(monkeypatch):
    sessions = _sessions("chat", 60) + _sessions("deep_research", 10)
    _install_store(monkeypatch, sessions)

    result = await dashboard.get_recent_activities(limit=3, type="research")

    assert [row["id"] for row in result] == [f"deep_research-{index}" for index in range(3)]


@pytest.mark.asyncio
async def test_recent_type_filter_with_no_matches_returns_empty(monkeypatch):
    _install_store(monkeypatch, _sessions("chat", 120))

    result = await dashboard.get_recent_activities(limit=50, type="research")

    assert result == []


@pytest.mark.asyncio
async def test_recent_without_type_fetches_a_single_page(monkeypatch):
    store = _install_store(monkeypatch, _sessions("chat", 10))

    result = await dashboard.get_recent_activities(limit=4)

    assert [row["id"] for row in result] == [f"chat-{index}" for index in range(4)]
    assert store.calls == [(4, 0)]


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, -1])
async def test_recent_rejects_a_limit_below_one(monkeypatch, limit):
    store = _install_store(monkeypatch, _sessions("chat", 5))

    with pytest.raises(HTTPException) as excinfo:
        await dashboard.get_recent_activities(limit=limit)

    assert excinfo.value.status_code == 422
    assert store.calls == []

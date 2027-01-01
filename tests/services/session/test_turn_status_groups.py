import pytest

from deeptutor.runtime.coordination import TurnStatus
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


@pytest.mark.asyncio
@pytest.mark.parametrize("status", list(TurnStatus))
async def test_active_session_lookup_and_terminal_writes(tmp_path, status):
    store = SQLiteSessionStore(tmp_path / "turns.db")
    session = await store.create_session()
    turn = await store.begin_turn(session["id"], "chat")
    assert await store.transition_turn(turn["id"], status.value)

    active = status in {TurnStatus.QUEUED, TurnStatus.RUNNING, TurnStatus.WAITING_INPUT}
    current = await store.get_turn(turn["id"])
    assert (current["finished_at"] is None) == active
    assert (await store.get_active_turn(session["id"]) is not None) == active
    assert await store.transition_turn(turn["id"], "running") == active

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import TurnRuntimeManager


@pytest.mark.asyncio
async def test_reply_is_refused_when_the_turn_is_not_parked(tmp_path) -> None:
    runtime = TurnRuntimeManager(store=SQLiteSessionStore(tmp_path / "turns.sqlite3"))
    runtime._reply_queues["running"] = asyncio.Queue(maxsize=1)
    runtime._executions["running"] = SimpleNamespace(awaiting_user_reply=False, task=None)

    assert await runtime.submit_user_reply("running", text="stale") is False
    assert runtime._reply_queues["running"].empty()


@pytest.mark.asyncio
async def test_a_second_reply_cannot_queue_behind_the_first(tmp_path) -> None:
    runtime = TurnRuntimeManager(store=SQLiteSessionStore(tmp_path / "turns.sqlite3"))
    runtime._reply_queues["parked"] = asyncio.Queue(maxsize=1)
    runtime._executions["parked"] = SimpleNamespace(
        awaiting_user_reply=True,
        reply_pending=False,
        reply_consumed=False,
        task=None,
    )

    assert await runtime.submit_user_reply("parked", text="first") is True
    # A duplicate is idempotent: it must not cancel the turn that owns the
    # first answer.
    assert await runtime.submit_user_reply("parked", text="second") is True
    queued = runtime._reply_queues["parked"].get_nowait()
    assert queued["text"] == "first"


@pytest.mark.asyncio
async def test_a_stale_reply_after_consumption_is_refused(tmp_path) -> None:
    runtime = TurnRuntimeManager(store=SQLiteSessionStore(tmp_path / "turns.sqlite3"))
    runtime._reply_queues["parked"] = asyncio.Queue(maxsize=1)
    runtime._executions["parked"] = SimpleNamespace(
        awaiting_user_reply=False,
        reply_pending=False,
        reply_consumed=True,
        task=None,
    )

    assert await runtime.submit_user_reply("parked", text="stale") is False
    assert runtime._reply_queues["parked"].empty()

from __future__ import annotations

import asyncio

import pytest

from deeptutor.services.companion import module_service


@pytest.mark.asyncio
async def test_start_and_stop_the_background_loop(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        module_service, "companion_db_path", lambda: tmp_path / "companion" / "db.sqlite3"
    )
    module_service.reset_scheduler()
    try:
        await module_service.start_companion(None)
        await module_service.start_companion(None)  # idempotent
        task = module_service._task
        assert task is not None and not task.done()
        await asyncio.sleep(0.05)
        await module_service.stop_companion(None)
        assert task.done()
        assert (tmp_path / "companion" / "db.sqlite3").exists()
    finally:
        module_service.reset_scheduler()

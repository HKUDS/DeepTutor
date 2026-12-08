"""The model-options read must not run on the event loop.

``ModelCatalogService.load()`` serializes on an inter-process file lock and can
rewrite the catalog while migrating defaults. Running it inline in an ``async``
route froze every other request, health probes included, for as long as another
process held that lock: the desktop shell then saw a dead core and restarted it
in a loop while the create-KB dialog's "Embedding model" select sat on
"Loading..." forever (#3320).
"""

from __future__ import annotations

import asyncio
import threading

import pytest

from deeptutor.api.routers import knowledge


def test_catalog_read_runs_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, bool] = {}

    def fake_payload(requested: list[str]) -> dict:
        seen["off_loop"] = threading.current_thread() is not threading.main_thread()
        return {"embedding": {"active": {}, "options": []}}

    monkeypatch.setattr(knowledge, "_model_options_payload", fake_payload)

    result = asyncio.run(knowledge.get_rag_model_options("embedding"))

    assert result == {"embedding": {"active": {}, "options": []}}
    assert seen["off_loop"] is True


def test_the_loop_keeps_running_while_the_catalog_read_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()

    def blocked_payload(requested: list[str]) -> dict:
        release.wait(10)
        return {"llm": {"active": {}, "options": []}}

    monkeypatch.setattr(knowledge, "_model_options_payload", blocked_payload)

    async def run() -> int:
        task = asyncio.create_task(knowledge.get_rag_model_options("llm"))
        ticks = 0
        for _ in range(5):
            await asyncio.sleep(0.01)
            ticks += 1
        assert not task.done()
        release.set()
        assert await task == {"llm": {"active": {}, "options": []}}
        return ticks

    assert asyncio.run(run()) == 5

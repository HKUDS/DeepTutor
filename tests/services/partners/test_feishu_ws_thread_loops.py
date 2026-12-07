"""Each Feishu listener thread must drive its own event loop."""

from __future__ import annotations

import asyncio
import sys
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from deeptutor.partners.channels import feishu as feishu_mod
from deeptutor.partners.channels.feishu import FeishuChannel


@pytest.mark.asyncio
async def test_concurrent_listeners_do_not_share_the_sdk_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_module = SimpleNamespace(loop=None)
    # Holds both listeners until each one has finished its loop setup.
    both_set_up = threading.Barrier(2, timeout=5)
    connected: dict[str, asyncio.AbstractEventLoop] = {}

    class WSClient:
        """Mimics ``lark.ws.Client.start()``, which reads the module-level loop."""

        def __init__(self, app_id: str, app_secret: str, **kwargs: Any) -> None:
            self.app_id = app_id

        def start(self) -> None:
            both_set_up.wait()
            ws_module.loop.run_until_complete(self._connect())
            ws_module.loop.run_until_complete(asyncio.sleep(3600))

        async def _connect(self) -> None:
            connected[self.app_id] = asyncio.get_running_loop()

    lark = MagicMock()
    lark.ws.Client = WSClient
    lark.ws.client = ws_module
    monkeypatch.setitem(sys.modules, "lark_oapi", lark)
    monkeypatch.setitem(sys.modules, "lark_oapi.ws", lark.ws)
    monkeypatch.setitem(sys.modules, "lark_oapi.ws.client", ws_module)
    monkeypatch.setitem(sys.modules, "lark_oapi.core", MagicMock())
    monkeypatch.setitem(sys.modules, "lark_oapi.core.const", MagicMock())
    monkeypatch.setattr(feishu_mod, "FEISHU_AVAILABLE", True)
    monkeypatch.setattr("deeptutor.partners.channels.lark_http.install_keep_alive", lambda: True)

    channels = [
        FeishuChannel({"enabled": True, "app_id": app_id, "app_secret": "secret"}, object())
        for app_id in ("app-a", "app-b")
    ]
    tasks = [asyncio.create_task(channel.start()) for channel in channels]
    try:
        for _ in range(200):
            if len(connected) == 2:
                break
            await asyncio.sleep(0.01)

        assert connected == {channel.config.app_id: channel._ws_loop for channel in channels}
    finally:
        for channel in channels:
            await channel.stop()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

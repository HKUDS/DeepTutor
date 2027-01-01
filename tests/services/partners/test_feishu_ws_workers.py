"""Multiple Feishu channels must keep their SDK loops on their listener threads."""

from __future__ import annotations

import asyncio
from collections import Counter
from threading import Barrier, Lock
from urllib.parse import parse_qs, urlsplit

import pytest

from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels.feishu import FeishuChannel


@pytest.mark.asyncio
async def test_feishu_listeners_keep_their_loops_on_start_reconnect_and_stop(monkeypatch):
    ws_module = pytest.importorskip("lark_oapi.ws.client")
    websocket_server = pytest.importorskip("websockets.legacy.server")
    parent_loop = asyncio.get_running_loop()
    monkeypatch.setattr(ws_module, "loop", parent_loop)
    connected = asyncio.Queue()
    received = asyncio.Queue()

    async def accept(socket):
        app_id = parse_qs(urlsplit(socket.path).query)["device_id"][0]
        connected.put_nowait((app_id, socket))
        await socket.wait_closed()

    async def receive(client, message):
        observation = (client._app_id, message, asyncio.get_running_loop())
        parent_loop.call_soon_threadsafe(received.put_nowait, observation)

    # Rendezvous immediately before the real SDK reads its module-level loop.
    native_start = ws_module.Client.start
    rendezvous = Barrier(2, timeout=5)
    starts = Counter()
    start_lock = Lock()

    def start(client):
        with start_lock:
            starts[client._app_id] += 1
            first = starts[client._app_id] == 1
        if first:
            rendezvous.wait()
        return native_start(client)

    async def next_item(queue):
        return await asyncio.wait_for(queue.get(), timeout=5)

    monkeypatch.setattr(ws_module.Client, "start", start)
    monkeypatch.setattr(ws_module.Client, "_handle_message", receive)
    async with websocket_server.serve(accept, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]

        def endpoint(client):
            client._reconnect_nonce = 0
            client._reconnect_interval = 0
            return f"ws://127.0.0.1:{port}/?device_id={client._app_id}&service_id=1"

        monkeypatch.setattr(ws_module.Client, "_get_conn_url", endpoint)
        channels = {
            name: FeishuChannel({"app_id": name, "app_secret": "test-only"}, MessageBus())
            for name in ("alpha", "beta")
        }
        running = [asyncio.create_task(channel.start()) for channel in channels.values()]
        try:
            sockets = dict([await next_item(connected), await next_item(connected)])
            assert set(sockets) == set(channels)
            loops = {name: channel._ws_loop for name, channel in channels.items()}
            assert None not in loops.values()
            assert len(set(loops.values())) == 2
            for name, socket in sockets.items():
                await socket.send(f"initial-{name}")
            assert {await next_item(received), await next_item(received)} == {
                (name, f"initial-{name}", loops[name]) for name in channels
            }

            await sockets["alpha"].close(code=1012)
            name, reconnected = await next_item(connected)
            assert name == "alpha"
            await reconnected.send("after-reconnect")
            assert await next_item(received) == ("alpha", "after-reconnect", loops["alpha"])

            await channels["alpha"].stop()
            await sockets["beta"].send("sibling-still-running")
            assert await next_item(received) == ("beta", "sibling-still-running", loops["beta"])
        finally:
            await asyncio.gather(*(channel.stop() for channel in channels.values()))
            await asyncio.gather(*running)
    assert ws_module.loop.time.__self__ is parent_loop

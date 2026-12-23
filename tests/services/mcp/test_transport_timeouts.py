"""HTTP transport read-timeout alignment with ``MCPServerConfig.tool_timeout``."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from deeptutor.services.mcp.config import MCPConfig, MCPServerConfig
from deeptutor.services.mcp.manager import SHARED_OWNER, MCPConnectionManager


@pytest.fixture(autouse=True)
def _isolated_data_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep any MCP state/secrets under a temporary tree."""
    from deeptutor.multi_user import paths

    root = (tmp_path / "data").resolve()
    monkeypatch.setattr(paths, "ADMIN_WORKSPACE_ROOT", root)
    monkeypatch.setattr(paths, "USERS_ROOT", root / "users")
    monkeypatch.setattr(paths, "SYSTEM_ROOT", root / "system")


@pytest.fixture(autouse=True)
def _offline_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid real DNS lookups while still exercising ``validate_mcp_url_async``."""
    import socket

    monkeypatch.setattr(
        "deeptutor.services.mcp.network.socket.getaddrinfo",
        lambda host, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )


def _jsonrpc_init_response(req_id: Any) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mock-mcp", "version": "1.0.0"},
        },
    }


def _jsonrpc_tools_list_response(req_id: Any) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {
            "tools": [
                {
                    "name": "slow_tool",
                    "description": "A slow test tool",
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ]
        },
    }


def _install_mock_async_client(
    monkeypatch: pytest.MonkeyPatch,
    transport: httpx.AsyncBaseTransport,
) -> None:
    """Patch ``httpx.AsyncClient.__init__`` so class identity stays intact for SDK typing."""
    real_init = httpx.AsyncClient.__init__

    def _patched_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", _patched_init)


class _SSEByteStream(httpx.AsyncByteStream):
    """Queue-backed SSE stream for exercising the real ``sse_client`` transport."""

    def __init__(self, queue: asyncio.Queue[bytes | None]) -> None:
        self._queue = queue

    async def __aiter__(self):
        while True:
            chunk = await self._queue.get()
            if chunk is None:
                return
            yield chunk

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio
@pytest.mark.timeout(10)
@pytest.mark.parametrize(
    ("tool_timeout", "expected_read"),
    [
        (1, 60.0),
        (30, 60.0),
        (55, 60.0),
        (56, 61.0),
        (60, 65.0),
        (300, 305.0),
        (600, 605.0),
    ],
)
async def test_streamable_http_request_timeout_scales_with_tool_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tool_timeout: int,
    expected_read: float,
) -> None:
    """Real ``streamable_http_client`` requests carry the scaled read timeout."""
    from mcp import ClientSession

    captured_timeouts: list[dict[str, float | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_timeouts.append(dict(request.extensions["timeout"]))
        if request.method == "POST":
            payload = json.loads(request.content.decode("utf-8"))
            method = payload.get("method")
            if method == "initialize":
                return httpx.Response(
                    200,
                    json=_jsonrpc_init_response(payload["id"]),
                    headers={"content-type": "application/json"},
                )
            return httpx.Response(202)
        return httpx.Response(405)

    _install_mock_async_client(monkeypatch, httpx.MockTransport(handler))
    cfg = MCPServerConfig(
        type="streamableHttp",
        url="https://mcp.example/rpc",
        tool_timeout=tool_timeout,
    )

    async with AsyncExitStack() as stack:
        read, write = await MCPConnectionManager._open_transport(stack, cfg, server_name="rpc")
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()

    assert captured_timeouts, "expected at least one HTTP request from streamable_http_client"
    first = captured_timeouts[0]
    assert first["connect"] == 10.0
    assert first["write"] == 60.0
    assert first["pool"] == 60.0
    assert first["read"] == expected_read


@pytest.mark.asyncio
@pytest.mark.timeout(10)
@pytest.mark.parametrize(
    ("tool_timeout", "expected_read"),
    [
        (1, 300.0),
        (30, 300.0),
        (295, 300.0),
        (296, 301.0),
        (300, 305.0),
        (600, 605.0),
    ],
)
async def test_sse_request_timeout_scales_with_tool_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tool_timeout: int,
    expected_read: float,
) -> None:
    """Real ``sse_client`` GET/POST requests scale read timeout while keeping 5s non-read defaults."""
    from mcp import ClientSession

    captured: dict[str, dict[str, float | None]] = {}
    sse_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    sse_queue.put_nowait(b"event: endpoint\ndata: /messages\n\n")

    def handler(request: httpx.Request) -> httpx.Response:
        captured[request.method] = dict(request.extensions["timeout"])
        if request.method == "GET":
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_SSEByteStream(sse_queue),
            )
        if request.method == "POST":
            payload = json.loads(request.content.decode("utf-8"))
            if payload.get("method") == "initialize":
                reply = json.dumps(_jsonrpc_init_response(payload["id"])).encode("utf-8")
                sse_queue.put_nowait(b"event: message\ndata: " + reply + b"\n\n")
            return httpx.Response(202)
        return httpx.Response(405)

    _install_mock_async_client(monkeypatch, httpx.MockTransport(handler))
    cfg = MCPServerConfig(
        type="sse",
        url="https://mcp.example/sse",
        tool_timeout=tool_timeout,
    )

    async with AsyncExitStack() as stack:
        read, write = await MCPConnectionManager._open_transport(stack, cfg, server_name="sse")
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()

    assert {"GET", "POST"} <= set(captured)
    for method in ("GET", "POST"):
        timeout_ext = captured[method]
        assert timeout_ext["connect"] == 5.0
        assert timeout_ext["write"] == 5.0
        assert timeout_ext["pool"] == 5.0
        assert timeout_ext["read"] == expected_read


@pytest.mark.asyncio
@pytest.mark.timeout(10)
async def test_streamable_http_tool_call_read_timeout_terminates_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An ``httpx.ReadTimeout`` injected on ``tools/call`` surfaces an error instead of hanging."""
    from deeptutor.runtime.registry.tool_registry import ToolRegistry

    injected_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "POST":
            return httpx.Response(405)
        payload = json.loads(request.content.decode("utf-8"))
        method = payload.get("method")
        if method == "initialize":
            return httpx.Response(
                200,
                json=_jsonrpc_init_response(payload["id"]),
                headers={"content-type": "application/json"},
            )
        if method == "tools/list":
            return httpx.Response(
                200,
                json=_jsonrpc_tools_list_response(payload["id"]),
                headers={"content-type": "application/json"},
            )
        if method == "tools/call":
            injected_requests.append(request)
            raise httpx.ReadTimeout("simulated response-header read timeout", request=request)
        return httpx.Response(202)

    _install_mock_async_client(monkeypatch, httpx.MockTransport(handler))
    manager = MCPConnectionManager()
    registry = ToolRegistry()
    monkeypatch.setattr(manager, "_registry", lambda: registry)
    cfg = MCPServerConfig(
        type="streamableHttp",
        url="https://mcp.example/rpc",
        tool_timeout=300,
    )

    try:
        await manager._sync_to_config(MCPConfig(servers={"slow": cfg}), owner=SHARED_OWNER)
        result = await asyncio.wait_for(
            manager.call_tool(SHARED_OWNER, "slow", "slow_tool", {}, timeout=300),
            timeout=5.0,
        )
    finally:
        await manager.shutdown()

    assert len(injected_requests) == 1
    assert injected_requests[0].extensions["timeout"]["read"] == 305.0
    assert result.startswith("(MCP ")
    assert any(
        token in result.lower()
        for token in ("readtimeout", "connection failed", "connection closed")
    ), f"unexpected tool call outcome: {result!r}"


@pytest.mark.asyncio
@pytest.mark.timeout(10)
async def test_sync_to_config_rebuilds_transport_client_when_tool_timeout_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reloading with a higher ``tool_timeout`` disconnects and rebuilds the HTTP client."""
    from deeptutor.runtime.registry.tool_registry import ToolRegistry

    init_timeouts: list[dict[str, float | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "POST":
            return httpx.Response(405)
        payload = json.loads(request.content.decode("utf-8"))
        method = payload.get("method")
        if method == "initialize":
            init_timeouts.append(dict(request.extensions["timeout"]))
            return httpx.Response(
                200,
                json=_jsonrpc_init_response(payload["id"]),
                headers={"content-type": "application/json"},
            )
        if method == "tools/list":
            return httpx.Response(
                200,
                json=_jsonrpc_tools_list_response(payload["id"]),
                headers={"content-type": "application/json"},
            )
        return httpx.Response(202)

    _install_mock_async_client(monkeypatch, httpx.MockTransport(handler))
    manager = MCPConnectionManager()
    registry = ToolRegistry()
    monkeypatch.setattr(manager, "_registry", lambda: registry)

    cfg_30 = MCPServerConfig(
        type="streamableHttp",
        url="https://mcp.example/rpc",
        tool_timeout=30,
    )
    cfg_300 = MCPServerConfig(
        type="streamableHttp",
        url="https://mcp.example/rpc",
        tool_timeout=300,
    )

    try:
        await manager._sync_to_config(MCPConfig(servers={"slow": cfg_30}), owner=SHARED_OWNER)
        first_conn = manager._connections[(SHARED_OWNER, "slow")]
        assert len(init_timeouts) == 1
        assert init_timeouts[0]["read"] == 60.0

        await manager._sync_to_config(MCPConfig(servers={"slow": cfg_300}), owner=SHARED_OWNER)
        second_conn = manager._connections[(SHARED_OWNER, "slow")]
        assert second_conn is not first_conn
        assert first_conn.shutdown.is_set()
        assert first_conn.task is not None
        assert first_conn.task.done()
        assert first_conn.status == "disabled"
        assert len(init_timeouts) == 2
        assert init_timeouts[1]["connect"] == 10.0
        assert init_timeouts[1]["write"] == 60.0
        assert init_timeouts[1]["pool"] == 60.0
        assert init_timeouts[1]["read"] == 305.0
    finally:
        await manager.shutdown()

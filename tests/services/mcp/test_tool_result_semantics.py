"""MCP tool execution result semantics and error propagation regressions.

Verifies the real ``mcp`` SDK (``Server`` + ``ClientSession``) through
``MCPConnectionManager`` and ``MCPToolAdapter``, plus downstream Python
``tool_dispatch`` and TypeScript ``NativeAdapter.legacy_tool`` contracts.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import anyio
from mcp import types
from mcp.server.lowlevel import Server
import pytest

from deeptutor.agents.loop.native_adapter import NativeAdapter
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.mcp.config import MCPConfig, MCPServerConfig
from deeptutor.services.mcp.manager import (
    SHARED_OWNER,
    MCPConnectionManager,
    MCPToolAdapter,
    _ServerConnection,
)


def _build_sdk_server(handlers: dict[str, types.CallToolResult]) -> Server:
    server = Server("semantics-test")

    @server.list_tools()
    async def _list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name=name,
                description=f"tool {name}",
                inputSchema={"type": "object", "properties": {}},
            )
            for name in handlers
        ]

    @server.call_tool(validate_input=False)
    async def _call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        return handlers[name]

    return server


@asynccontextmanager
async def _in_memory_mcp_transport(server: Server):
    c2s_send, c2s_recv = anyio.create_memory_object_stream(32)
    s2c_send, s2c_recv = anyio.create_memory_object_stream(32)
    server_task = asyncio.create_task(
        server.run(c2s_recv, s2c_send, server.create_initialization_options())
    )
    try:
        yield s2c_recv, c2s_send
    finally:
        server_task.cancel()
        try:
            await server_task
        except BaseException:
            pass
        await c2s_send.aclose()
        await c2s_recv.aclose()
        await s2c_send.aclose()
        await s2c_recv.aclose()


async def _connect_real_sdk_manager(
    monkeypatch: pytest.MonkeyPatch,
    handlers: dict[str, types.CallToolResult],
) -> tuple[MCPConnectionManager, dict[str, MCPToolAdapter]]:
    registry = ToolRegistry()
    monkeypatch.setattr(MCPConnectionManager, "_registry", staticmethod(lambda: registry))

    server = _build_sdk_server(handlers)

    async def _open_in_memory(
        stack: Any, cfg: MCPServerConfig, *, owner: str = SHARED_OWNER, server_name: str = ""
    ):
        return await stack.enter_async_context(_in_memory_mcp_transport(server))

    monkeypatch.setattr(MCPConnectionManager, "_open_transport", staticmethod(_open_in_memory))

    manager = MCPConnectionManager()
    cfg = MCPServerConfig(url="https://sdk-test.example/mcp", tool_timeout=10)
    await manager._connect("demo", cfg, owner=SHARED_OWNER)
    adapters = {adapter._original_name: adapter for adapter in manager.adapters_for(SHARED_OWNER)}
    return manager, adapters


def _adapter_with_conn(
    manager: MCPConnectionManager,
    *,
    owner: str = SHARED_OWNER,
    server: str = "srv",
    tool: str = "run",
    cfg: MCPServerConfig | None = None,
    status: str = "connected",
    session: Any = None,
    task: asyncio.Task[Any] | None = None,
) -> MCPToolAdapter:
    config = cfg or MCPServerConfig(url="https://srv.example/mcp", tool_timeout=5)
    conn = _ServerConnection(
        name=server,
        config=config,
        signature="sig",
        owner=owner,
        status=status,
        session=session,
        task=task,
    )
    manager._connections[(owner, server)] = conn
    return MCPToolAdapter(
        manager=manager,
        owner=owner,
        server_name=server,
        original_name=tool,
        description="test tool",
        input_schema=None,
        tool_timeout=config.tool_timeout,
    )


# ── real MCP SDK protocol semantics ───────────────────────────────────


@pytest.mark.asyncio
async def test_real_sdk_is_error_propagates_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    handlers = {
        "app_error": types.CallToolResult(
            content=[types.TextContent(type="text", text="403 Forbidden: invalid token")],
            isError=True,
        ),
    }
    manager, adapters = await _connect_real_sdk_manager(monkeypatch, handlers)
    try:
        err = await adapters["app_error"].execute()
        assert err.success is False
        assert err.content == "403 Forbidden: invalid token"
        assert err.metadata == {
            "mcp_server": "demo",
            "mcp_tool": "app_error",
            "mcp_is_error": True,
        }
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_real_sdk_structured_content_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    handlers = {
        "error_structured_only": types.CallToolResult(
            content=[],
            structuredContent={"code": "E_AUTH", "retryable": False},
            isError=True,
        ),
        "structured_only": types.CallToolResult(
            content=[],
            structuredContent={"temperature": 22.5, "city": "Tokyo"},
            isError=False,
        ),
        "structured_empty_dict": types.CallToolResult(
            content=[],
            structuredContent={},
            isError=False,
        ),
        "text_and_structured": types.CallToolResult(
            content=[types.TextContent(type="text", text="Tokyo: 22.5C")],
            structuredContent={"temperature": 22.5, "city": "Tokyo"},
            isError=False,
        ),
    }
    manager, adapters = await _connect_real_sdk_manager(monkeypatch, handlers)
    try:
        err_struct = await adapters["error_structured_only"].execute()
        assert err_struct.success is False
        assert err_struct.content == '{"code": "E_AUTH", "retryable": false}'
        assert err_struct.metadata["mcp_is_error"] is True

        struct_only = await adapters["structured_only"].execute()
        assert struct_only.success is True
        assert struct_only.content == '{"temperature": 22.5, "city": "Tokyo"}'
        assert "mcp_is_error" not in struct_only.metadata

        empty_dict = await adapters["structured_empty_dict"].execute()
        assert empty_dict.success is True
        assert empty_dict.content == "{}"

        both = await adapters["text_and_structured"].execute()
        assert both.success is True
        assert both.content == "Tokyo: 22.5C"
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_real_sdk_non_text_placeholders_preserve_structured_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handlers = {
        "image_with_structured_error": types.CallToolResult(
            content=[types.ImageContent(type="image", data="AA==", mimeType="image/png")],
            structuredContent={"reason": "invalid"},
            isError=True,
        ),
        "audio_with_structured": types.CallToolResult(
            content=[types.AudioContent(type="audio", data="QUJD", mimeType="audio/mpeg")],
            structuredContent={"duration_s": 12},
            isError=False,
        ),
        "image_with_empty_dict": types.CallToolResult(
            content=[types.ImageContent(type="image", data="AA==", mimeType="image/png")],
            structuredContent={},
            isError=False,
        ),
        "embedded_text_with_structured": types.CallToolResult(
            content=[
                types.EmbeddedResource(
                    type="resource",
                    resource=types.TextResourceContents(
                        uri="file:///notes/a.md",
                        text="already readable text",
                        mimeType="text/markdown",
                    ),
                )
            ],
            structuredContent={"duplicate": True},
            isError=False,
        ),
    }
    manager, adapters = await _connect_real_sdk_manager(monkeypatch, handlers)
    try:
        img_err = await adapters["image_with_structured_error"].execute()
        assert img_err.success is False
        assert img_err.metadata["mcp_is_error"] is True
        assert img_err.content == '[MCP image omitted]\n{"reason": "invalid"}'

        aud = await adapters["audio_with_structured"].execute()
        assert aud.success is True
        assert aud.content == '[MCP audio omitted]\n{"duration_s": 12}'

        img_empty = await adapters["image_with_empty_dict"].execute()
        assert img_empty.success is True
        assert img_empty.content == "[MCP image omitted]\n{}"

        emb_text = await adapters["embedded_text_with_structured"].execute()
        assert emb_text.success is True
        assert emb_text.content == "already readable text"
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_real_sdk_non_text_content_blocks_omit_binary_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handlers = {
        "mixed_blocks": types.CallToolResult(
            content=[
                types.TextContent(type="text", text="summary"),
                types.ImageContent(type="image", data="IMGBASE64SECRET", mimeType="image/png"),
                types.AudioContent(type="audio", data="AUDIOBASE64SECRET", mimeType="audio/mpeg"),
                types.EmbeddedResource(
                    type="resource",
                    resource=types.TextResourceContents(
                        uri="file:///notes/a.md",
                        text="embedded note body",
                        mimeType="text/markdown",
                    ),
                ),
                types.EmbeddedResource(
                    type="resource",
                    resource=types.BlobResourceContents(
                        uri="file:///bin/a.pdf",
                        blob="BLOBBASE64SECRET",
                        mimeType="application/pdf",
                    ),
                ),
                types.ResourceLink(
                    type="resource_link",
                    name="spec",
                    title="API Spec",
                    uri="https://docs.example/spec",
                    description="Protocol reference",
                ),
                types.ResourceLink(
                    type="resource_link",
                    name="doc",
                    uri="data:application/pdf;base64,DATAB64SECRET",
                ),
            ],
            isError=False,
        ),
    }

    manager, adapters = await _connect_real_sdk_manager(monkeypatch, handlers)
    try:
        res = await adapters["mixed_blocks"].execute()
        assert res.success is True
        assert "summary" in res.content
        assert "[MCP image omitted]" in res.content
        assert "[MCP audio omitted]" in res.content
        assert "embedded note body" in res.content
        assert "[MCP binary resource omitted]" in res.content
        assert "API Spec" in res.content
        assert "https://docs.example/spec" in res.content
        assert "[MCP resource: doc (data URI omitted)]" in res.content
        assert "IMGBASE64SECRET" not in res.content
        assert "AUDIOBASE64SECRET" not in res.content
        assert "BLOBBASE64SECRET" not in res.content
        assert "DATAB64SECRET" not in res.content
    finally:
        await manager.shutdown()


# ── operational failure paths & cancellation symmetry ─────────────────


@pytest.mark.asyncio
async def test_disconnected_disabled_and_revoked_failures_set_success_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = MCPConnectionManager()

    disc = _adapter_with_conn(manager, server="disc", status="error", session=None)
    res_disc = await disc.execute()
    assert res_disc.success is False
    assert "not connected" in res_disc.content
    assert isinstance(await manager.call_tool(SHARED_OWNER, "disc", "run", {}, timeout=5), str)

    disabled = _adapter_with_conn(
        manager,
        server="dis_tool",
        cfg=MCPServerConfig(url="https://srv.example/mcp", disabled_tools=["run"]),
        session=object(),
    )
    res_disabled = await disabled.execute()
    assert res_disabled.success is False
    assert "no longer enabled" in res_disabled.content

    monkeypatch.setattr("deeptutor.services.mcp.config.load_mcp_config", lambda: MCPConfig())
    revoked = _adapter_with_conn(
        manager,
        owner="u_ada",
        server="priv",
        cfg=MCPServerConfig(url="http://internal.lan:8080/mcp", allow_private_network=True),
        session=object(),
    )
    res_revoked = await revoked.execute()
    assert res_revoked.success is False
    assert "revoked" in res_revoked.content


@pytest.mark.asyncio
async def test_connection_lost_and_timeout_set_success_false() -> None:
    manager = MCPConnectionManager()

    class _HangingSession:
        async def call_tool(self, *_args: Any, **_kwargs: Any) -> Any:
            await asyncio.Event().wait()

    conn_box: list[_ServerConnection] = []

    async def _die_fast() -> None:
        await asyncio.sleep(0.01)
        conn_box[0].error = "HTTPStatusError: 403 Forbidden"

    lost = _adapter_with_conn(manager, server="lost", session=_HangingSession())
    conn_box.append(manager._connections[(SHARED_OWNER, "lost")])
    conn_box[0].task = asyncio.create_task(_die_fast())
    res_lost = await lost.execute()
    assert res_lost.success is False
    assert "403 Forbidden" in res_lost.content

    timeout_task = asyncio.create_task(asyncio.Event().wait())
    timed_out = _adapter_with_conn(
        manager,
        server="slow",
        cfg=MCPServerConfig(url="https://srv.example/mcp", tool_timeout=1),
        session=_HangingSession(),
        task=timeout_task,
    )
    try:
        res_to = await timed_out.execute()
        assert res_to.success is False
        assert "timed out after 1s" in res_to.content
    finally:
        timeout_task.cancel()


@pytest.mark.asyncio
async def test_retry_connection_lost_and_retry_exception_set_success_false() -> None:
    manager = MCPConnectionManager()

    # ConnectionLost during watched retry
    retry_started = asyncio.Event()
    conn_box: list[_ServerConnection] = []

    class _LoseConnOnRetry:
        def __init__(self) -> None:
            self.calls = 0

        async def call_tool(self, *_args: Any, **_kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise ConnectionResetError("transient reset")
            retry_started.set()
            await asyncio.Event().wait()

    async def _die_on_retry() -> None:
        await retry_started.wait()
        conn_box[0].error = "EOF on retry"

    retry_lost = _adapter_with_conn(manager, server="retry_lost", session=_LoseConnOnRetry())
    conn_box.append(manager._connections[(SHARED_OWNER, "retry_lost")])
    conn_box[0].task = asyncio.create_task(_die_on_retry())
    res_retry_lost = await retry_lost.execute()
    assert res_retry_lost.success is False
    assert "EOF on retry" in res_retry_lost.content

    # Ordinary exception on retry
    class _FailOnRetrySession:
        def __init__(self) -> None:
            self.calls = 0

        async def call_tool(self, *_args: Any, **_kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise ConnectionResetError("reset")
            raise RuntimeError("still broken")

    watcher = asyncio.create_task(asyncio.Event().wait())
    retry_fail = _adapter_with_conn(
        manager, server="retry_fail", session=_FailOnRetrySession(), task=watcher
    )
    try:
        res_retry_fail = await retry_fail.execute()
        assert res_retry_fail.success is False
        assert "failed after retry: RuntimeError" in res_retry_fail.content
    finally:
        watcher.cancel()


@pytest.mark.asyncio
async def test_internal_sdk_cancellation_is_symmetric_across_initial_and_watched_retry() -> None:
    manager = MCPConnectionManager()

    class _InternalCancelFirst:
        async def call_tool(self, *_args: Any, **_kwargs: Any) -> Any:
            raise asyncio.CancelledError("sdk internal cancel")

    watcher1 = asyncio.create_task(asyncio.Event().wait())
    cancel_first = _adapter_with_conn(
        manager, server="cancel1", session=_InternalCancelFirst(), task=watcher1
    )

    class _InternalCancelRetry:
        def __init__(self) -> None:
            self.calls = 0

        async def call_tool(self, *_args: Any, **_kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise BrokenPipeError("pipe broke")
            raise asyncio.CancelledError("sdk internal cancel on retry")

    watcher2 = asyncio.create_task(asyncio.Event().wait())
    cancel_retry = _adapter_with_conn(
        manager, server="cancel2", session=_InternalCancelRetry(), task=watcher2
    )
    try:
        res_c1 = await cancel_first.execute()
        assert res_c1.success is False
        assert "was cancelled" in res_c1.content

        res_c2 = await cancel_retry.execute()
        assert res_c2.success is False
        assert "was cancelled" in res_c2.content
    finally:
        watcher1.cancel()
        watcher2.cancel()


@pytest.mark.asyncio
async def test_external_cancellation_still_propagates_on_watched_retry() -> None:
    started_retry = asyncio.Event()

    class _CancelDuringRetry:
        def __init__(self) -> None:
            self.calls = 0

        async def call_tool(self, *_args: Any, **_kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise ConnectionResetError("reset once")
            started_retry.set()
            await asyncio.Event().wait()

    manager = MCPConnectionManager()
    watcher = asyncio.create_task(asyncio.Event().wait())
    adapter = _adapter_with_conn(
        manager, server="ext_cancel", session=_CancelDuringRetry(), task=watcher
    )
    try:
        task = asyncio.create_task(adapter.execute())
        await asyncio.wait_for(started_retry.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        watcher.cancel()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_message", "leaked_secret", "expected_fragment"),
    [
        (
            "request failed for https://api.example/mcp?key=SUPERSECRET",
            "SUPERSECRET",
            "api.example/mcp",
        ),
        (
            "request failed for http://user:pw@api.example:bad/mcp?key=MALFORMEDSECRET",
            "MALFORMEDSECRET",
            "[redacted URL]",
        ),
        (
            "request failed for http://api.example:99999/mcp?token=OUTOFRANGESECRET",
            "OUTOFRANGESECRET",
            "[redacted URL]",
        ),
    ],
)
async def test_unexpected_exception_redacts_urls_safely_including_malformed_ports(
    raw_message: str,
    leaked_secret: str,
    expected_fragment: str,
) -> None:
    class _BoomSession:
        async def call_tool(self, *_args: Any, **_kwargs: Any) -> Any:
            raise ValueError(raw_message)

    manager = MCPConnectionManager()
    adapter = _adapter_with_conn(manager, server="boom", session=_BoomSession())

    res = await adapter.execute()
    assert res.success is False
    assert leaked_secret not in res.content
    assert expected_fragment in res.content

    text = await manager.call_tool(SHARED_OWNER, "boom", "run", {}, timeout=5)
    assert isinstance(text, str)
    assert leaked_secret not in text
    assert expected_fragment in text


# ── Python tool_dispatch & TypeScript NativeAdapter bridge ────────────


@pytest.mark.asyncio
async def test_python_dispatcher_and_native_adapter_propagate_mcp_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handlers = {
        "fail_op": types.CallToolResult(
            content=[types.TextContent(type="text", text="upstream validation failed")],
            isError=True,
        ),
    }
    manager, adapters = await _connect_real_sdk_manager(monkeypatch, handlers)
    try:
        adapter = adapters["fail_op"]
        registry = ToolRegistry()
        registry.register(adapter)

        # 1. Python tool_dispatch path
        stream = StreamBus()
        events = []

        async def _drain() -> None:
            async for event in stream.subscribe():
                events.append(event)

        collector = asyncio.create_task(_drain())
        outcome = await dispatch_tool_calls(
            tool_calls=[{"id": "call_1", "name": adapter.name, "arguments": "{}"}],
            context=UnifiedContext(user_message="run tool", session_id="sess_1"),
            stream=stream,
            source="chat",
            stage="responding",
            iteration_index=0,
            registry=registry,
        )
        await stream.close()
        await collector

        assert outcome.tool_call_statuses["call_1"] == "error"
        assert outcome.tool_messages[0]["content"] == "upstream validation failed"
        call_states = [
            ev.metadata.get("call_state")
            for ev in events
            if ev.metadata and ev.metadata.get("trace_kind") == "call_status"
        ]
        assert call_states == ["running", "error"]
        # Must NOT emit StreamEventType.ERROR (which would trigger partner backup-model rerun)
        assert not any(ev.type == StreamEventType.ERROR for ev in events)

        # 2. NativeAdapter.legacy_tool bridge to TypeScript chat-engine
        fake_pipeline = SimpleNamespace(
            tool_lookup=registry,
            event_source="chat",
            event_stage="responding",
            _augment_tool_kwargs=lambda _name, args, _ctx: args,
        )
        native = NativeAdapter(
            pipeline=fake_pipeline,
            context=UnifiedContext(user_message="run tool", session_id="sess_1"),
            stream=StreamBus(),
            schemas=[adapter.get_definition().to_openai_schema()],
        )
        bridged = await native.legacy_tool(
            {"name": adapter.name, "args": {}, "trace": {"call_id": "c1"}}
        )
        assert bridged["success"] is False
        assert bridged["content"] == "upstream validation failed"
        assert bridged["metadata"]["mcp_is_error"] is True
    finally:
        await manager.shutdown()

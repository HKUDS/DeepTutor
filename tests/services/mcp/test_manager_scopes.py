"""Owner-scoped MCP connections: routing, containment, and bounds.

Connections are keyed ``(owner, server_name)`` because two accounts may
legitimately name a server the same thing. If a tool call resolved by name
alone it would reach whichever session happened to be registered under it —
executing against another person's account with their credentials. That is the
property most of this file exists to pin.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.services.mcp.config import MCPConfig, MCPServerConfig
from deeptutor.services.mcp.manager import (
    SHARED_OWNER,
    MCPConnectionManager,
    MCPToolAdapter,
    _ServerConnection,
)


class _FakeSession:
    """Records which (owner, server) it belongs to so routing is observable."""

    def __init__(self, owner: str, server: str) -> None:
        self.owner = owner
        self.server = server
        #: What the manager asked for. Kept so a test can assert that progress is
        #: requested only when there is a sub-trace to publish it into.
        self.progress_callback: object = "unset"

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, object],
        progress_callback: object = None,
    ):
        from mcp import types

        self.progress_callback = progress_callback
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"{self.owner}/{self.server}/{tool_name}")]
        )


@pytest.fixture
def manager(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> MCPConnectionManager:
    """A manager whose connections come up instantly with one fake tool each."""
    from deeptutor.multi_user import paths

    admin_root = (tmp_path / "data").resolve()
    monkeypatch.setattr(paths, "ADMIN_WORKSPACE_ROOT", admin_root)
    monkeypatch.setattr(paths, "USERS_ROOT", admin_root / "users")
    monkeypatch.setattr(paths, "SYSTEM_ROOT", admin_root / "system")

    # An isolated registry: the assertion that owner tools stay OUT of the
    # process registry is meaningless against a shared global one.
    registry = ToolRegistry()
    monkeypatch.setattr(MCPConnectionManager, "_registry", staticmethod(lambda: registry))

    connect_delay = {"seconds": 0.0}

    async def _fake_run_server(self, conn, ready) -> None:  # type: ignore[no-untyped-def]
        if connect_delay["seconds"]:
            await asyncio.sleep(connect_delay["seconds"])
        conn.session = _FakeSession(conn.owner, conn.name)
        conn.adapters = [
            MCPToolAdapter(
                manager=self,
                owner=conn.owner,
                server_name=conn.name,
                original_name="ping",
                description="d",
                input_schema=None,
                tool_timeout=5,
            )
        ]
        if not ready.done():
            ready.set_result(None)
        await conn.shutdown.wait()

    monkeypatch.setattr(MCPConnectionManager, "_run_server", _fake_run_server)

    instance = MCPConnectionManager()
    instance._test_registry = registry  # type: ignore[attr-defined]
    instance._test_delay = connect_delay  # type: ignore[attr-defined]
    return instance


def _write_user_servers(owner: str, **urls: str) -> None:
    from deeptutor.services.mcp.user_config import save_user_server

    for name, url in urls.items():
        save_user_server(owner, name, MCPServerConfig(url=url))


@pytest.fixture(autouse=True)
def _offline_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    monkeypatch.setattr(
        "deeptutor.services.mcp.network.socket.getaddrinfo",
        lambda host, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )


@pytest.mark.asyncio
async def test_two_owners_with_the_same_server_name_stay_separate(
    manager: MCPConnectionManager,
) -> None:
    """The cross-tenant case: same name, two sessions, no crossover."""
    _write_user_servers("u_ada", notion="https://ada.example/mcp")
    _write_user_servers("u_bob", notion="https://bob.example/mcp")

    ada = await manager.ensure_scope("u_ada")
    bob = await manager.ensure_scope("u_bob")

    assert [tool.name for tool in ada] == ["mcp_notion_ping"]
    assert [tool.name for tool in bob] == ["mcp_notion_ping"]

    # The adapters carry their owner, and the call must reach that owner's
    # session — not whichever one a name-keyed lookup would find.
    assert (await ada[0].execute()).content == "u_ada/notion/ping"
    assert (await bob[0].execute()).content == "u_bob/notion/ping"

    await manager.shutdown()


@pytest.mark.asyncio
async def test_owner_tools_never_enter_the_process_registry(
    manager: MCPConnectionManager,
) -> None:
    """The registry is last-writer-wins by name; per-user tools must stay out."""
    _write_user_servers("u_ada", notion="https://ada.example/mcp")

    tools = await manager.ensure_scope("u_ada")

    assert tools, "the scope must have connected"
    registry = manager._test_registry  # type: ignore[attr-defined]
    assert registry.get("mcp_notion_ping") is None
    await manager.shutdown()


@pytest.mark.asyncio
async def test_a_stdio_entry_in_a_users_file_is_never_connected(
    manager: MCPConnectionManager,
) -> None:
    """The API refuses stdio, and so must the loader for a hand-edited file."""
    from deeptutor.services.mcp.user_config import user_mcp_path

    user_mcp_path("u_ada").write_text(
        '{"servers": {"local": {"command": "/bin/sh"}}}', encoding="utf-8"
    )

    assert await manager.ensure_scope("u_ada") == []
    await manager.shutdown()


@pytest.mark.asyncio
async def test_reload_scope_applies_a_change_immediately(
    manager: MCPConnectionManager,
) -> None:
    """Otherwise an account keeps talking to the server it just edited."""
    _write_user_servers("u_ada", one="https://one.example/mcp")
    assert len(await manager.ensure_scope("u_ada")) == 1

    _write_user_servers("u_ada", two="https://two.example/mcp")
    await manager.reload_scope("u_ada")

    assert {tool.provider_id for tool in manager.adapters_for("u_ada")} == {"one", "two"}
    await manager.shutdown()


@pytest.mark.asyncio
async def test_removing_a_server_disconnects_it(manager: MCPConnectionManager) -> None:
    from deeptutor.services.mcp.user_config import delete_user_server

    _write_user_servers("u_ada", one="https://one.example/mcp")
    await manager.ensure_scope("u_ada")

    delete_user_server("u_ada", "one")
    await manager.reload_scope("u_ada")

    assert manager.adapters_for("u_ada") == []
    await manager.shutdown()


@pytest.mark.asyncio
async def test_the_shared_scope_does_not_read_a_users_file(
    manager: MCPConnectionManager,
) -> None:
    _write_user_servers(SHARED_OWNER, sneaky="https://sneaky.example/mcp")
    assert await manager.ensure_scope(SHARED_OWNER) == []
    await manager.shutdown()


@pytest.mark.asyncio
async def test_an_idle_scope_is_dropped_when_another_arrives(
    manager: MCPConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every connected server is a live session in one process.

    A deployment with hundreds of accounts must not accumulate them, and the
    next turn for a dropped account simply reconnects.
    """
    from deeptutor.services.mcp import manager as manager_module

    monkeypatch.setattr(manager_module, "_SCOPE_IDLE_TTL_S", -1.0)
    _write_user_servers("u_ada", one="https://one.example/mcp")
    _write_user_servers("u_bob", two="https://two.example/mcp")

    await manager.ensure_scope("u_ada")
    await manager.ensure_scope("u_bob")

    assert manager.adapters_for("u_ada") == []
    assert len(manager.adapters_for("u_bob")) == 1
    await manager.shutdown()


@pytest.mark.asyncio
async def test_eviction_skips_a_scope_refreshed_while_waiting_for_its_lock(
    manager: MCPConnectionManager,
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    _write_user_servers("u_ada", one="https://one.example/mcp")
    _write_user_servers("u_bob", two="https://two.example/mcp")
    await manager.ensure_scope("u_ada")
    await manager.ensure_scope("u_bob")
    manager._scope_used["u_ada"] -= manager_module._SCOPE_IDLE_TTL_S + 1

    try:
        async with asyncio.TaskGroup() as tasks:
            # Ada's turn queues first. Bob still sees the old idle timestamp
            # when he selects Ada for eviction behind that turn.
            async with manager._lock_for("u_ada"):
                refresh = tasks.create_task(manager.ensure_scope("u_ada"))
                eviction = tasks.create_task(manager.ensure_scope("u_bob"))
                await asyncio.sleep(0)
                assert not eviction.done()

        (tool,) = refresh.result()
        assert (await tool.execute()).content == "u_ada/one/ping"
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_eviction_preserves_the_lock_for_queued_reloads(
    manager: MCPConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    _write_user_servers("u_ada", one="https://one.example/mcp")
    _write_user_servers("u_bob", two="https://two.example/mcp")
    await manager.ensure_scope("u_ada")
    monkeypatch.setattr(manager_module, "_SCOPE_IDLE_TTL_S", -1.0)

    disconnecting = asyncio.Event()
    finish_eviction = asyncio.Event()
    reloading = asyncio.Event()
    finish_reload = asyncio.Event()
    order: list[str] = []
    disconnect = manager._disconnect
    sync = manager._sync_to_config

    async def pause_eviction(conn: _ServerConnection) -> None:
        if conn.owner == "u_ada":
            disconnecting.set()
            await finish_eviction.wait()
        await disconnect(conn)

    async def track_reloads(config: MCPConfig, *, owner: str = SHARED_OWNER) -> None:
        if owner != "u_ada":
            await sync(config, owner=owner)
            return
        order.append("start")
        if not reloading.is_set():
            reloading.set()
            await finish_reload.wait()
        await sync(config, owner=owner)
        order.append("end")

    monkeypatch.setattr(manager, "_disconnect", pause_eviction)
    monkeypatch.setattr(manager, "_sync_to_config", track_reloads)
    try:
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            eviction = tasks.create_task(manager.ensure_scope("u_bob"))
            await disconnecting.wait()
            tasks.create_task(manager.reload_scope("u_ada"))
            await asyncio.sleep(0)  # Let the first reload queue on the eviction lock.
            finish_eviction.set()
            await eviction
            await reloading.wait()
            tasks.create_task(manager.reload_scope("u_ada"))
            await asyncio.sleep(0)  # Give the second reload an opportunity to acquire it.
            finish_reload.set()
    finally:
        finish_eviction.set()
        await manager.shutdown()

    assert order == ["start", "end", "start", "end"]


@pytest.mark.asyncio
async def test_the_scope_count_is_bounded(
    manager: MCPConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    monkeypatch.setattr(manager_module, "_MAX_OWNER_SCOPES", 2)
    for index in range(4):
        owner = f"u_{index}"
        _write_user_servers(owner, one=f"https://{index}.example/mcp")
        await manager.ensure_scope(owner)

    live = {owner for owner, _name in manager._connections}
    assert len(live) <= 2, live
    # The scope that just asked is always among the survivors.
    assert "u_3" in live
    await manager.shutdown()


@pytest.mark.asyncio
async def test_one_owners_slow_connect_does_not_serialise_another(
    manager: MCPConnectionManager,
) -> None:
    """A single manager-wide lock would make one cold scope everyone's stall.

    ``ensure_scope`` runs before the turn's first stream event, so a shared lock
    turns one slow third-party host into a hang for every account at once.
    """
    manager._test_delay["seconds"] = 0.25  # type: ignore[attr-defined]
    _write_user_servers("u_ada", one="https://one.example/mcp")
    _write_user_servers("u_bob", two="https://two.example/mcp")

    loop = asyncio.get_running_loop()
    started = loop.time()
    await asyncio.gather(manager.ensure_scope("u_ada"), manager.ensure_scope("u_bob"))
    elapsed = loop.time() - started

    # Serialised would be ~0.50s; concurrent ~0.25s. The midpoint keeps this
    # meaningful without being flaky on a loaded machine.
    assert elapsed < 0.40, f"per-owner connects serialised ({elapsed:.3f}s)"
    await manager.shutdown()


@pytest.mark.asyncio
async def test_shutdown_closes_every_scope(manager: MCPConnectionManager) -> None:
    _write_user_servers("u_ada", one="https://one.example/mcp")
    await manager.ensure_scope("u_ada")
    task = manager._connections[("u_ada", "one")].task
    assert task is not None and not task.done()

    await manager.shutdown()

    assert task.done()
    assert manager._connections == {}
    assert manager.adapters_for("u_ada") == []


class _BlockingSession:
    """Session whose call_tool pauses at a deterministic event barrier."""

    def __init__(self, *, text: str = "ok", exc: BaseException | None = None) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self._text = text
        self._exc = exc

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, object],
        progress_callback: object = None,
    ):
        from mcp import types

        self.started.set()
        await self.release.wait()
        if self._exc is not None:
            raise self._exc
        return types.CallToolResult(content=[types.TextContent(type="text", text=self._text)])


@pytest.mark.asyncio
async def test_eviction_rechecks_capacity_pressure_after_acquiring_lock(
    manager: MCPConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    monkeypatch.setattr(manager_module, "_MAX_OWNER_SCOPES", 2)
    _write_user_servers("u_ada", one="https://ada.example/mcp")
    _write_user_servers("u_bob", one="https://bob.example/mcp")
    _write_user_servers("u_carol", one="https://carol.example/mcp")

    (ada_tool,) = await manager.ensure_scope("u_ada")
    await manager.ensure_scope("u_bob")
    assert manager._scope_used["u_ada"] < manager._scope_used["u_bob"]

    try:
        async with asyncio.timeout(5):
            # Hold u_ada's lock so u_carol's capacity eviction passes its
            # pre-check and blocks on u_ada while u_bob is expired and removed,
            # relieving capacity pressure before u_ada's lock is granted.
            ada_lock = manager._lock_for("u_ada")
            waiting_on_ada = asyncio.Event()
            orig_lock_for = manager._lock_for

            def _track_lock(owner: str) -> asyncio.Lock:
                if owner == "u_ada":
                    waiting_on_ada.set()
                return orig_lock_for(owner)

            monkeypatch.setattr(manager, "_lock_for", _track_lock)
            async with ada_lock:
                eviction = asyncio.create_task(manager.ensure_scope("u_carol"))
                await waiting_on_ada.wait()
                await asyncio.sleep(0)
                assert not eviction.done()
                assert len(manager._scope_used) == 3

                manager._scope_used["u_bob"] -= manager_module._SCOPE_IDLE_TTL_S + 1
                await manager._evict_cold_scopes(keep="u_carol")
                assert ("u_bob", "one") not in manager._connections
                assert len(manager._scope_used) == 2

            await eviction

        assert ("u_ada", "one") in manager._connections
        assert (await ada_tool.execute()).content == "u_ada/one/ping"
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_idle_eviction_skips_active_call_and_reclaims_after_completion(
    manager: MCPConnectionManager,
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    _write_user_servers("u_ada", one="https://ada.example/mcp")
    _write_user_servers("u_bob", one="https://bob.example/mcp")
    (ada_tool,) = await manager.ensure_scope("u_ada")

    blocking = _BlockingSession(text="u_ada/done")
    manager._connections[("u_ada", "one")].session = blocking
    manager._scope_used["u_ada"] -= manager_module._SCOPE_IDLE_TTL_S + 1

    try:
        async with asyncio.timeout(5):
            call_task = asyncio.create_task(ada_tool.execute())
            await blocking.started.wait()
            assert manager._inflight_calls == {"u_ada": 1}

            await manager.ensure_scope("u_bob")
            assert ("u_ada", "one") in manager._connections

            blocking.release.set()
            result = await call_task
            assert result.success is True
            assert result.content == "u_ada/done"
            assert manager._inflight_calls == {}

            await manager.ensure_scope("u_bob")
            assert ("u_ada", "one") not in manager._connections
            assert "u_ada" not in manager._scope_used
    finally:
        blocking.release.set()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_eviction_skips_call_started_while_waiting_for_lock(
    manager: MCPConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    _write_user_servers("u_ada", one="https://ada.example/mcp")
    _write_user_servers("u_bob", one="https://bob.example/mcp")
    (ada_tool,) = await manager.ensure_scope("u_ada")
    await manager.ensure_scope("u_bob")

    blocking = _BlockingSession(text="u_ada/protected")
    manager._connections[("u_ada", "one")].session = blocking
    manager._scope_used["u_ada"] -= manager_module._SCOPE_IDLE_TTL_S + 1

    try:
        async with asyncio.timeout(5):
            ada_lock = manager._lock_for("u_ada")
            waiting_on_ada = asyncio.Event()
            orig_lock_for = manager._lock_for

            def _track_lock(owner: str) -> asyncio.Lock:
                if owner == "u_ada":
                    waiting_on_ada.set()
                return orig_lock_for(owner)

            monkeypatch.setattr(manager, "_lock_for", _track_lock)
            async with ada_lock:
                eviction = asyncio.create_task(manager.ensure_scope("u_bob"))
                await waiting_on_ada.wait()
                await asyncio.sleep(0)
                assert not eviction.done()

                call_task = asyncio.create_task(ada_tool.execute())
                await blocking.started.wait()
                assert manager._inflight_calls == {"u_ada": 1}

            await eviction
            assert ("u_ada", "one") in manager._connections

            blocking.release.set()
            result = await call_task
            assert result.success is True
            assert result.content == "u_ada/protected"
            assert manager._inflight_calls == {}
    finally:
        blocking.release.set()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_capacity_eviction_skips_busy_scopes_and_reclaims_when_idle(
    manager: MCPConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    monkeypatch.setattr(manager_module, "_MAX_OWNER_SCOPES", 2)
    for owner in ("u_ada", "u_bob", "u_carol", "u_dave"):
        _write_user_servers(owner, one=f"https://{owner}.example/mcp")

    (ada_tool,) = await manager.ensure_scope("u_ada")
    await manager.ensure_scope("u_bob")

    ada_session = _BlockingSession(text="ada-ok")
    carol_session = _BlockingSession(text="carol-ok")
    manager._connections[("u_ada", "one")].session = ada_session

    try:
        async with asyncio.timeout(5):
            # Oldest (u_ada) is busy; capacity eviction skips it and evicts u_bob.
            ada_call = asyncio.create_task(ada_tool.execute())
            await ada_session.started.wait()

            (carol_tool,) = await manager.ensure_scope("u_carol")
            assert {owner for owner, _ in manager._connections} == {"u_ada", "u_carol"}

            # Now all non-keep scopes are busy; capacity eviction skips all of them.
            manager._connections[("u_carol", "one")].session = carol_session
            carol_call = asyncio.create_task(carol_tool.execute())
            await carol_session.started.wait()

            await manager.ensure_scope("u_dave")
            assert {owner for owner, _ in manager._connections} == {"u_ada", "u_carol", "u_dave"}

            ada_session.release.set()
            carol_session.release.set()
            assert (await ada_call).success is True
            assert (await carol_call).success is True
            assert manager._inflight_calls == {}

            # Once idle again, the next eviction restores the scope bound.
            await manager.ensure_scope("u_dave")
            live = {owner for owner, _ in manager._connections}
            assert len(live) <= 2
            assert "u_dave" in live
    finally:
        ada_session.release.set()
        carol_session.release.set()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_inflight_count_never_leaks_on_error_timeout_or_cancellation(
    manager: MCPConnectionManager,
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    _write_user_servers("u_ada", one="https://ada.example/mcp")
    _write_user_servers("u_bob", one="https://bob.example/mcp")
    (ada_tool,) = await manager.ensure_scope("u_ada")
    conn = manager._connections[("u_ada", "one")]

    try:
        async with asyncio.timeout(5):
            # 1) Runtime exception
            err_session = _BlockingSession(exc=RuntimeError("boom"))
            err_session.release.set()
            conn.session = err_session
            err_result = await ada_tool.execute()
            assert err_result.success is False
            assert manager._inflight_calls == {}

            # 2) TimeoutError
            timeout_session = _BlockingSession(exc=asyncio.TimeoutError())
            timeout_session.release.set()
            conn.session = timeout_session
            timeout_result = await ada_tool.execute()
            assert timeout_result.success is False
            assert manager._inflight_calls == {}

            # 3) External task cancellation
            cancel_session = _BlockingSession()
            conn.session = cancel_session
            call_task = asyncio.create_task(ada_tool.execute())
            await cancel_session.started.wait()
            assert manager._inflight_calls == {"u_ada": 1}
            call_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await call_task
            assert manager._inflight_calls == {}

            # With zero leaked count, idle eviction reclaims u_ada normally.
            manager._scope_used["u_ada"] -= manager_module._SCOPE_IDLE_TTL_S + 1
            await manager.ensure_scope("u_bob")
            assert ("u_ada", "one") not in manager._connections
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_explicit_reload_and_shutdown_disconnect_immediately_despite_inflight_call(
    manager: MCPConnectionManager,
) -> None:
    from deeptutor.services.mcp.user_config import delete_user_server

    _write_user_servers("u_ada", one="https://ada.example/mcp")
    (ada_tool,) = await manager.ensure_scope("u_ada")
    blocking = _BlockingSession()
    manager._connections[("u_ada", "one")].session = blocking

    try:
        async with asyncio.timeout(5):
            # Explicit server deletion + reload_scope must never block on inflight calls.
            call_task = asyncio.create_task(ada_tool.execute())
            await blocking.started.wait()
            assert manager._inflight_calls == {"u_ada": 1}

            delete_user_server("u_ada", "one")
            await manager.reload_scope("u_ada")
            assert manager.adapters_for("u_ada") == []

            reload_result = await call_task
            assert reload_result.success is False
            assert manager._inflight_calls == {}

            # Explicit shutdown must also disconnect immediately despite inflight calls.
            _write_user_servers("u_ada", one="https://ada.example/mcp")
            (ada_tool_2,) = await manager.ensure_scope("u_ada")
            blocking_2 = _BlockingSession()
            manager._connections[("u_ada", "one")].session = blocking_2

            call_task_2 = asyncio.create_task(ada_tool_2.execute())
            await blocking_2.started.wait()
            assert manager._inflight_calls == {"u_ada": 1}

            await manager.shutdown()
            assert manager._connections == {}

            shutdown_result = await call_task_2
            assert shutdown_result.success is False
            assert manager._inflight_calls == {}
    finally:
        blocking.release.set()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_eviction_detaches_atomically_and_signals_remaining_servers_on_cancel(
    manager: MCPConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.mcp import manager as manager_module

    _write_user_servers(
        "u_ada",
        one="https://one.example/mcp",
        two="https://two.example/mcp",
    )
    _write_user_servers("u_bob", one="https://bob.example/mcp")
    await manager.ensure_scope("u_ada")

    conn_one = manager._connections[("u_ada", "one")]
    conn_two = manager._connections[("u_ada", "two")]
    assert conn_one.task is not None and conn_two.task is not None
    manager._scope_used["u_ada"] -= manager_module._SCOPE_IDLE_TTL_S + 1

    disconnecting_first = asyncio.Event()
    finish_first = asyncio.Event()
    original_disconnect = manager._disconnect

    async def pause_first_disconnect(conn: _ServerConnection) -> None:
        if conn.owner == "u_ada" and not disconnecting_first.is_set():
            disconnecting_first.set()
            await finish_first.wait()
        await original_disconnect(conn)

    monkeypatch.setattr(manager, "_disconnect", pause_first_disconnect)

    try:
        async with asyncio.timeout(5):
            eviction = asyncio.create_task(manager.ensure_scope("u_bob"))
            await disconnecting_first.wait()

            # Before the first disconnect finishes, every connection for u_ada is
            # already detached so neither closing nor sibling servers can be reused.
            assert ("u_ada", "one") not in manager._connections
            assert ("u_ada", "two") not in manager._connections
            assert "u_ada" not in manager._scope_used

            res_one = await manager.call_tool_result("u_ada", "one", "ping", {}, timeout=5)
            res_two = await manager.call_tool_result("u_ada", "two", "ping", {}, timeout=5)
            assert res_one.success is False
            assert "not connected" in res_one.content
            assert res_two.success is False
            assert "not connected" in res_two.content
            assert manager._inflight_calls == {}

            # Cancelling eviction mid-disconnect must still signal shutdown on
            # every detached connection so no server task is stranded.
            eviction.cancel()
            with pytest.raises(asyncio.CancelledError):
                await eviction

            assert conn_one.shutdown.is_set()
            assert conn_two.shutdown.is_set()
            await asyncio.gather(conn_one.task, conn_two.task)
    finally:
        finish_first.set()
        await manager.shutdown()

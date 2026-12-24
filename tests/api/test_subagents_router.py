"""API tests for the subagents router (detect / connect / list / disconnect).

Built on a standalone app with a fake KB manager and a stubbed detector, so it
exercises the HTTP contract without spawning a real CLI or touching the data
tree (mirrors test_knowledge_router's isolation).
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover - optional dependency in lightweight envs
    FastAPI = None
    TestClient = None

pytestmark = pytest.mark.skipif(
    FastAPI is None or TestClient is None, reason="fastapi not installed"
)

if FastAPI is not None and TestClient is not None:
    subagents_module = importlib.import_module("deeptutor.api.routers.subagents")
else:  # pragma: no cover
    subagents_module = None


class _FakeKBManager:
    def __init__(self) -> None:
        self.kbs: dict[str, dict] = {}

    def list_knowledge_bases(self) -> list[str]:
        return sorted(self.kbs)

    def get_metadata(self, name: str | None = None) -> dict:
        return dict(self.kbs.get(name or "", {}))

    def register_subagent_connection(
        self, name, agent_kind, *, cwd="", partner_id="", description=""
    ):
        if name in self.kbs:
            raise ValueError(f"A knowledge base named '{name}' already exists.")
        entry = {
            "path": name,
            "type": "subagent",
            "agent_kind": agent_kind,
            "cwd": cwd,
            "partner_id": partner_id,
            "description": description or f"Connected subagent: {name}",
        }
        self.kbs[name] = entry
        return entry

    def delete_knowledge_base(self, name, confirm=False):
        self.kbs.pop(name, None)
        return True


@pytest.fixture
def client(monkeypatch, tmp_path):
    manager = _FakeKBManager()
    monkeypatch.setattr(subagents_module, "account_kb_manager", lambda: manager)
    monkeypatch.setattr(
        subagents_module,
        "list_backend_kinds",
        lambda: ["claude_code", "codex", "grok", "hermes", "hermes_remote", "partner"],
    )
    monkeypatch.setattr("deeptutor.services.rag.linked_kb.assert_path_allowed", lambda p: Path(p))
    # Isolate settings persistence to a temp file — the PUT path otherwise
    # writes the developer's real data/user/settings/subagent.json.
    monkeypatch.setattr(
        "deeptutor.services.subagent.config._settings_path",
        lambda: tmp_path / "subagent.json",
    )

    async def fake_detect():
        from deeptutor.services.subagent.types import DetectResult

        return [
            DetectResult("claude_code", "Claude Code", available=True, version="2.x"),
            DetectResult("codex", "Codex", available=False, detail="not installed"),
        ]

    monkeypatch.setattr(subagents_module, "detect_all", fake_detect)

    app = FastAPI()
    app.include_router(subagents_module.router, prefix="/api/subagents")
    # Settings PUT is admin-gated; bypass the auth dependency for the contract test.
    app.dependency_overrides[subagents_module.require_admin] = lambda: None
    return TestClient(app)


def test_detect_reports_backends(client):
    res = client.get("/api/subagents/detect")
    assert res.status_code == 200
    backends = {b["kind"]: b for b in res.json()["backends"]}
    assert backends["claude_code"]["available"] is True
    assert backends["codex"]["available"] is False


def test_connect_list_and_disconnect_roundtrip(client, tmp_path):
    created = client.post(
        "/api/subagents/connections",
        json={"name": "MyClaude", "agent_kind": "claude_code", "cwd": str(tmp_path)},
    )
    assert created.status_code == 200
    assert created.json()["agent_kind"] == "claude_code"

    listed = client.get("/api/subagents/connections").json()["connections"]
    assert len(listed) == 1
    assert listed[0]["name"] == "MyClaude"
    assert listed[0]["agent_kind"] == "claude_code"
    assert listed[0]["cwd"] == str(tmp_path)

    gone = client.delete("/api/subagents/connections/MyClaude")
    assert gone.status_code == 200
    assert client.get("/api/subagents/connections").json()["connections"] == []


def test_connections_stay_in_account_library_inside_workspace(client, monkeypatch, tmp_path):
    def fail_current_manager():
        raise AssertionError("connected agents must not use the workspace KB store")

    monkeypatch.setattr(subagents_module, "current_kb_manager", fail_current_manager, raising=False)
    from deeptutor.services.workspace.context import WorkspaceScope, workspace_context

    scope = WorkspaceScope("ws-research", tmp_path, tmp_path / "workspace")
    with workspace_context(scope):
        created = client.post(
            "/api/subagents/connections",
            json={"name": "WorkspaceClaude", "agent_kind": "claude_code"},
        )

    assert created.status_code == 200
    listed = client.get("/api/subagents/connections").json()["connections"]
    assert [item["name"] for item in listed] == ["WorkspaceClaude"]


def test_connect_rejects_unknown_kind(client):
    res = client.post(
        "/api/subagents/connections",
        json={"name": "X", "agent_kind": "bogus"},
    )
    assert res.status_code == 400


def test_grok_connection_and_settings_roundtrip(client):
    created = client.post(
        "/api/subagents/connections",
        json={"name": "MyGrok", "agent_kind": "grok", "cwd": "/tmp"},
    )
    assert created.status_code == 200
    assert created.json()["agent_kind"] == "grok"
    saved = client.put(
        "/api/subagents/settings",
        json={"backends": {"grok": {"model": "custom-model", "effort": "high"}}},
    )
    assert saved.status_code == 200
    config = client.get("/api/subagents/settings").json()["backends"]["grok"]
    assert config["permission_mode"] == "dontAsk"
    assert config["model"] == "custom-model" and config["effort"] == "high"
    assert client.get("/api/subagents/connections").json()["connections"][0]["agent_kind"] == "grok"
    assert client.delete("/api/subagents/connections/MyGrok").status_code == 200
    assert client.get("/api/subagents/connections").json()["connections"] == []


def test_connect_remote_backend_does_not_persist_a_local_cwd(client):
    created = client.post(
        "/api/subagents/connections",
        json={
            "name": "RemoteHermes",
            "agent_kind": "hermes_remote",
            "cwd": "/private/path-that-must-not-cross-the-boundary",
        },
    )
    assert created.status_code == 200
    assert created.json()["cwd"] == ""


def test_partners_cannot_be_registered_as_subagents(client):
    response = client.post(
        "/api/subagents/connections",
        json={"name": "Paul", "agent_kind": "partner", "partner_id": "paul"},
    )
    assert response.status_code == 400
    assert client.get("/api/subagents/connections").json()["connections"] == []


def test_disconnect_unknown_is_404(client):
    res = client.delete("/api/subagents/connections/nope")
    assert res.status_code == 404


def test_backend_options_endpoint_shape(client, monkeypatch):
    from deeptutor.services.subagent import models as models_mod
    from deeptutor.services.subagent.models import BackendOptions, ModelOption

    async def fake_options():
        return [
            BackendOptions(
                kind="codex",
                display_name="Codex",
                available=True,
                version="0.x",
                default_model="gpt-5.5",
                models=[ModelOption("gpt-5.5", "GPT-5.5", "medium", ["low", "medium", "high"])],
                efforts=["low", "medium", "high"],
                allow_custom_model=True,
                synced_at="2026-06-17T00:00:00Z",
            )
        ]

    # The route imports list_backend_options lazily from the models module.
    monkeypatch.setattr(models_mod, "list_backend_options", fake_options)

    res = client.get("/api/subagents/backends/options")
    assert res.status_code == 200
    backends = res.json()["backends"]
    assert backends[0]["kind"] == "codex"
    assert backends[0]["default_model"] == "gpt-5.5"
    assert backends[0]["models"][0]["efforts"] == ["low", "medium", "high"]
    assert backends[0]["synced_at"] == "2026-06-17T00:00:00Z"


def test_message_connection_streams_and_persists(client, monkeypatch, tmp_path):
    # Connect, then message the agent directly: the run streams as NDJSON and the
    # backend session id is remembered (keyed by chat session + connection).
    client.post(
        "/api/subagents/connections",
        json={"name": "MyClaude", "agent_kind": "claude_code"},
    )

    from deeptutor.services.subagent import sessions as sess
    from deeptutor.services.subagent.types import ConsultResult, SubagentEvent

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "sessions.json")

    class _FakeBackend:
        kind = "claude_code"

        async def consult(
            self, message, *, on_event, cwd, session_id, config, images=None, partner_id=None
        ):
            await on_event(SubagentEvent(kind="text", text="hi", meta={"merge_id": "txt:m:0"}))
            return ConsultResult(final_text="hi", session_id="sess-9", success=True, event_count=1)

    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: _FakeBackend())

    res = client.post(
        "/api/subagents/connections/MyClaude/message",
        json={"chat_session_id": "chatA", "message": "hello"},
    )
    assert res.status_code == 200
    lines = [json.loads(line) for line in res.text.splitlines() if line.strip()]

    # The user's own message heads the exchange.
    assert lines[0] == {"channel": "user_question", "text": "hello"}
    # The agent's event carries a sidebar-namespaced merge id.
    assert any(
        line.get("channel") == "text" and line.get("merge_id") == "side:txt:m:0" for line in lines
    )
    # The final line reports the session id, now persisted for the next turn.
    assert lines[-1]["done"] is True and lines[-1]["session_id"] == "sess-9"
    assert sess.get_session(sess.session_key("chatA", "MyClaude")) == "sess-9"


def test_message_connection_reuses_remembered_session_cwd_and_respects_explicit_and_roots(
    client, monkeypatch, tmp_path
):
    client.post(
        "/api/subagents/connections",
        json={"name": "MyHermes", "agent_kind": "hermes"},
    )
    client.post(
        "/api/subagents/connections",
        json={"name": "ExplicitHermes", "agent_kind": "hermes", "cwd": str(tmp_path / "explicit")},
    )

    from deeptutor.services.subagent import sessions as sess
    from deeptutor.services.subagent.types import ConsultResult

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "sessions.json")
    session_dir = str(tmp_path / "outputs" / "chat" / "chatB")
    sess.remember_session(
        sess.session_key("chatB", "MyHermes"),
        "hermes-s1",
        kind="hermes",
        cwd=session_dir,
    )
    sess.remember_session(
        sess.session_key("chatB", "ExplicitHermes"),
        "hermes-s2",
        kind="hermes",
        cwd=session_dir,
    )

    seen_cwd: list[str | None] = []

    class _FakeBackend:
        kind = "hermes"

        async def consult(
            self, message, *, on_event, cwd, session_id, config, images=None, partner_id=None
        ):
            seen_cwd.append(cwd)
            return ConsultResult(final_text="ok", session_id=session_id, success=True)

    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: _FakeBackend())

    # Empty connection cwd reuses the remembered session cwd.
    res = client.post(
        "/api/subagents/connections/MyHermes/message",
        json={"chat_session_id": "chatB", "message": "follow up"},
    )
    assert res.status_code == 200
    assert seen_cwd == [session_dir]

    # Explicit connection cwd takes precedence over a remembered cwd.
    seen_cwd.clear()
    res_explicit = client.post(
        "/api/subagents/connections/ExplicitHermes/message",
        json={"chat_session_id": "chatB", "message": "follow up"},
    )
    assert res_explicit.status_code == 200
    assert seen_cwd == [str(tmp_path / "explicit")]

    # Allowed-root violation fails closed without invoking the backend.
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setenv("DEEPTUTOR_SUBAGENT_ALLOWED_ROOTS", str(allowed))
    seen_cwd.clear()
    res_blocked = client.post(
        "/api/subagents/connections/MyHermes/message",
        json={"chat_session_id": "chatB", "message": "blocked"},
    )
    assert res_blocked.status_code == 200
    lines = [json.loads(line) for line in res_blocked.text.splitlines() if line.strip()]
    assert any(line.get("channel") == "error" for line in lines)
    assert lines[-1] == {"done": True, "success": False}
    assert seen_cwd == []


@pytest.mark.asyncio
async def test_sidebar_reads_remembered_cwd_inside_session_lock(monkeypatch, tmp_path):
    """A sidebar request waiting behind a fresh consult must read the cwd
    recorded by that consult inside session_lock rather than overwriting it
    with an empty pre-lock snapshot."""
    import asyncio

    from deeptutor.core.context import (
        TurnRuntimeContext,
        UnifiedContext,
        WorkspaceRuntimeContext,
    )
    from deeptutor.services.subagent.types import ConsultResult, SubagentEvent
    from tests.capabilities.test_subagent_capability import (
        _consult_calls,
        _dispatch_consults,
        _wait_for_contention,
        _watch_session_lock,
    )

    class _CwdRecordingBackend:
        kind = "claude_code"

        def __init__(self) -> None:
            self.in_flight = 0
            self.max_in_flight = 0
            self.second_entered = asyncio.Event()
            self.chat_entered = asyncio.Event()
            self.chat_release = asyncio.Event()
            self.calls: list[tuple[str | None, str | None]] = []

        async def consult(self, question, *, on_event, cwd=None, session_id=None, config=None, **_):
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            if self.in_flight >= 2:
                self.second_entered.set()
            self.calls.append((cwd, session_id))
            if question.startswith("from-chat"):
                self.chat_entered.set()
                await asyncio.wait_for(self.chat_release.wait(), timeout=2.0)
            sid = session_id or "sess-lock-1"
            await on_event(SubagentEvent(kind="result", text="ok"))
            self.in_flight -= 1
            return ConsultResult(final_text="ok", session_id=sid, success=True, event_count=1)

    backend = _CwdRecordingBackend()
    sess = _setup_cross_entry_subagent(monkeypatch, tmp_path, backend)
    waiter_queued = _watch_session_lock(monkeypatch, sess)

    turn_dir = tmp_path / "outputs" / "chat" / "chat-lock" / "turn-1"
    session_dir = str(turn_dir.parent)

    async def run_chat():
        ctx = UnifiedContext(
            user_message="hi",
            knowledge_bases=["MyClaude"],
            session_id="chat-lock",
            runtime=TurnRuntimeContext(
                subagent_consult_budget=2,
                workspace=WorkspaceRuntimeContext(
                    output_dir=str(turn_dir),
                    logical_output_dir="outputs/chat/chat-lock/turn-1",
                ),
            ),
        )
        return await _dispatch_consults(ctx, _consult_calls("from-chat"))

    async def run_sidebar():
        resp = await subagents_module.message_connection(
            "MyClaude",
            subagents_module.SubagentMessageRequest(
                chat_session_id="chat-lock", message="from-sidebar"
            ),
        )
        return [chunk async for chunk in resp.body_iterator]

    t_chat = asyncio.create_task(run_chat())
    await asyncio.wait_for(backend.chat_entered.wait(), timeout=2.0)
    t_side = asyncio.create_task(run_sidebar())
    await _wait_for_contention(waiter_queued, backend.second_entered)
    assert waiter_queued.is_set() and backend.in_flight == 1
    backend.chat_release.set()
    await asyncio.wait_for(asyncio.gather(t_chat, t_side), timeout=2.0)

    assert backend.max_in_flight == 1
    assert backend.calls == [(session_dir, None), (session_dir, "sess-lock-1")]
    assert sess.get_session_cwd(sess.session_key("chat-lock", "MyClaude")) == session_dir


def test_message_connection_unknown_is_404(client):
    res = client.post(
        "/api/subagents/connections/nope/message",
        json={"chat_session_id": "x", "message": "hi"},
    )
    assert res.status_code == 404


def test_backend_sync_endpoint(client, monkeypatch):
    from deeptutor.services.subagent import models as models_mod
    from deeptutor.services.subagent.models import BackendOptions, ModelOption

    async def fake_sync(kind):
        return BackendOptions(
            kind=kind,
            display_name="Claude Code",
            available=True,
            models=[ModelOption("opus", "Opus 4.8 · 1M context", efforts=["high"])],
            efforts=["high"],
            allow_custom_model=True,
            synced_at="2026-06-17T00:00:00Z",
        )

    monkeypatch.setattr(models_mod, "sync_backend_options", fake_sync)

    res = client.post("/api/subagents/backends/claude_code/sync")
    assert res.status_code == 200
    body = res.json()
    assert body["kind"] == "claude_code"
    assert body["models"][0]["slug"] == "opus"
    assert body["synced_at"] == "2026-06-17T00:00:00Z"

    # Unknown backend is rejected.
    assert client.post("/api/subagents/backends/bogus/sync").status_code == 400


def test_non_admin_options_skip_account_catalogs(client, monkeypatch, tmp_path):
    from deeptutor.multi_user.models import CurrentUser, UserScope
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.subagent import models as models_mod
    from deeptutor.services.subagent.models import BackendOptions

    seen_flags: list[bool] = []

    async def fake_options(*, include_account_catalogs: bool = True):
        seen_flags.append(include_account_catalogs)
        return [
            BackendOptions(
                kind="antigravity",
                display_name="Antigravity CLI",
                available=True,
                version="1.5.15",
                models=[],
                efforts=["low", "medium", "high", "xhigh", "max"],
                allow_custom_model=True,
                catalog_source="none",
            )
        ]

    monkeypatch.setattr(models_mod, "list_backend_options", fake_options)
    reader = CurrentUser(
        id="u_reader",
        username="reader",
        role="user",
        scope=UserScope(kind="user", user_id="u_reader", root=tmp_path / "reader"),
    )
    with user_context(reader):
        res = client.get("/api/subagents/backends/options")
    assert res.status_code == 200
    assert seen_flags == [False]


def test_settings_put_merges_per_field_and_backend(client):
    # Save one field for claude_code …
    r1 = client.put(
        "/api/subagents/settings",
        json={"backends": {"claude_code": {"model": "opus"}}},
    )
    assert r1.status_code == 200
    # … then another field — the first must survive the merge.
    r2 = client.put(
        "/api/subagents/settings",
        json={"backends": {"claude_code": {"effort": "high"}}},
    )
    cc = r2.json()["backends"]["claude_code"]
    assert cc["model"] == "opus" and cc["effort"] == "high"

    # Saving the OTHER backend must not clobber claude_code.
    r3 = client.put(
        "/api/subagents/settings",
        json={"backends": {"codex": {"sandbox": "read-only"}}},
    )
    body = r3.json()
    assert body["backends"]["claude_code"]["model"] == "opus"
    assert body["backends"]["codex"]["sandbox"] == "read-only"

    # Updating only the budget must leave the backends intact.
    r4 = client.put("/api/subagents/settings", json={"consult_budget": 7})
    body = r4.json()
    assert body["consult_budget"] == 7
    assert body["backends"]["claude_code"]["model"] == "opus"


def _setup_cross_entry_subagent(monkeypatch, tmp_path, backend):
    from deeptutor.services.subagent import sessions as sess

    manager = _FakeKBManager()
    manager.register_subagent_connection("MyClaude", "claude_code")
    monkeypatch.setattr(subagents_module, "account_kb_manager", lambda: manager)
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_metadata",
        lambda ref: manager.get_metadata(ref),
    )
    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "sessions.json")
    monkeypatch.setattr(
        "deeptutor.services.subagent.config._settings_path",
        lambda: tmp_path / "subagent.json",
    )
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)
    return sess


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["chat", "sidebar"])
async def test_sidebar_and_chat_share_session_serialization(monkeypatch, tmp_path, first):
    """Chat consult_subagent and sidebar message_connection share one session
    coordinator in both start orders."""
    import asyncio

    from deeptutor.core.context import TurnRuntimeContext, UnifiedContext
    from tests.capabilities.test_subagent_capability import (
        _consult_calls,
        _ControlledBackend,
        _dispatch_consults,
        _wait_for_contention,
        _watch_session_lock,
    )

    first_prompt = "from-chat" if first == "chat" else "from-sidebar"
    backend = _ControlledBackend()
    first_entered, first_release = backend.gate(first_prompt)
    sess = _setup_cross_entry_subagent(monkeypatch, tmp_path, backend)
    waiter_queued = _watch_session_lock(monkeypatch, sess)

    async def run_chat():
        ctx = UnifiedContext(
            user_message="hi",
            knowledge_bases=["MyClaude"],
            session_id="chat-cross",
            runtime=TurnRuntimeContext(subagent_consult_budget=2),
        )
        return await _dispatch_consults(ctx, _consult_calls("from-chat"))

    async def run_sidebar():
        resp = await subagents_module.message_connection(
            "MyClaude",
            subagents_module.SubagentMessageRequest(
                chat_session_id="chat-cross", message="from-sidebar"
            ),
        )
        return [chunk async for chunk in resp.body_iterator]

    t_first = asyncio.create_task(run_chat() if first == "chat" else run_sidebar())
    await asyncio.wait_for(first_entered.wait(), timeout=2.0)
    t_second = asyncio.create_task(run_sidebar() if first == "chat" else run_chat())
    await _wait_for_contention(waiter_queued, backend.second_entered)
    assert waiter_queued.is_set() and backend.in_flight == 1
    first_release.set()
    await asyncio.wait_for(asyncio.gather(t_first, t_second), timeout=2.0)

    expected_second = "from-sidebar" if first == "chat" else "from-chat"
    assert backend.max_in_flight == 1
    assert backend.calls == [(first_prompt, None), (expected_second, "sess-1")]
    assert sess.get_session(sess.session_key("chat-cross", "MyClaude")) == "sess-1"
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_sidebar_closed_after_first_frame_cancels_waiting_consult(monkeypatch, tmp_path):
    """Closing the sidebar stream immediately after the first user_question frame
    must cancel the queued backend task before it can run."""
    import asyncio

    from deeptutor.core.context import TurnRuntimeContext, UnifiedContext
    from tests.capabilities.test_subagent_capability import (
        _consult_calls,
        _ControlledBackend,
        _dispatch_consults,
        _wait_for_contention,
        _watch_session_lock,
    )

    backend = _ControlledBackend()
    chat_entered, chat_release = backend.gate("chat-1")
    sess = _setup_cross_entry_subagent(monkeypatch, tmp_path, backend)
    waiter_queued = _watch_session_lock(monkeypatch, sess)

    ctx = UnifiedContext(
        user_message="hi",
        knowledge_bases=["MyClaude"],
        session_id="chat-close",
        runtime=TurnRuntimeContext(subagent_consult_budget=2),
    )
    chat_task = asyncio.create_task(_dispatch_consults(ctx, _consult_calls("chat-1")))
    await asyncio.wait_for(chat_entered.wait(), timeout=2.0)

    resp = await subagents_module.message_connection(
        "MyClaude",
        subagents_module.SubagentMessageRequest(chat_session_id="chat-close", message="side-abort"),
    )
    iterator = resp.body_iterator
    assert json.loads(await anext(iterator)) == {"channel": "user_question", "text": "side-abort"}
    await _wait_for_contention(waiter_queued, backend.second_entered)
    await iterator.aclose()

    chat_release.set()
    await asyncio.wait_for(chat_task, timeout=2.0)
    assert backend.calls == [("chat-1", None)]
    assert getattr(sess, "_session_locks", {}) == {}

    resp2 = await subagents_module.message_connection(
        "MyClaude",
        subagents_module.SubagentMessageRequest(chat_session_id="chat-close", message="side-ok"),
    )
    lines = [json.loads(c) async for c in resp2.body_iterator]
    assert lines[-1]["done"] is True
    assert backend.calls == [("chat-1", None), ("side-ok", "sess-1")]

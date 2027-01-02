"""API tests for the subagents router (detect / connect / list / disconnect).

Built on a standalone app with a fake KB manager and a stubbed detector, so it
exercises the HTTP contract without spawning a real CLI or touching the data
tree (mirrors test_knowledge_router's isolation).
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import sys
import unicodedata
import uuid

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
    _UNSET = object()

    def __init__(self) -> None:
        self.kbs: dict[str, dict] = {}

    def list_knowledge_bases(self) -> list[str]:
        return sorted(self.kbs)

    def get_metadata(self, name: str | None = None) -> dict:
        return dict(self.kbs.get(name or "", {}))

    def register_subagent_connection(
        self, name, agent_kind, *, cwd="", partner_id="", description=""
    ):
        from deeptutor.services.subagent.sessions import forget_connection

        canonical = unicodedata.normalize("NFC", name)
        if canonical in self.kbs:
            raise ValueError(f"A knowledge base named '{canonical}' already exists.")
        entry = {
            "name": canonical,
            "path": canonical,
            "type": "subagent",
            "agent_kind": agent_kind,
            "cwd": cwd,
            "partner_id": partner_id,
            "connection_id": uuid.uuid4().hex,
            "description": description or f"Connected subagent: {canonical}",
        }
        self.kbs[canonical] = entry
        forget_connection(canonical)
        return entry

    def delete_knowledge_base(
        self,
        name,
        confirm=False,
        *,
        expected_type=None,
        expected_connection_id=_UNSET,
    ):
        from deeptutor.services.subagent.sessions import forget_connection

        entry = self.kbs.get(name)
        if entry is None:
            raise ValueError(f"Knowledge base not found: {name}")
        if expected_type is not None and entry.get("type") != expected_type:
            raise ValueError(f"Knowledge base not found: {name}")
        if (
            expected_connection_id is not self._UNSET
            and entry.get("connection_id") != expected_connection_id
        ):
            raise ValueError(f"Knowledge base not found: {name}")
        self.kbs.pop(name, None)
        if entry.get("type") == "subagent":
            forget_connection(name)
        return True


@pytest.fixture
def client(monkeypatch, tmp_path):
    manager = _FakeKBManager()
    monkeypatch.setattr(subagents_module, "account_kb_manager", lambda: manager)
    monkeypatch.setattr(
        subagents_module,
        "list_backend_kinds",
        lambda: ["claude_code", "codex", "grok", "hermes_remote", "kimi", "partner"],
    )
    monkeypatch.setattr("deeptutor.services.rag.linked_kb.assert_path_allowed", lambda p: Path(p))
    # Isolate settings and session persistence to temp files — tests must never
    # touch the developer's real data/user/settings/*.json.
    monkeypatch.setattr(
        "deeptutor.services.subagent.config._settings_path",
        lambda: tmp_path / "subagent.json",
    )
    monkeypatch.setattr(
        "deeptutor.services.subagent.sessions._path",
        lambda: tmp_path / "subagent_sessions.json",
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


def test_message_connection_unknown_is_404(client):
    res = client.post(
        "/api/subagents/connections/nope/message",
        json={"chat_session_id": "x", "message": "hi"},
    )
    assert res.status_code == 404


@pytest.mark.parametrize(
    ("returncode", "error"),
    [
        (0, None),
        (1, "kimi exited with code 1"),
        (75, "kimi exited with code 75 (transient provider error)"),
    ],
)
def test_kimi_message_reports_exit_status_after_assistant_text(
    client, monkeypatch, returncode, error
):
    from deeptutor.services.subagent.kimi import KimiBackend

    text = "I started working on it."
    line = json.dumps({"role": "assistant", "content": text})
    script = f"print({line!r}, flush=True); raise SystemExit({returncode})"
    monkeypatch.setattr(
        KimiBackend, "_build_command", lambda *args, **kwargs: [sys.executable, "-c", script]
    )

    created = client.post(
        "/api/subagents/connections", json={"name": "MyKimi", "agent_kind": "kimi"}
    )
    assert created.status_code == 200
    response = client.post("/api/subagents/connections/MyKimi/message", json={"message": "hello"})
    assert response.status_code == 200
    lines = [json.loads(line) for line in response.text.splitlines()]

    expected_events = [
        {"channel": "user_question", "text": "hello"},
        {"channel": "text", "text": text},
    ]
    if error:
        expected_events.append({"channel": "error", "text": error})
    assert lines[:-1] == expected_events
    assert lines[-1]["done"] is True
    assert lines[-1]["success"] is (error is None)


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


def _setup_real_manager_subagent(monkeypatch, tmp_path, backend):
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "sessions.json")
    monkeypatch.setattr(
        "deeptutor.services.subagent.config._settings_path",
        lambda: tmp_path / "subagent.json",
    )
    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    monkeypatch.setattr(subagents_module, "account_kb_manager", lambda: manager)
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_metadata",
        lambda ref: manager.get_metadata(ref),
    )
    monkeypatch.setattr("deeptutor.services.subagent.get_backend", lambda kind: backend)
    return manager, sess


def test_real_manager_connection_id_and_unicode_roundtrip(monkeypatch, tmp_path):
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "sessions.json")
    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    entry = manager.register_subagent_connection("Cafe\u0301", "claude_code")
    assert entry["path"] == "Caf\u00e9"
    assert entry["connection_id"]
    meta = manager.get_metadata("Caf\u00e9")
    assert meta["connection_id"] == entry["connection_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("preseed", [False, True])
async def test_sidebar_disconnect_during_inflight_consult_does_not_resurrect_session(
    monkeypatch, tmp_path, preseed
):
    """Disconnecting while a sidebar consult is in flight (first-ever or resumed)
    must not resurrect the cleared session mapping or advertise the dead id."""
    import asyncio

    from tests.capabilities.test_subagent_capability import _ControlledBackend

    backend = _ControlledBackend()
    entered, release = backend.gate("in-flight")
    manager, sess = _setup_real_manager_subagent(monkeypatch, tmp_path, backend)
    entry = manager.register_subagent_connection("MyClaude", "claude_code")
    skey = sess.session_key("chat-disc", "MyClaude")
    if preseed:
        sess.remember_session(
            skey,
            "sess-old",
            kind="claude_code",
            connection="MyClaude",
            connection_id=entry["connection_id"],
        )

    async def run_sidebar():
        resp = await subagents_module.message_connection(
            "MyClaude",
            subagents_module.SubagentMessageRequest(
                chat_session_id="chat-disc", message="in-flight"
            ),
        )
        return [json.loads(c) async for c in resp.body_iterator]

    task = asyncio.create_task(run_sidebar())
    await asyncio.wait_for(entered.wait(), timeout=2.0)

    deleted = await subagents_module.delete_connection("MyClaude")
    assert deleted == {"status": "disconnected", "name": "MyClaude"}
    assert sess.get_session(skey) is None

    release.set()
    frames = await asyncio.wait_for(task, timeout=2.0)
    assert frames[-1] == {"done": True, "success": True, "session_id": ""}
    assert sess.get_session(skey) is None
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_disconnect_and_same_name_reconnect_aba_isolated(monkeypatch, tmp_path):
    """After disconnect + immediate same-name reconnect, an in-flight consult from
    the old connection must not poison the new connection's session mapping."""
    import asyncio

    from tests.capabilities.test_subagent_capability import _ControlledBackend

    backend = _ControlledBackend()
    old_entered, old_release = backend.gate("from-old")
    manager, sess = _setup_real_manager_subagent(monkeypatch, tmp_path, backend)
    old_entry = manager.register_subagent_connection("MyClaude", "claude_code")
    skey = sess.session_key("chat-aba", "MyClaude")
    sess.remember_session(
        skey,
        "sess-old",
        kind="claude_code",
        connection="MyClaude",
        connection_id=old_entry["connection_id"],
    )

    async def run_sidebar(msg: str):
        resp = await subagents_module.message_connection(
            "MyClaude",
            subagents_module.SubagentMessageRequest(chat_session_id="chat-aba", message=msg),
        )
        return [json.loads(c) async for c in resp.body_iterator]

    t_old = asyncio.create_task(run_sidebar("from-old"))
    await asyncio.wait_for(old_entered.wait(), timeout=2.0)

    await subagents_module.delete_connection("MyClaude")
    new_entry = manager.register_subagent_connection("MyClaude", "codex")
    assert new_entry["connection_id"] != old_entry["connection_id"]

    t_new = asyncio.create_task(run_sidebar("from-new"))
    old_release.set()
    old_frames, new_frames = await asyncio.wait_for(asyncio.gather(t_old, t_new), timeout=2.0)

    assert old_frames[-1] == {"done": True, "success": True, "session_id": ""}
    assert new_frames[-1] == {"done": True, "success": True, "session_id": "sess-1"}
    assert backend.calls == [("from-old", "sess-old"), ("from-new", None)]
    assert sess.get_session(skey, expected_connection_id=new_entry["connection_id"]) == "sess-1"
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_queued_sidebar_consult_fails_cleanly_after_disconnect(monkeypatch, tmp_path):
    """A sidebar consult queued on session_lock when the connection is disconnected
    must fail cleanly without invoking backend.consult or resurrecting the session."""
    import asyncio

    from tests.capabilities.test_subagent_capability import (
        _ControlledBackend,
        _wait_for_contention,
        _watch_session_lock,
    )

    backend = _ControlledBackend()
    first_entered, first_release = backend.gate("first")
    manager, sess = _setup_real_manager_subagent(monkeypatch, tmp_path, backend)
    manager.register_subagent_connection("MyClaude", "claude_code")
    waiter_queued = _watch_session_lock(monkeypatch, sess)

    async def run_sidebar(msg: str):
        resp = await subagents_module.message_connection(
            "MyClaude",
            subagents_module.SubagentMessageRequest(chat_session_id="chat-q", message=msg),
        )
        return [json.loads(c) async for c in resp.body_iterator]

    t1 = asyncio.create_task(run_sidebar("first"))
    await asyncio.wait_for(first_entered.wait(), timeout=2.0)
    t2 = asyncio.create_task(run_sidebar("queued"))
    await _wait_for_contention(waiter_queued, backend.second_entered)

    await subagents_module.delete_connection("MyClaude")
    first_release.set()
    frames1, frames2 = await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2.0)

    assert frames1[-1] == {"done": True, "success": True, "session_id": ""}
    assert any(f.get("channel") == "error" for f in frames2)
    assert frames2[-1] == {"done": True, "success": False}
    assert backend.calls == [("first", None)]
    assert sess.get_session(sess.session_key("chat-q", "MyClaude")) is None
    assert getattr(sess, "_session_locks", {}) == {}


@pytest.mark.asyncio
async def test_concurrent_delete_and_generic_kb_delete_preserve_replacement(monkeypatch, tmp_path):
    """Delayed dedicated/generic DELETEs must not remove a same-name replacement,
    generic KB deletion invalidates subagent sessions, and cancelled DELETE still
    invalidates once the worker commits deletion."""
    import asyncio

    from fastapi import HTTPException

    from deeptutor.api.routers import knowledge as knowledge_router
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.subagent import sessions as sess

    monkeypatch.setattr(sess, "_path", lambda: tmp_path / "sessions.json")
    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    monkeypatch.setattr(subagents_module, "account_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router, "_writable_kb", lambda kb_name: (manager, kb_name, None))

    # 1. Generic KB deletion invalidates subagent sessions; ordinary KB delete does not.
    e1 = manager.register_subagent_connection("MyClaude", "claude_code")
    skey = sess.session_key("chat-gen", "MyClaude")
    sess.remember_session(skey, "sid-1", connection="MyClaude", connection_id=e1["connection_id"])
    gen_before = sess.connection_generation("MyClaude")
    res = knowledge_router._delete_kb("MyClaude")
    assert "deleted" in res["message"]
    assert sess.get_session(skey) is None
    assert sess.connection_generation("MyClaude") == gen_before + 1

    # 2. Delayed conditional DELETE cannot delete a replacement connection.
    e2 = manager.register_subagent_connection("MyClaude", "claude_code")
    assert manager.delete_knowledge_base(
        "MyClaude",
        confirm=True,
        expected_type="subagent",
        expected_connection_id=e2["connection_id"],
    )
    e3 = manager.register_subagent_connection("MyClaude", "codex")
    with pytest.raises(ValueError, match="not found"):
        manager.delete_knowledge_base(
            "MyClaude",
            confirm=True,
            expected_type="subagent",
            expected_connection_id=e2["connection_id"],
        )
    assert manager.get_metadata("MyClaude")["connection_id"] == e3["connection_id"]

    # 2b. Delayed ordinary-KB / disappeared-KB generic deletion via router cannot
    # delete a same-name replacement subagent (even when get_metadata() saw {}).
    orig_get_meta = manager.get_metadata
    monkeypatch.setattr(manager, "get_metadata", lambda _name: {})
    with pytest.raises(HTTPException) as exc_info:
        knowledge_router._delete_kb("MyClaude")
    assert exc_info.value.status_code == 404
    monkeypatch.setattr(manager, "get_metadata", orig_get_meta)
    assert manager.get_metadata("MyClaude")["connection_id"] == e3["connection_id"]

    # 3. Cancelled DELETE coroutine still invalidates after worker commits deletion.
    import threading

    skey3 = sess.session_key("chat-cancel", "MyClaude")
    sess.remember_session(skey3, "sid-3", connection="MyClaude", connection_id=e3["connection_id"])
    worker_started = asyncio.Event()
    allow_worker_commit = threading.Event()
    worker_done = threading.Event()
    loop = asyncio.get_running_loop()
    orig_delete = manager.delete_knowledge_base

    def slow_delete(*args, **kwargs):
        loop.call_soon_threadsafe(worker_started.set)
        assert allow_worker_commit.wait(timeout=2.0)
        try:
            return orig_delete(*args, **kwargs)
        finally:
            worker_done.set()

    monkeypatch.setattr(manager, "delete_knowledge_base", slow_delete)
    del_task = asyncio.create_task(subagents_module.delete_connection("MyClaude"))
    await asyncio.wait_for(worker_started.wait(), timeout=2.0)
    del_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await del_task
    # Release the worker thread only after cancellation is confirmed; deletion
    # must still complete and invalidate the cleared session.
    allow_worker_commit.set()
    assert await asyncio.to_thread(worker_done.wait, 2.0)
    assert sess.get_session(skey3) is None

    # 4. Registry _save OSError after connect still prevents new connection from
    # consuming leftover persisted session (via connection_id mismatch).
    sess.remember_session(skey3, "sid-leftover", connection="MyClaude", connection_id="old-id")
    orig_save = sess._save
    monkeypatch.setattr(sess, "_save", lambda _d: (_ for _ in ()).throw(OSError("disk full")))
    e4 = manager.register_subagent_connection("MyClaude", "claude_code")
    monkeypatch.setattr(sess, "_save", orig_save)
    assert sess.get_session(skey3, expected_connection_id=e4["connection_id"]) is None

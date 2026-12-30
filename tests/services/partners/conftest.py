"""Fixtures for the partners service suite — isolate all paths under tmp_path.

Also holds the scripted-orchestrator scaffolding every runtime-level test
needs: a partner turn is a chat-loop run, and the tests care about what the
runner does with the loop's events, not about the loop itself.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from deeptutor.core.stream import StreamEvent


@pytest.fixture
def partners_root(tmp_path, monkeypatch) -> Path:
    """Redirect the admin workspace (and multi-user roots) under ``tmp_path``.

    Everything the partners layer touches resolves through
    ``deeptutor.multi_user.paths`` — the partners data dir is anchored at the
    admin workspace root and partner scopes are synthetic ``UserScope``s — so
    patching that module covers the partners layer itself.

    ``identity`` is a second front, and patching ``paths`` does *not* reach it:
    it binds ``AUTH_DIR = SYSTEM_ROOT / "auth"`` at import, so a later
    ``setattr`` on ``paths.SYSTEM_ROOT`` leaves its module-level file constants
    pointing at the real ``data/system/auth/``. Any test that saves a user was
    therefore writing into the developer's own account store, and reading it
    back — which made the outcome depend on who already had an account there,
    since the first account in a store is force-promoted to admin.
    """
    from deeptutor.multi_user import identity, paths

    project_root = tmp_path
    admin_root = (project_root / "data").resolve()
    monkeypatch.setattr(paths, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(paths, "ADMIN_WORKSPACE_ROOT", admin_root)
    monkeypatch.setattr(paths, "USERS_ROOT", admin_root / "users")
    monkeypatch.setattr(paths, "SYSTEM_ROOT", admin_root / "system")
    monkeypatch.setattr(paths, "_path_services", {})

    auth_dir = admin_root / "system" / "auth"
    monkeypatch.setattr(identity, "AUTH_DIR", auth_dir)
    monkeypatch.setattr(identity, "USERS_FILE", auth_dir / "users.json")
    monkeypatch.setattr(identity, "SECRET_FILE", auth_dir / "auth_secret")
    monkeypatch.setattr(identity, "LEGACY_USERS_FILE", project_root / "legacy_users.json")
    monkeypatch.setattr(identity, "LEGACY_SECRET_FILE", project_root / "legacy_secret")

    admin_root.mkdir(parents=True, exist_ok=True)
    # Workspace-aware services now resolve the authenticated account before
    # its content scope. Keep those lookups inside this test's temporary root
    # too, rather than falling through to the process-wide PathService.
    with paths.user_context(paths.local_admin_user()):
        yield admin_root / "partners"


class _FakeOrchestrator:
    """Yields a scripted event sequence instead of running the chat loop."""

    script: list[StreamEvent] = []
    # Optional queue of per-turn scripts; when non-empty, each handle() call
    # pops the next one (lets tests model a failed turn + a backup retry).
    scripts: list[list[StreamEvent]] = []
    seen_contexts: list[Any] = []
    activated_selections: list[Any] = []
    # The memory root in effect while the turn runs — proves the partner reads
    # the owner's (admin) memory via memory_path_service_override, not its own.
    seen_memory_roots: list[Any] = []

    def __init__(self) -> None:
        pass

    async def handle(self, context):
        from deeptutor.services.memory.paths import memory_root

        type(self).seen_contexts.append(context)
        type(self).seen_memory_roots.append(memory_root())
        script = type(self).scripts.pop(0) if type(self).scripts else type(self).script
        for event in script:
            yield event


@pytest.fixture
def fake_orchestrator(monkeypatch):
    import deeptutor.runtime.orchestrator as orch_mod
    from deeptutor.services.model_selection import runtime as selection_runtime

    _FakeOrchestrator.script = []
    _FakeOrchestrator.scripts = []
    _FakeOrchestrator.seen_contexts = []
    _FakeOrchestrator.activated_selections = []
    _FakeOrchestrator.seen_memory_roots = []
    monkeypatch.setattr(orch_mod, "ChatOrchestrator", _FakeOrchestrator)

    def _record_activate(selection):
        from types import SimpleNamespace

        _FakeOrchestrator.activated_selections.append(selection)
        return (SimpleNamespace(binding="openai", model="test-model"), None)

    monkeypatch.setattr(selection_runtime, "activate_llm_selection", _record_activate)
    monkeypatch.setattr(selection_runtime, "reset_llm_selection", lambda token: None)
    return _FakeOrchestrator


@pytest.fixture
def owner(partners_root):
    from deeptutor.multi_user import identity, paths
    from deeptutor.services.partners.interaction import actor_for_account

    identity.save_user("root", "dummy", "admin")
    actor = actor_for_account(identity.save_user("alice", "dummy", "user")["id"])
    with paths.user_context(actor):
        yield actor


@pytest.fixture
def runner(owner):
    from deeptutor.partners.bus.queue import MessageBus
    from deeptutor.services.companion.identities import get_or_create_companion
    from deeptutor.services.partners.runtime import PartnerRunner

    companion = get_or_create_companion(owner)
    companion.config.language = "zh"
    return PartnerRunner(companion.partner_id, companion.config, MessageBus())


@pytest_asyncio.fixture
async def model(monkeypatch):
    """只替换外部模型端点，用流式分块驱动完整执行引擎。"""
    from deeptutor.services.llm.config import (
        LLMConfig,
        reset_scoped_llm_config,
        set_scoped_llm_config,
    )
    from tests.agents.chat.test_agent_loop import _llm_chunk, _ScriptedChatClient

    client = None

    def script(*rounds):
        nonlocal client
        client = _ScriptedChatClient(
            [[_llm_chunk(**chunk) for chunk in chunks] for chunks in rounds]
        )
        monkeypatch.setattr(
            "deeptutor.runtime.agentic.chain_client.build_chain_client",
            lambda *args, **kwargs: client,
        )
        return client

    # 原生 TypeScript 直接请求模型，用本机 HTTP 端点复用同一组流式响应。
    server = None
    config = LLMConfig(model="gpt-test", api_key="test")
    if os.environ.get("DEEPTUTOR_CHAT_ENGINE") == "typescript-native":
        from aiohttp import web
        from aiohttp.test_utils import TestServer

        async def completions(request):
            stream = await client.chat.completions.create(**await request.json())
            events = [f"data: {json.dumps(chunk, default=vars)}\n\n" async for chunk in stream]
            return web.Response(
                text="".join(events) + "data: [DONE]\n\n", content_type="text/event-stream"
            )

        app = web.Application()
        app.router.add_post("/v1/chat/completions", completions)
        server = TestServer(app)
        await server.start_server()
        config.base_url = str(server.make_url("/v1"))
        config.context_window = 128_000

    token = set_scoped_llm_config(config)
    try:
        yield script
    finally:
        reset_scoped_llm_config(token)
        if server is not None:
            await server.close()


@pytest.fixture
def daily(owner, runner, monkeypatch):
    from datetime import datetime, timezone

    from deeptutor.services.companion import module_service
    from deeptutor.services.companion.contracts import Trigger
    from deeptutor.services.companion.management import AgreementRequest, manage_agreement
    from tests.services.companion.conftest import Clock, local_ms

    clock = Clock(local_ms(2026, 12, 7, 19, 59))
    scheduler = module_service.create_scheduler(now_ms=clock)
    monkeypatch.setattr(module_service, "_scheduler", scheduler)
    item = manage_agreement(
        AgreementRequest(
            action="create",
            content="按我的错题出一道线性代数题",
            frequency="daily",
            timezone="Asia/Shanghai",
            at="20:00",
        )
    )
    clock.advance(minutes=1)
    assert scheduler.timers.fire_due() == 1
    event = scheduler.queue.claim_next(runner.partner_id)
    assert event is not None
    scheduled = datetime.fromtimestamp(event.scheduled_at_ms / 1000, timezone.utc)
    return Trigger(
        event.event_id,
        "agreement_due",
        runner.partner_id,
        owner.id,
        item["agreement_id"],
        event.payload["content"],
        scheduled,
        scheduled,
    )


def tool_round(name, arguments="{}", content=""):
    return [
        {
            "content": content,
            "tool_calls": [{"name": name, "id": f"call-{name}", "arguments": arguments}],
            "finish_reason": "tool_calls",
        }
    ]

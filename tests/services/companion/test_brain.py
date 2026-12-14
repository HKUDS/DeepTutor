"""Real-runner regression tests for the A4 proactive companion brain.

The brain delegates to the shared candidate pipeline
(``deeptutor.services.partners.companion_runtime.generate_candidate``), which
runs a real ``PartnerRunner.run_proactive`` inside the verified owner's
``user_context``. These tests drive that full path with a scripted model
endpoint (no real LLM):

* a background trigger (ambient user is NOT the owner) still succeeds;
* the model request exposes only the proactive read tools;
* the proactive turn leaves the conversation history untouched.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path

import pytest
import pytest_asyncio

from deeptutor.multi_user import identity, paths
from deeptutor.multi_user.context import get_current_user
from deeptutor.multi_user.models import CurrentUser
from deeptutor.services.companion.brain import (
    ProactiveCompanionBrain,
    get_companion_brain,
)
from deeptutor.services.companion.contracts import (
    COMPANION_SESSION_KEY,
    AgreementSchedule,
    AgreementSpec,
    Trigger,
    agreement_event_id,
)
from deeptutor.services.companion.identities import get_or_create_companion
from deeptutor.services.companion.module_service import get_scheduler, reset_scheduler
from deeptutor.services.llm.config import (
    LLMConfig,
    reset_scoped_llm_config,
    set_scoped_llm_config,
)
from deeptutor.services.partners.interaction import actor_for_account, session_store_for
from deeptutor.services.partners.proactive import CandidateError


@pytest.fixture
def partners_root(tmp_path, monkeypatch) -> Path:
    """Isolate accounts, paths and the companion store under ``tmp_path``."""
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
    with paths.user_context(paths.local_admin_user()):
        identity.save_user("root", "dummy", "admin")
        yield admin_root / "partners"


@pytest.fixture
def owner(partners_root: Path) -> CurrentUser:  # noqa: ARG001
    """A real (non-admin) user with a companion; no ambient owner context."""
    record = identity.save_user("alice", "dummy", "user")
    actor = actor_for_account(record["id"])
    with paths.user_context(actor):
        get_or_create_companion(actor)
    return actor


@pytest.fixture
def due(owner: CurrentUser, partners_root: Path) -> Trigger:  # noqa: ARG001
    """One valid ``agreement_due`` trigger owned by ``owner``."""
    reset_scheduler()
    try:
        spec = AgreementSpec(
            "复习线性代数",
            AgreementSchedule("daily", "Asia/Shanghai", local_time="20:00"),
        )
        with paths.user_context(owner):
            agreement = (
                get_scheduler()
                .agreements.create(owner.id, spec, companion_id=f"companion-{owner.id}")
                .agreement
            )
        scheduled = datetime.fromtimestamp(agreement.next_run_at_ms / 1000, timezone.utc)
        yield Trigger(
            agreement_event_id(agreement.agreement_id, agreement.next_run_at_ms),
            "agreement_due",
            f"companion-{owner.id}",
            owner.id,
            agreement.agreement_id,
            spec.content,
            scheduled,
            scheduled,
        )
    finally:
        reset_scheduler()


@pytest_asyncio.fixture
async def model(monkeypatch):
    """Replace only the external model endpoint with a scripted stream client."""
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


@pytest.mark.asyncio
async def test_background_candidate_runs_in_owner_context_and_returns_reply(owner, due, model):
    client = model([{"content": "矩阵的秩是阶梯形中非零行的数量。", "finish_reason": "stop"}])

    # The scheduler runs in the background: the ambient user is the local admin,
    # not the companion owner. The candidate must enter the owner's context itself.
    assert get_current_user().id != owner.id

    result = await get_companion_brain()(due, is_current=lambda: True)

    assert (result.outcome, result.content) == (
        "reply",
        "矩阵的秩是阶梯形中非零行的数量。",
    )
    assert client.call_count == 1


@pytest.mark.asyncio
async def test_background_request_restricts_tools_to_proactive_reads(owner, due, model):
    client = model([{"content": "来一道关于矩阵的秩的题。", "finish_reason": "stop"}])

    result = await get_companion_brain()(due, is_current=lambda: True)

    assert result.outcome == "reply"
    tools = {tool["function"]["name"] for tool in client.calls[0]["tools"]}
    assert tools == {"partner_read"}
    assert tools.isdisjoint({"write_note", "learning_update", "cron"})


@pytest.mark.asyncio
async def test_background_turn_does_not_add_conversation_history(owner, due, model):
    store = session_store_for(f"companion-{owner.id}", owner)
    store.append(COMPANION_SESSION_KEY, "user", "以前的问题")
    store.append(COMPANION_SESSION_KEY, "assistant", "以前的回答")
    before = store.messages(COMPANION_SESSION_KEY, limit=200)

    model([{"content": "今天复习矩阵的秩。", "finish_reason": "stop"}])
    result = await get_companion_brain()(due, is_current=lambda: True)

    assert result.outcome == "reply"
    after = store.messages(COMPANION_SESSION_KEY, limit=200)
    assert [(row["role"], row["content"]) for row in after] == [
        ("user", "以前的问题"),
        ("assistant", "以前的回答"),
    ]
    assert len(after) == len(before) == 2


@pytest.mark.asyncio
async def test_validity_check_supersedes_without_a_model_call(owner, due, model):
    client = model([{"content": "不应出现", "finish_reason": "stop"}])

    result = await get_companion_brain()(due, is_current=lambda: False)

    assert (result.outcome, result.content) == ("superseded", None)
    assert client.call_count == 0


@pytest.mark.asyncio
async def test_model_failure_raises_for_scheduler_retry(owner, due, model):
    model()  # no scripted reply: the model endpoint fails

    with pytest.raises(CandidateError) as excinfo:
        await get_companion_brain()(due, is_current=lambda: True)

    assert getattr(excinfo.value, "retryable", None) is not False


def test_get_companion_brain_is_a_scheduler_candidate_callable():
    brain = get_companion_brain()
    assert isinstance(brain, ProactiveCompanionBrain)
    assert callable(brain)

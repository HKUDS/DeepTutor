"""Account consult settings and new conversation admission."""

import json
from types import SimpleNamespace

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from deeptutor.api.routers import settings
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import TurnRuntimeManager
from deeptutor.services.settings import chat_consult as consult
from deeptutor.services.settings import interface_settings
from deeptutor.services.settings.chat_consult import ChatConsultSettings


@pytest.fixture
def account(tmp_path, monkeypatch):
    path = tmp_path / "interface.json"
    path.write_text('{"theme":"system"}', encoding="utf8")
    monkeypatch.setattr(settings, "_settings_file", lambda: path)
    monkeypatch.setattr(interface_settings, "_interface_settings_file", lambda: path)
    monkeypatch.setattr(consult, "account_agents", lambda: {"account:kb:code": "code"})
    monkeypatch.setattr(consult, "partner_choices", lambda: {"p": "Tutor"})
    return path


@pytest.mark.parametrize(
    "bad",
    [
        {"subagent_consult_budget": 0},
        {"subagent_consult_budget": 13},
        {"subagent_consult_budget": 1.5},
        {"subagent_consult_budget": True},
        {"knowledge_bases": ["a", "b"]},
        {"knowledge_bases": ["a"], "consult_partner_id": "p"},
    ],
)
def test_single_target_and_runtime_bounds(bad):
    with pytest.raises(ValidationError):
        ChatConsultSettings.model_validate(bad)


def test_account_validation_and_revocation(account, monkeypatch):
    for bad in ({"knowledge_bases": ["account:kb:docs"]}, {"consult_partner_id": "foreign"}):
        with pytest.raises(HTTPException) as error:
            settings.update_chat_consult(ChatConsultSettings.model_validate(bad))
        assert error.value.status_code == 422
    saved = ChatConsultSettings(consult_partner_id="p", subagent_consult_budget=12)
    settings.update_chat_consult(saved)
    assert json.loads(account.read_text(encoding="utf8"))["theme"] == "system"
    monkeypatch.setattr(consult, "partner_choices", lambda: {})
    data = settings.get_chat_consult()
    assert data["settings"] == saved and data["partners"] == {}
    with pytest.raises(RuntimeError, match="unavailable"):
        consult.resolve_consult({}, {}, consult.read_defaults())
    with pytest.raises(RuntimeError, match="unavailable"):
        consult.resolve_consult({"consult_partner_id": "p"}, {}, consult.read_defaults())
    settings.update_chat_consult(ChatConsultSettings())
    assert consult.read_defaults().consult_partner_id is None


def test_agent_preserves_sources_and_manual_choice(account, monkeypatch):
    defaults = ChatConsultSettings(knowledge_bases=["account:kb:code"], subagent_consult_budget=1)
    settings.update_chat_consult(defaults)
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_metadata",
        lambda ref: {"type": "subagent", "agent_kind": "codex"} if ref != "docs" else None,
    )
    payload = {"knowledge_bases": ["docs"]}
    consult.resolve_consult(payload, {}, consult.read_defaults())
    assert payload == {"knowledge_bases": ["docs", "account:kb:code"], "subagent_consult_budget": 1}
    for manual in (
        {"knowledge_bases": ["other"]},
        {"consult_partner_id": ""},
        {"consult_partner_id": "p"},
        {"answer_by": "partner:p"},
        {"partner_discussion_group_id": "group"},
    ):
        turn = {**manual, "subagent_consult_budget": 7}
        consult.resolve_consult(turn, {}, defaults)
        assert turn == {**manual, "subagent_consult_budget": 7}
    monkeypatch.setattr(consult, "account_agents", lambda: {})
    with pytest.raises(RuntimeError, match="unavailable"):
        consult.resolve_consult({}, {}, defaults)
    with pytest.raises(RuntimeError, match="unavailable"):
        consult.resolve_consult(
            {"knowledge_bases": ["code"], "consult_partner_id": ""}, {}, defaults
        )


@pytest.mark.asyncio
async def test_first_turn_freezes_defaults_even_with_reserved_id(account, tmp_path, monkeypatch):
    class FakeOrchestrator:
        async def handle(self, context):
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="ok")
            yield StreamEvent(type=StreamEventType.DONE, source="chat")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr("deeptutor.runtime.orchestrator.ChatOrchestrator", FakeOrchestrator)
    store = SQLiteSessionStore(tmp_path / "consult.db")
    runtime = TurnRuntimeManager(store)
    settings.update_chat_consult(
        ChatConsultSettings(consult_partner_id="p", subagent_consult_budget=3)
    )
    session = await store.ensure_session()
    sid = session["id"]

    async def run(**extra):
        _, turn = await runtime.start_turn({"session_id": sid, "content": "hi", **extra})
        async for _ in runtime.subscribe_turn(turn["id"], after_seq=0):
            pass
        detail = await store.get_session_with_messages(sid)
        user = next(m for m in reversed(detail["messages"]) if m["role"] == "user")
        return detail["preferences"], user["metadata"]["request_snapshot"]

    prefs, snapshot = await run()
    assert prefs["consult_partner_id"] == snapshot["consultPartnerId"] == "p"
    assert prefs["subagent_consult_budget"] == snapshot["subagentConsultBudget"] == 3
    settings.update_chat_consult(ChatConsultSettings(subagent_consult_budget=9))
    monkeypatch.setattr(consult, "read_defaults", lambda: pytest.fail("reread account defaults"))
    prefs, snapshot = await run()
    assert snapshot["consultPartnerId"] == "p" and snapshot["subagentConsultBudget"] == 3
    prefs, snapshot = await run(consult_partner_id="", subagent_consult_budget=4)
    assert prefs["consult_partner_id"] == "" and prefs["subagent_consult_budget"] == 4
    _, snapshot = await run()
    assert not snapshot.get("consultPartnerId") and snapshot["subagentConsultBudget"] == 4

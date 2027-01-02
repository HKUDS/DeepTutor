"""Workspace-scoped overrides for the first ordinary chat turn."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import settings, workspace
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.multi_user.paths import user_context
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_runtime import TurnRuntimeManager
from deeptutor.services.settings import chat_consult
from deeptutor.services.settings.chat_consult import ChatConsultSettings
from deeptutor.services.workspace import WorkspaceError
from tests.services.workspace.test_data_scope import account as account


@pytest.fixture
def choices(account, monkeypatch):
    monkeypatch.setattr(chat_consult, "account_agents", lambda: {"account:kb:bot": "bot"})
    monkeypatch.setattr(
        chat_consult, "partner_choices", lambda: {"coach": "Coach", "other": "Other"}
    )
    monkeypatch.setattr(chat_consult, "persona_choices", lambda: ["teacher", "peer"])
    monkeypatch.setattr(
        chat_consult,
        "read_defaults",
        lambda: ChatConsultSettings(consult_partner_id="coach", subagent_consult_budget=6),
    )
    return account


def test_create_update_reset_and_general(choices):
    app = FastAPI()
    app.include_router(workspace.settings_router, prefix="/workspace")
    app.include_router(settings.router, prefix="/settings")
    url = "/workspace/registrations"
    with TestClient(app) as client:
        created = client.post(
            url, json={"name": "Algebra", "chat_defaults": {"consult": {}, "persona": "teacher"}}
        )
        assert created.status_code == 200, created.text
        key = created.json()["workspace"]["workspace_id"]

        def read(workspace_id):
            result = client.get("/settings/chat-consult", params={"workspace_id": workspace_id})
            assert result.status_code == 200, result.text
            return result.json()

        algebra = read(key)
        assert algebra["persona"] == "teacher"
        assert algebra["settings"] == {
            "consult_partner_id": None,
            "knowledge_bases": [],
            "subagent_consult_budget": 6,
        }
        assert read("")["settings"]["consult_partner_id"] == "coach"
        assert client.patch(f"{url}/{key}", json={"instructions": "Welcome"}).is_success
        assert read(key) == algebra
        for invalid in (
            {"consult": {"consult_partner_id": "missing"}},
            {"persona": "unknown"},
            {"consult": {"knowledge_bases": ["account:kb:bot"], "consult_partner_id": "other"}},
            {"subagent_consult_budget": 13},
            {"subagent_consult_budget": 0},
        ):
            assert client.patch(f"{url}/{key}", json={"chat_defaults": invalid}).status_code in (
                400,
                422,
            )
        assert read(key) == algebra
        assert client.patch(f"{url}/{key}", json={"chat_defaults": {}}).is_success
        assert read(key) == read("")
        general = choices.general_binding().workspace_id
        assert client.patch(
            f"{url}/{general}", json={"chat_defaults": {"subagent_consult_budget": 2}}
        ).is_success
        assert read("")["settings"]["subagent_consult_budget"] == 2
        assert read(key)["settings"]["subagent_consult_budget"] == 6
        assert (
            client.get("/settings/chat-consult").json()["settings"]["subagent_consult_budget"] == 6
        )


def test_owner_scope_and_restricted_agents(choices, tmp_path):
    item = choices.create_workspace(
        "A", chat_defaults={"consult": {"knowledge_bases": ["account:kb:bot"]}}
    )
    key = item["workspace_id"]
    other = CurrentUser("other", "other", "admin", UserScope("admin", "other", tmp_path / "other"))
    with user_context(other):
        assert choices.workspace_chat_defaults(key) == {}
        with pytest.raises(WorkspaceError):
            choices.update_workspace(key, chat_defaults={"persona": "peer"})
    choices.update_workspace(key, resources={"knowledge_bases": []})
    view = settings.get_chat_consult(key)
    assert not view["agents"]
    assert view["settings"].knowledge_bases == ["account:kb:bot"]
    assert view["settings"].consult_partner_id is None
    with pytest.raises(WorkspaceError, match="Agent unavailable"):
        choices.update_workspace(key, chat_defaults=item["chat_defaults"])
    choices.update_workspace(key, archived=True)
    for blocked in (key, choices.system_binding().workspace_id):
        with pytest.raises(WorkspaceError):
            choices.update_workspace(blocked, chat_defaults={})


@pytest.mark.asyncio
async def test_defaults_frozen_on_admission_and_manual_choices_win(choices, tmp_path, monkeypatch):
    store = SQLiteSessionStore(tmp_path / "sessions.sqlite3")
    runtime = TurnRuntimeManager(store)
    captured = []

    async def run(execution):
        captured.append(execution.payload)
        await store.update_turn_status(execution.turn_id, "completed")

    monkeypatch.setattr(runtime, "_run_turn", run)
    key = choices.create_workspace(
        "A",
        chat_defaults={
            "persona": "teacher",
            "consult": {"consult_partner_id": "other"},
            "subagent_consult_budget": 3,
        },
    )["workspace_id"]

    async def start(**kwargs):
        session, turn = await runtime.start_turn(
            {
                "content": "test",
                "workspace_id": key,
                "language": "en",
                "auto_route": False,
                "knowledge_bases": [],
                **kwargs,
            }
        )
        await runtime._executions[turn["id"]].task
        payload = captured[-1]
        return session["id"], (
            payload["persona"],
            payload.get("consult_partner_id") or "",
            payload["subagent_consult_budget"],
        )

    sid, first = await start()
    assert first == ("teacher", "other", 3)
    assert (await start(persona="peer", consult_partner_id="coach", subagent_consult_budget=9))[
        1
    ] == ("peer", "coach", 9)
    assert (await start(persona="", consult_partner_id=""))[1] == ("", "", 3)
    choices.update_workspace(key, chat_defaults={"persona": "", "consult": {}})
    assert (await start(session_id=sid))[1] == first
    assert (await start())[1] == ("", "", 6)
    choices.update_workspace(key, chat_defaults={"subagent_consult_budget": 2})
    assert (await start())[1] == ("", "coach", 2)


def test_revoked_persona_and_partner_are_reported_without_account_substitution(
    choices, monkeypatch
):
    key = choices.create_workspace(
        "A", chat_defaults={"persona": "peer", "consult": {"consult_partner_id": "other"}}
    )["workspace_id"]
    monkeypatch.setattr(chat_consult, "partner_choices", lambda: {"coach": "Coach"})
    monkeypatch.setattr(chat_consult, "persona_choices", lambda: ["teacher"])
    view = settings.get_chat_consult(key)
    assert view["persona"] == "peer" and not view["persona_available"]
    assert view["settings"].consult_partner_id == "other"
    assert "other" not in view["partners"]


@pytest.mark.asyncio
async def test_guardian_managed_workspaces_cannot_set_consult_overrides(monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(
        workspace, "_capabilities", lambda: {"manage_workspaces": True, "manage_resources": False}
    )
    defaults = {"consult": {"consult_partner_id": "coach"}}
    with pytest.raises(HTTPException) as create:
        await workspace.create_workspace(
            workspace.CreateWorkspacePayload(name="Study", chat_defaults=defaults)
        )
    with pytest.raises(HTTPException) as update:
        await workspace.update_registered_workspace(
            "ws_1", workspace.UpdateWorkspacePayload(chat_defaults=defaults)
        )
    assert create.value.status_code == update.value.status_code == 403

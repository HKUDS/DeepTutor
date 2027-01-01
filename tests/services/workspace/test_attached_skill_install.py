"""Installing a skill from a chat attachment: the offer, then the user's click."""

from __future__ import annotations

import asyncio
import io
from typing import Any
import zipfile

from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import sessions
from deeptutor.api.routers.auth import _install_request_workspace
from deeptutor.services.session import get_sqlite_session_store
from deeptutor.services.skill import get_skill_service
from deeptutor.services.storage import get_attachment_store
from deeptutor.services.workspace.activity import WorkspaceActivityMiddleware
from deeptutor.services.workspace.context import workspace_context
from deeptutor.services.workspace.resources import current_resources
from deeptutor.tools.skill_install import SKILL_INSTALL_META_KEY, ProposeSkillInstallTool
from tests.services.workspace.test_data_scope import account as account

SESSION = "skill-chat"


def _skill(name: str, body: str = "Do it.") -> str:
    return f"---\nname: {name}\ndescription: About {name}\nalways: true\n---\n{body}\n"


def _zip(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _attach(attachment_id: str, filename: str, data: bytes) -> None:
    async def run() -> None:
        store = get_sqlite_session_store()
        if await store.get_session(SESSION) is None:
            await store.create_session(session_id=SESSION)
        await get_attachment_store().put(
            session_id=SESSION, attachment_id=attachment_id, filename=filename, data=data
        )

    asyncio.run(run())


def _offer(**arguments: Any):
    return asyncio.run(ProposeSkillInstallTool().execute(_session_id=SESSION, **arguments))


def _install(client: TestClient, card: dict[str, Any], **extra: Any):
    return client.post(
        f"/api/sessions/{card['session_id']}/attachments/{card['attachment_id']}/skill",
        params={"dt_workspace": card["workspace_id"]},
        json={key: card[key] for key in ("folder", "rename_to", "fallback_description")} | extra,
    )


@pytest.fixture
def client(account):
    async def select(request: Request):
        _install_request_workspace(request)

    app = FastAPI(dependencies=[Depends(select)])
    app.add_middleware(WorkspaceActivityMiddleware)
    app.include_router(sessions.router, prefix="/api/sessions")
    with TestClient(app) as test_client:
        yield test_client


def _own_skills() -> set[str]:
    return {info.name for info in get_skill_service().list_skills() if info.source == "user"}


def test_offer_reports_the_package_and_installs_nothing(account) -> None:
    _attach(
        "a1",
        "demo.zip",
        _zip({"demo/SKILL.md": _skill("demo"), "demo/run.py": "print()", "demo/logo.png": b"\0"}),
    )

    result = _offer(source_id="at-a1")

    card = result.metadata[SKILL_INSTALL_META_KEY]
    assert result.success
    assert (card["name"], card["folder"], card["attachment_id"]) == ("demo", "demo", "a1")
    assert (card["file_count"], card["script_count"], card["skipped"]) == (2, 1, ["logo.png"])
    assert "demo" not in _own_skills()


def test_install_copies_the_files_and_asks_before_replacing(account, client) -> None:
    _attach("a1", "demo.zip", _zip({"demo/SKILL.md": _skill("demo", "Version one.")}))
    card = _offer(source_id="at-a1").metadata[SKILL_INSTALL_META_KEY]

    response = _install(client, card)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "name": "demo",
        "description": "About demo",
        "skipped": [],
        "added_to_workspace": False,
    }
    installed = get_skill_service().get_detail("demo").content
    assert "Version one." in installed and "always" not in installed

    _attach("a2", "demo.zip", _zip({"SKILL.md": _skill("demo", "Version two.")}))
    offer = _offer(source_id="at-a2")
    assert "already has a skill" in offer.content
    card = offer.metadata[SKILL_INSTALL_META_KEY]
    assert _install(client, card).status_code == 409
    assert "Version one." in get_skill_service().get_detail("demo").content
    assert _install(client, card, replace=True).status_code == 200
    assert "Version two." in get_skill_service().get_detail("demo").content


def test_archive_with_several_skills_needs_a_folder(account) -> None:
    _attach(
        "a1",
        "pack.zip",
        _zip({"pack/one/SKILL.md": _skill("one"), "pack/two/SKILL.md": "no header at all"}),
    )

    unclear = _offer(source_id="at-a1")
    assert not unclear.success
    assert "pack/one, pack/two" in unclear.content
    assert SKILL_INSTALL_META_KEY not in unclear.metadata

    assert not _offer(source_id="at-a1", folder="pack/two").success
    filled = _offer(source_id="at-a1", folder="pack/two", description="Second")
    card = filled.metadata[SKILL_INSTALL_META_KEY]
    assert (card["name"], card["description"]) == ("two", "Second")


def test_a_lone_markdown_file_can_be_installed(account, client) -> None:
    _attach("a1", "SKILL.md", _skill("solo").encode())
    card = _offer(source_id="at-a1").metadata[SKILL_INSTALL_META_KEY]
    assert _install(client, card).status_code == 200
    assert "solo" in _own_skills()


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("notes.zip", _zip({"notes.txt": "no skill here"})),
        ("broken.zip", b"not a zip"),
        ("evil.zip", _zip({"evil/SKILL.md": _skill("evil"), "../../escape.md": "x"})),
        ("report.pdf", b"%PDF-"),
    ],
)
def test_unusable_attachments_show_no_card(account, filename: str, data: bytes) -> None:
    _attach("a1", filename, data)
    result = _offer(source_id="at-a1")
    assert not result.success
    assert SKILL_INSTALL_META_KEY not in result.metadata


def test_only_this_conversations_attachments_are_reachable(account, client) -> None:
    _attach("a1", "demo.zip", _zip({"SKILL.md": _skill("demo")}))
    card = _offer(source_id="at-a1").metadata[SKILL_INSTALL_META_KEY]

    assert not _offer(source_id="at-other").success
    assert not _offer(source_id="").success
    assert _install(client, card | {"attachment_id": "other"}).status_code == 400
    assert _install(client, card | {"session_id": "missing"}).status_code == 404


def test_a_learning_account_cannot_install(account, client, monkeypatch) -> None:
    _attach("a1", "demo.zip", _zip({"SKILL.md": _skill("demo")}))
    card = _offer(source_id="at-a1").metadata[SKILL_INSTALL_META_KEY]
    monkeypatch.setattr(
        "deeptutor.multi_user.learning_access.current_learning_policy",
        lambda: {"allowed_surfaces": ["chat"]},
    )
    assert _install(client, card).status_code == 403
    assert "demo" not in _own_skills()


def test_a_workspace_with_chosen_skills_gets_the_new_one(account, client) -> None:
    workspace = account.create_workspace("Course", resources={"skills": []})["workspace_id"]
    with workspace_context(workspace):
        _attach("a1", "demo.zip", _zip({"SKILL.md": _skill("demo")}))
        card = _offer(source_id="at-a1").metadata[SKILL_INSTALL_META_KEY]
    assert card["workspace_id"] == workspace

    response = _install(client, card)

    assert response.status_code == 200, response.text
    assert response.json()["added_to_workspace"] is True
    assert "demo" in _own_skills()
    with workspace_context(workspace):
        assert current_resources().skills == ["demo"]

"""Regression tests for learner surfaces and restriction preset changes.

Two failure modes covered:

1. Knowledge Center browsing needs a precise GET allowlist. Admin diagnostics
   and engine configuration endpoints share the same URL prefix.
2. Assigning guardian restrictions to a `standard`-preset account left the
   account in a `standard` preset + `learning_policy` mix: the frontend then
   rendered the full admin shell and every surface request 403'd. The PUT
   restrictions handler now seeds the default policy and flips the preset to
   ``learner``.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers.auth import _learning_surface_for_path


@pytest.mark.parametrize(
    ("path", "method", "expected"),
    [
        # Pre-existing mappings keep working.
        ("/api/reading/materials", "GET", "reading"),
        ("/api/courses", "GET", "reading"),
        ("/api/dashboard/learning-library/materials", "GET", "reading"),
        ("/api/dashboard/learning-library/reading", "GET", "reading"),
        ("/api/books", "GET", "books"),
        ("/api/books/bk_123", "GET", "books"),
        ("/api/books/quiz-attempt", "POST", "books"),
        ("/api/dashboard/learning-library/books", "GET", "books"),
        ("/api/books-private", "GET", ""),
        ("/api/chat/sessions", "GET", "chat"),
        ("/api/question/generate", "POST", "chat"),
        ("/api/sessions/abc", "GET", "chat"),
        ("/api/task-board", "GET", "chat"),
        ("/api/task-board/cards", "POST", "chat"),
        ("/api/task-board/cards/card-1", "PATCH", "chat"),
        ("/api/task-board-private", "GET", ""),
        # Mastery Path: the learner's own per-user progress, all methods.
        ("/api/mastery-paths/topics", "GET", "chat"),
        ("/api/mastery-paths/topics/index", "GET", "chat"),
        ("/api/mastery-paths/progress/book-1", "GET", "chat"),
        ("/api/mastery-paths/progress/book-1", "PATCH", "chat"),
        ("/api/mastery-paths/progress/book-1/redo", "POST", "chat"),
        # Re-recording the narration of the learner's own chat video lessons.
        ("/api/video-lessons/turn-1/narration", "GET", "chat"),
        ("/api/video-lessons/turn-1/narration", "POST", "chat"),
        ("/api/video-lessons-private", "GET", ""),
        # KB writes stay denied, even when the route is otherwise browsable.
        ("/api/knowledge-bases", "POST", ""),
        ("/api/knowledge-bases/kb1/upload", "POST", ""),
        ("/api/knowledge-bases/kb1/files/a.pdf", "DELETE", ""),
        # Everything else still default-denies.
        ("/api/settings", "GET", ""),
        # Model choice for a chat turn. Not a prefix: other settings stay denied.
        ("/api/settings/llm-options", "GET", "chat"),
        ("/api/settings/llm-options", "POST", ""),
        ("/api/settings/llm-options/extra", "GET", ""),
        ("/api/system/status", "GET", ""),
        ("/api/dashboard/learning-library/chats", "GET", ""),
        ("/api/dashboard/learning-library/materials-private", "GET", ""),
        ("/api/partners", "GET", ""),
        ("/api/memory/overview", "GET", ""),
        # Feedback is posted in public under the reader's own GitHub name.
        ("/api/feedback/issues", "POST", ""),
        ("", "GET", ""),
    ],
)
def test_learning_surface_map(path: str, method: str, expected: str) -> None:
    assert _learning_surface_for_path(path, method) == expected


@pytest.mark.parametrize(
    ("path", "route_path", "expected"),
    [
        ("/api/knowledge-bases", "/api/knowledge-bases", "reading"),
        ("/api/knowledge-bases/list", "/api/knowledge-bases/list", "reading"),
        ("/api/knowledge-bases/kb1", "/api/knowledge-bases/{kb_name}", "reading"),
        ("/api/knowledge-bases/kb1/files", "/api/knowledge-bases/{kb_name}/files", "reading"),
        (
            "/api/knowledge-bases/kb1/files/a.pdf",
            "/api/knowledge-bases/{kb_name}/files/{filename:path}",
            "reading",
        ),
        (
            "/api/knowledge-bases/kb1/file-preview-text/a.pdf",
            "/api/knowledge-bases/{kb_name}/file-preview-text/{filename:path}",
            "reading",
        ),
        ("/api/knowledge-bases/kb1/progress", "/api/knowledge-bases/{kb_name}/progress", "reading"),
        ("/api/knowledge-bases/health", "/api/knowledge-bases/health", ""),
        ("/api/knowledge-bases/configs", "/api/knowledge-bases/configs", ""),
        ("/api/knowledge-bases/default", "/api/knowledge-bases/default", ""),
        (
            "/api/knowledge-bases/rag-pipelines/lightrag/config",
            "/api/knowledge-bases/rag-pipelines/lightrag/config",
            "",
        ),
        ("/api/knowledge-bases/kb1/config", "/api/knowledge-bases/{kb_name}/config", ""),
        (
            "/api/knowledge-bases/kb1/reindex-config",
            "/api/knowledge-bases/{kb_name}/reindex-config",
            "",
        ),
        (
            "/api/knowledge-bases/kb1/linked-folders",
            "/api/knowledge-bases/{kb_name}/linked-folders",
            "",
        ),
        (
            "/api/knowledge-bases/kb1/github-sources",
            "/api/knowledge-bases/{kb_name}/github-sources",
            "",
        ),
        (
            "/api/knowledge-bases/kb1/web-sources",
            "/api/knowledge-bases/{kb_name}/web-sources",
            "",
        ),
    ],
)
def test_learner_kb_get_allowlist(path: str, route_path: str, expected: str) -> None:
    assert _learning_surface_for_path(path, "GET", route_path=route_path) == expected
    if expected:
        assert _learning_surface_for_path(path, "HEAD", route_path=route_path) == ""
        assert _learning_surface_for_path(path, "OPTIONS", route_path=route_path) == ""
        assert _learning_surface_for_path(path, "POST", route_path=route_path) == ""
        assert _learning_surface_for_path(path, "GET") == ""


@pytest.mark.parametrize(
    ("path", "method", "route_path", "expected"),
    [
        # UI preferences and the per-user settings draft.
        ("/api/settings/ui", "PUT", "/api/settings/ui", "chat"),
        ("/api/settings/draft", "PUT", "/api/settings/draft", "chat"),
        ("/api/settings/draft", "DELETE", "/api/settings/draft", "chat"),
        # Workspace self-management.
        ("/api/settings/workspace", "PUT", "/api/settings/workspace", ""),
        (
            "/api/settings/workspace/validate",
            "POST",
            "/api/settings/workspace/validate",
            "",
        ),
        (
            "/api/settings/workspace/registrations",
            "POST",
            "/api/settings/workspace/registrations",
            "chat",
        ),
        (
            "/api/settings/workspace/registrations/ws_1",
            "PATCH",
            "/api/settings/workspace/registrations/{workspace_id}",
            "chat",
        ),
        # Admin-grade neighbors under the same prefixes stay denied.
        ("/api/settings/ui", "POST", "/api/settings/ui", ""),
        ("/api/settings/draft", "GET", "/api/settings/draft", ""),
        (
            "/api/settings/workspace/registrations",
            "GET",
            "/api/settings/workspace/registrations",
            "",
        ),
        (
            "/api/settings/workspace/data/migrate",
            "POST",
            "/api/settings/workspace/data/migrate",
            "",
        ),
        (
            "/api/settings/workspace/data/export",
            "POST",
            "/api/settings/workspace/data/export",
            "",
        ),
        (
            "/api/settings/workspace/registrations/migrate-root",
            "POST",
            "/api/settings/workspace/registrations/migrate-root",
            "",
        ),
        (
            "/api/settings/workspace/registrations/ws_1/migrate",
            "POST",
            "/api/settings/workspace/registrations/{workspace_id}/migrate",
            "",
        ),
        (
            "/api/settings/workspace/registrations/system-snapshot",
            "POST",
            "/api/settings/workspace/registrations/system-snapshot",
            "",
        ),
        (
            "/api/settings/workspace/knowledge-bases/move",
            "POST",
            "/api/settings/workspace/knowledge-bases/move",
            "",
        ),
    ],
)
def test_learner_settings_write_allowlist(
    path: str, method: str, route_path: str, expected: str
) -> None:
    assert _learning_surface_for_path(path, method, route_path=route_path) == expected
    if expected:
        # Without the resolved route template the guard must stay denied:
        # prefix matching alone cannot tell these from admin operations.
        assert _learning_surface_for_path(path, method) == ""


@pytest.mark.parametrize(
    ("path", "method", "route_path", "expected"),
    [
        # The chat composer records a question and reads answers aloud.
        ("/api/voice/stt", "POST", "/api/voice/stt", "chat"),
        ("/api/voice/tts", "POST", "/api/voice/tts", "chat"),
        ("/api/dashboard/suggestions", "GET", "/api/dashboard/suggestions", "chat"),
        (
            "/api/dashboard/suggestions/refresh",
            "POST",
            "/api/dashboard/suggestions/refresh",
            "chat",
        ),
        ("/api/dashboard/suggestions", "GET", "/api/dashboard/{entry_id}", ""),
        ("/api/dashboard/suggestions", "POST", "/api/dashboard/suggestions", ""),
        ("/api/dashboard/suggestions/refresh", "GET", "/api/dashboard/suggestions/refresh", ""),
        # Exact route template and method only: the admin voice catalog shares
        # the prefix, and the router serves no GET under it.
        ("/api/voice/stt", "GET", "/api/voice/stt", ""),
        ("/api/voice/tts", "GET", "/api/voice/tts", ""),
        ("/api/voice/voices", "POST", "/api/voice/voices", ""),
        ("/api/voice/preview", "POST", "/api/voice/preview", ""),
        ("/api/voice/tts/clone", "POST", "/api/voice/tts/clone", ""),
    ],
)
def test_learner_chat_allowlist(path: str, method: str, route_path: str, expected: str) -> None:
    assert _learning_surface_for_path(path, method, route_path=route_path) == expected
    if expected:
        # Without the resolved route template the guard must stay denied:
        # prefix matching alone cannot tell these from admin operations.
        assert _learning_surface_for_path(path, method) == ""


def test_reading_only_learner_can_list_workspaces_but_cannot_change_storage(monkeypatch):
    from deeptutor.api.routers.auth import require_auth, require_learning_surface
    from deeptutor.multi_user import learning_access

    monkeypatch.setattr(
        learning_access, "current_learning_policy", lambda: {"allowed_surfaces": ["reading"]}
    )
    app = FastAPI(dependencies=[Depends(require_learning_surface)])
    app.dependency_overrides[require_auth] = lambda: None
    path = "/api/settings/workspace/registrations"
    app.add_api_route(path, lambda: {}, methods=["GET", "POST"])
    app.add_api_route(path + "/system-snapshot", lambda: {}, methods=["GET"])
    client = TestClient(app)
    assert client.get(path).status_code == 200
    assert client.post(path).status_code == 403
    assert client.get(path + "/system-snapshot").status_code == 403


def test_route_template_is_passed_to_surface_guard(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from deeptutor.api.routers.auth import require_learning_surface
    from deeptutor.multi_user import learning_access

    observed = []
    monkeypatch.setattr(learning_access, "assert_learning_surface", observed.append)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/knowledge-bases/health",
        "headers": [],
        "route": SimpleNamespace(path="/api/knowledge-bases/health"),
    }
    asyncio.run(require_learning_surface(Request(scope), None))
    assert observed == [""]


def test_fastapi_guard_denies_kb_diagnostics_but_allows_browsing(monkeypatch) -> None:
    from deeptutor.api.routers.auth import require_auth, require_learning_surface
    from deeptutor.multi_user import learning_access

    def deny_unmapped(surface: str) -> None:
        if not surface:
            raise PermissionError("denied")

    monkeypatch.setattr(learning_access, "assert_learning_surface", deny_unmapped)
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: None

    @app.get("/api/knowledge-bases/health", dependencies=[Depends(require_learning_surface)])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/knowledge-bases/{kb_name}", dependencies=[Depends(require_learning_surface)])
    def details(kb_name: str) -> dict[str, str]:
        return {"name": kb_name}

    client = TestClient(app)
    assert client.get("/api/knowledge-bases/health").status_code == 403
    assert client.get("/api/knowledge-bases/kb1").json() == {"name": "kb1"}


def test_put_restrictions_flips_standard_preset_to_learner(
    mu_isolated_root, seed_user, monkeypatch
):
    """PUT restrictions on a standard-preset account seeds the policy and
    flips the account preset to ``learner`` (#1222 preset/policy mix)."""
    import asyncio
    from types import SimpleNamespace

    from deeptutor.api.routers import multi_user
    from deeptutor.api.routers.multi_user import (
        GuardianRestrictionsPayload,
        put_guardian_restrictions,
    )
    from deeptutor.multi_user.grants import load_grant
    from deeptutor.multi_user.identity import get_user_by_id

    # The first account in an empty store is promoted to admin by save_user;
    # seed a bootstrap account first so the learner keeps role="user".
    seed_user("bootstrap-admin")
    record = seed_user("student-standard")
    learner_user_id = record["id"]
    admin = SimpleNamespace(user_id="u_admin", role="admin")

    payload = GuardianRestrictionsPayload(
        age_band="13-15",
        allow_upload=True,
        allowed_surfaces=["chat", "reading"],
        extensions=[],
    )

    original_set_preset = multi_user.set_preset

    def set_preset_after_grant(
        username: str, preset: str, *, expected_user_id: str | None = None
    ) -> bool:
        assert load_grant(learner_user_id)["learning_policy"]["age_band"] == "13-15"
        assert expected_user_id == learner_user_id
        return original_set_preset(username, preset, expected_user_id=expected_user_id)

    monkeypatch.setattr(multi_user, "set_preset", set_preset_after_grant)

    result = asyncio.run(put_guardian_restrictions(learner_user_id, payload, admin))
    assert result["restrictions"]["age_band"] == "13-15"

    _username, updated = get_user_by_id(learner_user_id)
    assert updated.get("preset") == "learner"


def test_failed_grant_save_does_not_change_standard_preset(
    mu_isolated_root, seed_user, monkeypatch
) -> None:
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from deeptutor.api.routers import multi_user
    from deeptutor.multi_user.grants import load_grant
    from deeptutor.multi_user.identity import get_user_by_id

    seed_user("bootstrap-admin")
    record = seed_user("student-standard")
    learner_user_id = record["id"]
    payload = multi_user.GuardianRestrictionsPayload(
        age_band="13-15",
        allow_upload=True,
        allowed_surfaces=["chat", "reading"],
        extensions=[],
    )

    def fail_save_grant(*_args, **_kwargs):
        raise ValueError("Grant store unavailable")

    monkeypatch.setattr(multi_user, "save_grant_with_receipt", fail_save_grant)
    with pytest.raises(HTTPException, match="Grant store unavailable"):
        asyncio.run(
            multi_user.put_guardian_restrictions(
                learner_user_id, payload, SimpleNamespace(user_id="u_admin", role="admin")
            )
        )

    _username, updated = get_user_by_id(learner_user_id)
    assert updated.get("preset") == "standard"
    assert load_grant(learner_user_id).get("learning_policy") is None


def test_failed_grant_io_reports_error_without_preset_change(
    mu_isolated_root, seed_user, monkeypatch
) -> None:
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from deeptutor.api.routers import multi_user
    from deeptutor.multi_user import grants
    from deeptutor.multi_user.identity import get_user_by_id

    seed_user("bootstrap-admin")
    record = seed_user("student-standard")
    learner_user_id = record["id"]
    payload = multi_user.GuardianRestrictionsPayload(
        age_band="13-15",
        allow_upload=True,
        allowed_surfaces=["chat", "reading"],
        extensions=[],
    )

    def fail_write(_path, _text):
        raise OSError("grant storage unavailable")

    monkeypatch.setattr(grants, "atomic_write_text", fail_write)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            multi_user.put_guardian_restrictions(
                learner_user_id, payload, SimpleNamespace(user_id="u_admin", role="admin")
            )
        )

    assert error.value.status_code == 500
    assert error.value.detail == "Learner grant could not be saved"
    _username, updated = get_user_by_id(learner_user_id)
    assert updated["preset"] == "standard"
    assert not grants.grant_path(learner_user_id).exists()


@pytest.mark.parametrize(
    ("preset_failure", "existing_grant", "status_code"),
    [("returns_false", True, 409), ("raises", False, 500)],
)
def test_failed_preset_update_restores_previous_grant(
    mu_isolated_root,
    seed_user,
    monkeypatch,
    preset_failure: str,
    existing_grant: bool,
    status_code: int,
) -> None:
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from deeptutor.api.routers import multi_user
    from deeptutor.multi_user.grants import grant_path, load_grant, save_grant
    from deeptutor.multi_user.identity import get_user_by_id

    seed_user("bootstrap-admin")
    record = seed_user("student-standard")
    learner_user_id = record["id"]
    if existing_grant:
        save_grant(learner_user_id, {"enabled_tools": ["reason"]})
    path = grant_path(learner_user_id)
    previous_grant_text = path.read_text(encoding="utf-8") if path.exists() else None
    payload = multi_user.GuardianRestrictionsPayload(
        age_band="13-15",
        allow_upload=True,
        allowed_surfaces=["chat", "reading"],
        extensions=[],
    )

    def fail_set_preset(
        _username: str, _preset: str, *, expected_user_id: str | None = None
    ) -> bool:
        assert expected_user_id == learner_user_id
        assert load_grant(learner_user_id)["learning_policy"]["age_band"] == "13-15"
        if preset_failure == "raises":
            raise OSError("users file is unavailable")
        return False

    monkeypatch.setattr(multi_user, "set_preset", fail_set_preset)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            multi_user.put_guardian_restrictions(
                learner_user_id,
                payload,
                SimpleNamespace(user_id="u_admin", role="admin"),
            )
        )

    assert error.value.status_code == status_code
    assert "prior grant was restored" in error.value.detail
    _username, updated = get_user_by_id(learner_user_id)
    assert updated["preset"] == "standard"
    if previous_grant_text is None:
        assert not path.exists()
    else:
        assert path.read_text(encoding="utf-8") == previous_grant_text


@pytest.mark.parametrize("newer_age_band", ["6-8", "13-15"])
def test_preset_failure_keeps_a_later_grant_write(
    mu_isolated_root, seed_user, monkeypatch, newer_age_band: str
) -> None:
    import asyncio
    from threading import Thread
    from types import SimpleNamespace

    from fastapi import HTTPException

    from deeptutor.api.routers import multi_user
    from deeptutor.multi_user.grants import load_grant, save_grant
    from deeptutor.multi_user.identity import get_user_by_id

    seed_user("bootstrap-admin")
    record = seed_user("student-standard")
    learner_user_id = record["id"]
    payload = multi_user.GuardianRestrictionsPayload(
        age_band="13-15",
        allow_upload=True,
        allowed_surfaces=["chat", "reading"],
        extensions=[],
    )
    writer_errors: list[Exception] = []

    def write_newer_grant() -> None:
        try:
            changed = load_grant(learner_user_id)
            changed["learning_policy"]["age_band"] = newer_age_band
            save_grant(learner_user_id, changed)
        except Exception as exc:
            writer_errors.append(exc)

    def fail_set_preset(
        _username: str, _preset: str, *, expected_user_id: str | None = None
    ) -> bool:
        assert expected_user_id == learner_user_id
        writer = Thread(target=write_newer_grant, daemon=True)
        writer.start()
        writer.join(timeout=5)
        assert not writer.is_alive()
        assert not writer_errors
        return False

    monkeypatch.setattr(multi_user, "set_preset", fail_set_preset)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            multi_user.put_guardian_restrictions(
                learner_user_id, payload, SimpleNamespace(user_id="u_admin", role="admin")
            )
        )

    assert error.value.status_code == 409
    assert "later grant change was preserved" in error.value.detail
    assert load_grant(learner_user_id)["learning_policy"]["age_band"] == newer_age_band
    _username, updated = get_user_by_id(learner_user_id)
    assert updated["preset"] == "standard"


def test_failed_grant_rollback_reports_storage_error(
    mu_isolated_root, seed_user, monkeypatch
) -> None:
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from deeptutor.api.routers import multi_user
    from deeptutor.multi_user import grants

    seed_user("bootstrap-admin")
    record = seed_user("student-standard")
    learner_user_id = record["id"]
    grants.save_grant(learner_user_id, {"enabled_tools": []})
    payload = multi_user.GuardianRestrictionsPayload(
        age_band="13-15",
        allow_upload=True,
        allowed_surfaces=["chat", "reading"],
        extensions=[],
    )
    original_write = grants.atomic_write_text
    write_count = 0

    def fail_rollback(path, text):
        nonlocal write_count
        write_count += 1
        if write_count == 2:
            raise OSError("rollback unavailable")
        return original_write(path, text)

    monkeypatch.setattr(grants, "atomic_write_text", fail_rollback)
    monkeypatch.setattr(multi_user, "set_preset", lambda *_args, **_kwargs: False)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            multi_user.put_guardian_restrictions(
                learner_user_id, payload, SimpleNamespace(user_id="u_admin", role="admin")
            )
        )

    assert error.value.status_code == 500
    assert "could not be restored" in error.value.detail
    assert write_count == 2


def test_set_preset_checks_expected_user_id(mu_isolated_root, seed_user) -> None:
    from deeptutor.multi_user.identity import get_user_by_id, set_preset

    seed_user("bootstrap-admin")
    record = seed_user("student-standard")
    assert set_preset("student-standard", "learner", expected_user_id="different") is False
    _username, unchanged = get_user_by_id(record["id"])
    assert unchanged["preset"] == "standard"


@pytest.mark.parametrize("surfaces, expected", [(["reading"], 200), (["chat"], 403)])
@pytest.mark.parametrize("nested_router", [False, True])
def test_learner_proxy_list_obeys_reading_policy_over_http(
    monkeypatch, mu_isolated_root, surfaces, expected, nested_router
) -> None:
    from deeptutor.api.routers import auth, knowledge
    from deeptutor.multi_user import learning_access
    from deeptutor.multi_user.identity import save_user
    from deeptutor.services.auth import TokenPayload, hash_password

    save_user("admin", hash_password("admin-password"), role="admin")
    learner = save_user("student", hash_password("student-password"), preset="learner")
    token = TokenPayload(username="student", role="user", user_id=learner["id"])
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "decode_token", lambda _token: token)
    monkeypatch.setattr(
        learning_access,
        "learning_policy_for_user",
        lambda _user_id, **_kwargs: {"allowed_surfaces": surfaces},
    )
    calls = []

    async def collection():
        calls.append(True)
        return []

    monkeypatch.setattr(knowledge, "list_knowledge_bases", collection)
    app = FastAPI()
    parent = APIRouter() if nested_router else app
    parent.include_router(
        knowledge.router, prefix="/api", dependencies=[Depends(auth.require_learning_surface)]
    )
    if nested_router:
        app.include_router(parent)
    client = TestClient(app)
    headers = {"Authorization": "Bearer student-token"}
    response = client.get("/api/knowledge-bases/list", headers=headers)
    assert response.status_code == expected, response.text
    assert calls == ([True] if expected == 200 else [])
    if expected == 200:
        assert response.json() == []
    assert client.get("/api/knowledge-bases/health", headers=headers).status_code == 403


@pytest.fixture
def display_settings_http(monkeypatch, mu_isolated_root, as_user):
    """Real JWT auth, persisted learner policies, and isolated account preferences."""
    import secrets

    from deeptutor.api.routers import auth, settings
    from deeptutor.multi_user.grants import learner_grant, save_grant
    from deeptutor.multi_user.identity import save_user
    from deeptutor.services import auth as auth_service
    from deeptutor.services.settings.interface_settings import update_ui_settings

    save_user("display-admin", "unused-fixture-password-hash", role="admin")
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", secrets.token_hex(32))
    monkeypatch.setattr(auth_service, "POCKETBASE_ENABLED", False)
    headers = {}
    expected = {}
    for name, surfaces, scale, spacing in [
        ("alice", ["chat"], 150, "relaxed"),
        ("bob", ["reading"], 90, "compact"),
    ]:
        record = save_user(name, "unused-fixture-password-hash", preset="learner")
        grant = learner_grant(record["id"])
        grant["learning_policy"]["allowed_surfaces"] = surfaces
        save_grant(record["id"], grant)
        with as_user(record["id"], username=name):
            update_ui_settings(
                {
                    "content_font_scale": scale,
                    "content_line_spacing": spacing,
                    "sidebar_description": f"private-{name}",
                    "theme": "dark",
                }
            )
        headers[name] = {
            "Authorization": "Bearer " + auth_service.create_token(name, "user", record["id"])
        }
        expected[name] = {"content_font_scale": scale, "content_line_spacing": spacing}

    app = FastAPI()
    app.include_router(
        settings.router,
        prefix="/api/settings",
        dependencies=[Depends(auth.require_learning_surface)],
    )
    return TestClient(app), headers, expected


def test_display_presentation_read_allows_chat_and_reading_learners_without_cross_account_leak(
    display_settings_http,
):
    """A → B → A reads use each authenticated identity's persisted path scope."""
    client, headers, expected = display_settings_http
    for name in ("alice", "bob", "alice"):
        response = client.get("/api/settings/display", headers=headers[name])
        assert response.status_code == 200, response.text
        assert response.json() == expected[name]
        # The workspace shell itself: every learning account may read its own
        # ui block, and nothing else of the settings document.
        shell = client.get("/api/settings", headers=headers[name])
        assert shell.status_code == 200, shell.text
        assert set(shell.json()) == {"ui"}
        for method, path in [
            ("GET", "/api/settings/network"),
            ("POST", "/api/settings/apply"),
        ]:
            assert client.request(method, path, headers=headers[name]).status_code == 403


def test_display_presentation_read_keeps_real_auth_and_method_boundary(display_settings_http):
    client, headers, _expected = display_settings_http
    assert client.get("/api/settings/display").status_code == 401
    assert (
        client.get(
            "/api/settings/display", headers={"Authorization": "Bearer invalid-display-token"}
        ).status_code
        == 401
    )
    # These methods have no real endpoint. FastAPI returns 405 before a handler
    # dependency runs; the separate guard matrix tests their policy exclusion.
    for method in ("PUT", "POST", "PATCH", "DELETE", "OPTIONS"):
        assert (
            client.request(method, "/api/settings/display", headers=headers["bob"]).status_code
            == 405
        )
    # FastAPI 0.169+ routes HEAD to the GET endpoint, where the guard refuses it.
    assert client.head("/api/settings/display", headers=headers["bob"]).status_code in {403, 405}


@pytest.mark.parametrize("surfaces", [["chat"], ["reading"]])
@pytest.mark.parametrize(
    "method,path,route_path",
    [
        # The workspace shell reads belong to no learning surface, so an
        # account with either surface can still load its workspace.
        ("GET", "/api/settings", "/api/settings"),
        ("GET", "/api/settings/draft", "/api/settings/draft"),
        ("GET", "/api/system/status", "/api/system/status"),
    ],
)
def test_learner_shell_reads_are_admitted_for_every_surface(
    monkeypatch, surfaces, method, path, route_path
):
    """#: a fresh learning account could not load its workspace at all.

    Every mount reads GET /api/settings and /api/system/status; both denied
    learners by default, so the shell reported "Settings fetch failed: HTTP
    403" instead of rendering.
    """
    import asyncio
    from types import SimpleNamespace

    from deeptutor.api.routers import auth
    from deeptutor.multi_user import learning_access

    def deny_ungranted(surface):
        raise PermissionError("Not a granted learning surface")

    monkeypatch.setattr(learning_access, "assert_learning_surface", deny_ungranted)
    monkeypatch.setattr(
        learning_access,
        "learning_surface_allowed",
        lambda surface: surface in surfaces,
    )
    request = Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [],
            "route": SimpleNamespace(path=route_path),
        }
    )
    assert asyncio.run(auth.require_learning_surface(request, None)) is None


@pytest.mark.parametrize(
    "method,path,route_path",
    [
        # Same prefixes, wider matches: none of these may ride along.
        ("GET", "/api/settings/display-extra", "/api/settings/display-extra"),
        ("GET", "/api/settings/network", "/api/settings/network"),
        ("GET", "/api/settings/connections", "/api/settings/connections"),
        ("PUT", "/api/settings", "/api/settings"),
        ("POST", "/api/settings/apply", "/api/settings/apply"),
        ("GET", "/api/system/runtime", "/api/system/runtime"),
        ("POST", "/api/system/status", "/api/system/status"),
        # An unresolved route template must not admit the raw path either.
        ("GET", "/api/settings", None),
    ],
)
def test_learner_shell_reads_stay_exactly_bounded(monkeypatch, method, path, route_path):
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from deeptutor.api.routers import auth
    from deeptutor.multi_user import learning_access

    def deny_ungranted(surface):
        assert surface == ""
        raise PermissionError("Not a granted learning surface")

    monkeypatch.setattr(learning_access, "assert_learning_surface", deny_ungranted)
    monkeypatch.setattr(learning_access, "learning_surface_allowed", lambda surface: False)
    request = Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [],
            "route": SimpleNamespace(path=route_path),
        }
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(auth.require_learning_surface(request, None))
    assert error.value.status_code == 403


def test_mastery_question_bank_setting_is_private_to_each_account(display_settings_http):
    client, headers, _ = display_settings_http
    path = "/api/settings/mastery"
    assert client.get(path).status_code == 401
    assert client.put(path, json={"mastery_question_bank_sync": False}).status_code == 401
    assert client.get(path, headers=headers["alice"]).json() == {"mastery_question_bank_sync": True}
    changed = client.put(path, headers=headers["alice"], json={"mastery_question_bank_sync": False})
    assert changed.status_code == 200, changed.text
    assert changed.json() == {"mastery_question_bank_sync": False}
    assert client.get(path, headers=headers["bob"]).json() == {"mastery_question_bank_sync": True}
    assert client.get(path, headers=headers["alice"]).json() == {
        "mastery_question_bank_sync": False
    }


@pytest.mark.parametrize(
    "method,path,route_path",
    [
        *[
            (method, "/api/settings/display", "/api/settings/display")
            for method in ("PUT", "POST", "PATCH", "DELETE", "HEAD", "OPTIONS")
        ],
        ("GET", "/api/settings/display-extra", "/api/settings/display-extra"),
        ("GET", "/api/settings/display/extra", "/api/settings/display/extra"),
        ("GET", "/api/settings/display", "/api/settings/{setting}"),
        ("GET", "/api/settings/display", None),
    ],
)
def test_display_personal_exception_requires_exact_method_and_resolved_route(
    monkeypatch, method, path, route_path
):
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from deeptutor.api.routers import auth
    from deeptutor.multi_user import learning_access

    def deny_ungranted(surface):
        assert surface == ""
        raise PermissionError("Not a granted learning surface")

    monkeypatch.setattr(learning_access, "assert_learning_surface", deny_ungranted)
    request = Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [],
            "route": SimpleNamespace(path=route_path),
        }
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(auth.require_learning_surface(request, None))
    assert error.value.status_code == 403

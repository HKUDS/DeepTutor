from pathlib import Path

from deeptutor.multi_user import identity, paths
from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.services.path_service import get_path_service


def test_identity_migrates_legacy_users_with_stable_uid(tmp_path, monkeypatch):
    legacy = tmp_path / "data" / "user" / "auth_users.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text('{"alice":{"hash":"h1","role":"admin","created_at":"t"},"bob":"h2"}')
    users_file = tmp_path / "data" / "system" / "auth" / "users.json"

    monkeypatch.setattr(identity, "USERS_FILE", users_file)
    monkeypatch.setattr(identity, "LEGACY_USERS_FILE", legacy)

    users = identity.load_users()

    assert users["alice"]["id"].startswith("u_")
    assert users["alice"]["role"] == "admin"
    assert users["bob"]["role"] == "user"
    assert users_file.exists()


def test_path_service_uses_current_user_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "ensure_user_workspace", lambda _uid: tmp_path)
    user_root = tmp_path / "data" / "users" / "u_alice"
    user = CurrentUser(
        id="u_alice",
        username="alice",
        role="user",
        scope=UserScope(kind="user", user_id="u_alice", root=user_root),
    )

    token = set_current_user(user)
    try:
        service = get_path_service()
        assert service.workspace_root == user_root.resolve()
        assert service.get_chat_history_db() == user_root.resolve() / "user" / "chat_history.db"
        assert service.get_knowledge_bases_root() == user_root.resolve() / "knowledge_bases"
    finally:
        reset_current_user(token)


def test_legacy_multi_user_tree_migrates_into_data(tmp_path, monkeypatch):
    legacy = tmp_path / "multi-user"
    (legacy / "_system" / "auth").mkdir(parents=True)
    (legacy / "_system" / "auth" / "users.json").write_text("{}")
    (legacy / "u_alice" / "user").mkdir(parents=True)
    (legacy / "u_alice" / "user" / "chat_history.db").write_text("x")

    users_root = tmp_path / "data" / "users"
    system_root = tmp_path / "data" / "system"
    monkeypatch.setattr(paths, "LEGACY_MULTI_USER_ROOT", legacy)
    monkeypatch.setattr(paths, "USERS_ROOT", users_root)
    monkeypatch.setattr(paths, "SYSTEM_ROOT", system_root)
    monkeypatch.setattr(paths, "_legacy_migration_done", False)

    paths.migrate_legacy_multi_user_tree()

    assert (system_root / "auth" / "users.json").read_text() == "{}"
    assert (users_root / "u_alice" / "user" / "chat_history.db").read_text() == "x"
    assert not legacy.exists()


def test_legacy_migration_never_overwrites_existing_targets(tmp_path, monkeypatch):
    legacy = tmp_path / "multi-user"
    (legacy / "u_alice").mkdir(parents=True)
    (legacy / "u_alice" / "old.txt").write_text("legacy")
    (legacy / "u_bob").mkdir(parents=True)
    (legacy / "u_bob" / "data.txt").write_text("bob")

    users_root = tmp_path / "data" / "users"
    (users_root / "u_alice").mkdir(parents=True)
    (users_root / "u_alice" / "new.txt").write_text("current")

    monkeypatch.setattr(paths, "LEGACY_MULTI_USER_ROOT", legacy)
    monkeypatch.setattr(paths, "USERS_ROOT", users_root)
    monkeypatch.setattr(paths, "SYSTEM_ROOT", tmp_path / "data" / "system")
    monkeypatch.setattr(paths, "_legacy_migration_done", False)

    paths.migrate_legacy_multi_user_tree()

    # Existing target untouched; the colliding legacy dir stays for manual
    # reconciliation while non-colliding siblings still migrate.
    assert (users_root / "u_alice" / "new.txt").read_text() == "current"
    assert (legacy / "u_alice" / "old.txt").read_text() == "legacy"
    assert (users_root / "u_bob" / "data.txt").read_text() == "bob"
    assert legacy.exists()


def test_admin_workspace_ownership_survives_role_changes_and_recreation(mu_isolated_root):
    first = identity.save_user("first", "h")
    second = identity.save_user("second", "h", role="admin")
    ordinary = identity.save_user("ordinary", "h")
    history = mu_isolated_root / "data" / "user" / "chat_history.db"
    history.parent.mkdir(parents=True)
    history.write_text("historical data")

    def root(record, is_admin):
        return paths.scope_for_user(record["id"], is_admin=is_admin).root

    assert root(first, True) == mu_isolated_root / "data"
    assert root(second, True) == mu_isolated_root / "data" / "users" / second["id"]
    assert identity.set_role("ordinary", "admin")
    assert root(ordinary, True) == root(ordinary, False)
    assert [user.scope.root for user in paths.local_workspace_users()] == [
        root(first, True),
        root(second, True),
        root(ordinary, True),
    ]
    assert identity.set_role("first", "user")
    assert root(first, False) == mu_isolated_root / "data" / "users" / first["id"]
    assert identity.primary_workspace_owner_id() == first["id"]
    assert identity.set_role("first", "admin")
    assert root(first, True) == mu_isolated_root / "data"
    assert history.read_text() == "historical data"
    assert identity.delete_user("first")
    recreated = identity.save_user("first", "h", role="admin")
    assert recreated["id"] != first["id"]
    assert root(recreated, True) == mu_isolated_root / "data" / "users" / recreated["id"]
    assert identity.primary_workspace_owner_id() == first["id"]
    assert history.read_text() == "historical data"


def test_migrated_demoted_primary_is_not_replaced_by_another_admin(mu_isolated_root):
    identity.USERS_FILE.parent.mkdir(parents=True)
    identity.USERS_FILE.write_text(
        '{"first":{"id":"u_first","role":"user","hash":"h"},'
        '"second":{"id":"u_second","role":"admin","hash":"h"}}'
    )
    assert identity.primary_workspace_owner_id() == "u_first"
    assert paths.scope_for_user("u_second", is_admin=True).kind == "user"
    assert paths.scope_for_user("u_first", is_admin=False).kind == "user"
    assert identity.set_role("first", "admin")
    assert paths.scope_for_user("u_first", is_admin=True).kind == "admin"


def test_bootstrap_workspace_owner_is_persisted_and_adoption_preserves_identity(
    mu_isolated_root, monkeypatch
):
    from deeptutor.services import auth

    monkeypatch.setattr(auth, "AUTH_USERNAME", "operator")
    monkeypatch.setattr(auth, "AUTH_PASSWORD_HASH", "h")
    deputy = identity.save_user("deputy", "h", role="admin")
    assert identity.primary_workspace_owner_id() == "env-admin"
    assert paths.scope_for_user(deputy["id"], is_admin=True).kind == "user"
    assert paths.scope_for_user("env-admin", is_admin=True).kind == "admin"
    adopted = identity.save_user("operator", "h")
    assert adopted["role"] == "admin"
    assert identity.primary_workspace_owner_id() == adopted["id"]
    assert paths.scope_for_user(adopted["id"], is_admin=True).kind == "admin"
    assert identity.delete_user("operator")
    assert paths.scope_for_user("env-admin", is_admin=True).kind == "user"
    assert identity.primary_workspace_owner_id() == adopted["id"]


def test_jwt_uses_current_roles_and_rejects_deleted_identities(mu_isolated_root, monkeypatch):
    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.services import auth

    monkeypatch.setattr(auth, "AUTH_SECRET", "temporary-test-secret")
    monkeypatch.setattr(auth, "POCKETBASE_ENABLED", False)
    first = identity.save_user("first", "h")
    ordinary = identity.save_user("ordinary", "h")
    first_token = auth.create_token("first", "admin", first["id"])
    ordinary_token = auth.create_token("ordinary", "user", ordinary["id"])

    assert identity.set_role("first", "user")
    demoted = user_from_token_payload(auth.decode_token(first_token))
    assert not demoted.is_admin
    assert demoted.scope.kind == "user"
    assert identity.set_role("ordinary", "admin")
    promoted = user_from_token_payload(auth.decode_token(ordinary_token))
    assert promoted.is_admin
    assert promoted.scope.kind == "user"
    assert identity.delete_user("first")
    assert auth.decode_token(first_token) is None
    identity.save_user("first", "h", role="admin")
    assert auth.decode_token(first_token) is None


def test_additional_admin_keeps_shared_model_configuration(mu_isolated_root):
    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.services.auth import TokenPayload
    from deeptutor.services.config.model_catalog import get_model_catalog_service

    identity.save_user("first", "h")
    deputy = identity.save_user("deputy", "h", role="admin")
    user = user_from_token_payload(TokenPayload("deputy", "admin", deputy["id"]))
    with paths.user_context(user):
        assert paths.get_current_path_service().workspace_root != paths.ADMIN_WORKSPACE_ROOT
        assert get_model_catalog_service().path == paths.get_admin_path_service().get_settings_file(
            "model_catalog"
        )
        assert paths.current_owner_id() == deputy["id"]


def test_two_admins_keep_independent_workspace_catalogs_and_memory(mu_isolated_root, monkeypatch):
    import pytest

    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.services.auth import TokenPayload
    from deeptutor.services.config.model_catalog import get_model_catalog_service
    from deeptutor.services.workspace import WorkspaceError, get_content_workspace_service
    from deeptutor.services.workspace.context import workspace_context

    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS", raising=False)
    first = identity.save_user("first", "h")
    second = identity.save_user("second", "h", role="admin")
    service = get_content_workspace_service()

    def account(username):
        record = identity.get_user(username)
        return paths.user_context(
            user_from_token_payload(TokenPayload(username, record["role"], record["id"]))
        )

    def catalog_ids():
        return {item["workspace_id"] for item in service.describe_catalog()["workspaces"]}

    with account("first"):
        first_path = paths.get_account_path_service()
        first_path.ensure_all_directories()
        first_workspace = service.create_workspace("Calculus")
        shared_catalog_path = get_model_catalog_service().path
        with workspace_context(first_workspace["workspace_id"]):
            memory = paths.get_current_path_service().get_memory_dir()
            memory.mkdir(parents=True, exist_ok=True)
            (memory / "notes.md").write_text("first administrator")

    with account("second"):
        assert first_workspace["workspace_id"] not in catalog_ids()
        with pytest.raises(WorkspaceError):
            service.binding_by_id(first_workspace["workspace_id"])
        second_workspace = service.create_workspace("Calculus")
        assert Path(second_workspace["path"]).is_relative_to(
            mu_isolated_root / "data" / "users" / second["id"]
        )
        assert second_workspace["workspace_id"] != first_workspace["workspace_id"]
        assert get_model_catalog_service().path == shared_catalog_path
        with workspace_context(second_workspace["workspace_id"]):
            memory = paths.get_current_path_service().get_memory_dir()
            assert memory != first_path.get_memory_dir()
            assert not (memory / "notes.md").exists()
            (memory / "notes.md").write_text("second administrator")

    with account("first"):
        assert second_workspace["workspace_id"] not in catalog_ids()
        assert first_workspace["workspace_id"] in catalog_ids()
        assert (first_path.get_memory_dir() / "notes.md").read_text() == "first administrator"

    for role in ("user", "admin"):
        assert identity.set_role("second", role)
        with account("second"):
            assert catalog_ids().issuperset({second_workspace["workspace_id"]})
            assert first_workspace["workspace_id"] not in catalog_ids()
            with workspace_context(second_workspace["workspace_id"]):
                memory = paths.get_current_path_service().get_memory_dir()
                assert (memory / "notes.md").read_text() == "second administrator"

    assert identity.primary_workspace_owner_id() == first["id"]

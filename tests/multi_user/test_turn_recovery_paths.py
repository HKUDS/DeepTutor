from unittest.mock import AsyncMock, patch

import pytest

from deeptutor.app.container import ApplicationContainer
from deeptutor.multi_user import paths


@pytest.mark.asyncio
async def test_recovery_prepares_each_account_once_per_pass(make_user, monkeypatch):
    alice, bob = make_user("alice"), make_user("bob")
    container = ApplicationContainer.build()
    monkeypatch.setattr(container, "_local_users", lambda: [alice, bob])
    with patch.object(
        paths, "ensure_scope_workspace", wraps=paths.ensure_scope_workspace
    ) as ensure:
        for _ in range(2):
            ensure.reset_mock()
            await container.recover_once()
            assert [call.args[0] for call in ensure.call_args_list] == [alice.scope, bob.scope]
    for user in (alice, bob):
        assert paths.get_path_service_for_scope(user.scope).get_chat_history_db().is_file()


def test_prepared_paths_respect_nested_users_and_are_released_on_error(make_user):
    alice, bob = make_user("alice"), make_user("bob")
    with paths.user_context(alice):
        with pytest.raises(RuntimeError, match="interrupted"):
            with paths.user_context(alice, prepare_paths=True):
                with paths.user_context(bob):
                    assert paths.get_account_path_service().workspace_root == bob.scope.root
                assert paths.get_account_path_service().workspace_root == alice.scope.root
                raise RuntimeError("interrupted")
        # Outside the recovery visit, path lookup still repairs missing directories.
        (alice.scope.root / "knowledge_bases").rmdir()
        paths.get_account_path_service()
        assert (alice.scope.root / "knowledge_bases").is_dir()


@pytest.mark.asyncio
async def test_recovery_checks_local_backend_once_but_opens_each_workspace(make_user, monkeypatch):
    from deeptutor.services import pocketbase_client
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.workspace import ContentWorkspaceService
    from deeptutor.services.workspace.context import workspace_context

    alice, bob = make_user("alice"), make_user("bob")
    with paths.user_context(alice):
        row = ContentWorkspaceService().create_workspace("Research")
        with workspace_context(row["workspace_id"]):
            db = get_path_service().get_chat_history_db()

    container = ApplicationContainer.build()
    monkeypatch.setattr(container, "_local_users", lambda: [alice, bob])
    with patch.object(pocketbase_client, "is_pocketbase_enabled", return_value=False) as enabled:
        await container.recover_once()
        enabled.assert_called_once_with()
    assert db.is_file()
    assert len(container._recovery_services) == 3


@pytest.mark.asyncio
async def test_recovery_rechecks_backend_on_next_pass(make_user, monkeypatch):
    from deeptutor.services import config, pocketbase_client, session
    from deeptutor.services.session.pocketbase_store import PocketBaseSessionStore

    container = ApplicationContainer.build()
    users = [make_user("alice"), make_user("bob")]
    monkeypatch.setattr(container, "_local_users", lambda: users)
    with patch.object(pocketbase_client, "is_pocketbase_enabled", return_value=False):
        await container.recover_once()

    monkeypatch.setattr(session, "_pocketbase_store_instances", {})
    monkeypatch.setattr(
        config, "load_integrations_settings", lambda: {"pocketbase_url": "https://pb.test"}
    )
    with (
        patch.object(pocketbase_client, "is_pocketbase_enabled", return_value=True),
        patch.object(PocketBaseSessionStore, "list_nonterminal_turns", return_value=[]) as listing,
    ):
        await container.recover_once()
    assert listing.await_count == 2
    assert {
        store.store_scope.owner_id for store in session._pocketbase_store_instances.values()
    } == {"alice", "bob"}


@pytest.mark.asyncio
async def test_idle_recovery_skips_users_but_checks_expired_leases(monkeypatch):
    from types import SimpleNamespace

    container = ApplicationContainer.build()
    expired = AsyncMock(return_value=[])
    coordinator = SimpleNamespace(mode="memory", list_expired_turn_ids=expired)
    monkeypatch.setattr(container, "coordinator", coordinator)
    recover = AsyncMock()
    monkeypatch.setattr(container, "recover_once", recover)

    await container.recover_if_due()
    await container.recover_if_due()
    recover.assert_awaited_once()
    expired.return_value = ["lost"]
    await container.recover_if_due()
    assert recover.await_count == 2
    expired.return_value = []
    container._next_idle_sweep = 0
    await container.recover_if_due()
    assert recover.await_count == 3
    coordinator.mode = "redis"
    await container.recover_if_due()
    assert recover.await_count == 4

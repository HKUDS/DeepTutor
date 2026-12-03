from unittest.mock import patch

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

"""Workspace management stays scoped to the authenticated account."""

from pathlib import Path

from fastapi import HTTPException
import pytest

from deeptutor.api.routers import workspace
from deeptutor.multi_user.context import reset_current_user, set_current_user
from deeptutor.multi_user.grants import learner_grant, save_grant
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.services.workspace import get_content_workspace_service


@pytest.fixture(autouse=True)
def isolated_storage(monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS", raising=False)


@pytest.mark.asyncio
async def test_personal_workspace_metadata_and_edits(as_user, mu_isolated_root):
    service = get_content_workspace_service()
    with as_user("alice"):
        listed = await workspace.list_workspaces()
        assert listed["root"] == "" and listed["migration"] is None
        assert listed["capabilities"] == {
            "manage_storage": False,
            "manage_files": False,
            "manage_resources": True,
            "manage_workspaces": True,
        }
        assert all(row["kind"] != "system" for row in listed["workspaces"])
        created = await workspace.create_workspace(
            workspace.CreateWorkspacePayload(
                name="Math", instructions="Read first", resources={"skills": []}
            )
        )
        row = created["workspace"]
        assert row["path"] == "" and not row["follows_root"]
        assert row["instructions"] == "Read first"
        assert row["resources"]["skills"] == []
        workspace_id = row["workspace_id"]
        root = service.binding_by_id(workspace_id).root
        assert root.is_relative_to(mu_isolated_root / "data" / "users" / "alice")
        assert str(mu_isolated_root) not in str(listed)
        assert (await workspace.get_workspace_settings())["path"] == ""
        for archived in (True, False):
            response = await workspace.update_registered_workspace(
                workspace_id,
                workspace.UpdateWorkspacePayload(name="Algebra", archived=archived),
            )
            assert response["workspace"]["archived"] == archived
            assert response["workspace"]["display_name"] == "Algebra"
            assert response["workspace"]["path"] == ""
        assert set(await workspace.workspace_resource_catalog()) == {
            "skills",
            "mcp",
            "knowledge_bases",
        }
        with pytest.raises(HTTPException, match="inaccessible") as error:
            await workspace.update_registered_workspace(
                workspace_id,
                workspace.UpdateWorkspacePayload(resources={"skills": ["forged"]}),
            )
        assert error.value.status_code == 400

    with as_user("bob"):
        assert workspace_id not in {
            row["workspace_id"] for row in (await workspace.list_workspaces())["workspaces"]
        }
        with pytest.raises(HTTPException) as error:
            await workspace.update_registered_workspace(
                workspace_id, workspace.UpdateWorkspacePayload(name="Stolen")
            )
        assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_non_admin_storage_endpoints_are_forbidden(as_user, mu_isolated_root):
    path = str(mu_isolated_root / "outside")
    with as_user("alice"):
        row = (await workspace.create_workspace(workspace.CreateWorkspacePayload(name="Math")))[
            "workspace"
        ]
        workspace_id = row["workspace_id"]
        for operation in (
            workspace.list_server_folders(path),
            workspace.validate_workspace(workspace.WorkspacePathPayload(path=path)),
            workspace.update_workspace(workspace.WorkspacePathPayload(path=path)),
            workspace.update_workspace(workspace.WorkspacePathPayload()),
            workspace.create_workspace(workspace.CreateWorkspacePayload(name="Other", path=path)),
            workspace.migrate_workspace_root(workspace.WorkspaceMigrationPayload(path=path)),
            workspace.migrate_registered_workspace(
                workspace_id, workspace.WorkspaceMigrationPayload(path=path)
            ),
            workspace.system_workspace_snapshot(),
        ):
            with pytest.raises(HTTPException) as error:
                await operation
            assert error.value.status_code == 403
        assert not Path(path).exists()


@pytest.mark.asyncio
async def test_learning_workspace_reads_and_resource_restrictions(as_user, seed_user):
    seed_user("bootstrap")
    student_id = seed_user("student")["id"]
    grant = learner_grant(student_id)
    save_grant(student_id, grant)
    with as_user(student_id):
        listed = await workspace.list_workspaces()
        assert listed["capabilities"]["manage_resources"] is False
        assert listed["capabilities"]["manage_workspaces"] is True
        created = await workspace.create_workspace(workspace.CreateWorkspacePayload(name="Math"))
        row = created["workspace"]
        assert row["path"] == ""
        assert row["resources"] is None
        for operation in (
            workspace.create_workspace(
                workspace.CreateWorkspacePayload(name="Other", resources={"skills": []})
            ),
            workspace.update_registered_workspace(
                row["workspace_id"], workspace.UpdateWorkspacePayload(resources={"skills": []})
            ),
            workspace.workspace_resource_catalog(),
            workspace.workspace_resource_usage("skills", "secret"),
            workspace.discover_workspace_data(),
        ):
            with pytest.raises(HTTPException) as error:
                await operation
            assert error.value.status_code == 403
        grant["learning_policy"]["allowed_surfaces"] = ["reading"]
        save_grant(student_id, grant)
        assert (await workspace.list_workspaces())["capabilities"]["manage_workspaces"] is False
        with pytest.raises(HTTPException) as error:
            await workspace.update_registered_workspace(
                row["workspace_id"], workspace.UpdateWorkspacePayload(archived=True)
            )
        assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_data_operation_metadata_hides_server_paths(as_user, mu_isolated_root):
    path = str(mu_isolated_root / "private")
    payload = {
        "id": "operation",
        "recovery_path": path,
        "installed_paths": [path],
        "plan": {
            "rows": [{"path": path, "error": f"Cannot access {path}"}],
            "blockers": [f"Cannot access {path}", "Choose a different destination workspace."],
        },
    }
    with as_user("alice"):
        result = await workspace._data_operation(lambda: payload)
        assert path not in str(result)
        assert "Choose a different destination workspace." in result["plan"]["blockers"]
        assert "recovery_path" not in result
    with as_user("admin", role="admin"):
        assert await workspace._data_operation(lambda: payload) == payload


@pytest.mark.asyncio
async def test_independent_administrator_storage_confined_to_account(mu_isolated_root, monkeypatch):
    root = mu_isolated_root / "data" / "users" / "admin-two"
    outside = mu_isolated_root / "data" / "users" / "alice"
    outside.mkdir(parents=True)
    deployment = mu_isolated_root / "shared"
    deployment.mkdir()
    monkeypatch.setenv("DEEPTUTOR_WORKSPACE_ROOT", str(deployment))
    monkeypatch.setenv("DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS", str(outside))
    monkeypatch.setenv("DEEPTUTOR_WORKSPACE_BROWSER_ROOTS", str(deployment))
    token = set_current_user(
        CurrentUser("admin-two", "admin-two", "admin", UserScope("user", "admin-two", root))
    )
    try:
        catalog = await workspace.list_workspaces()
        assert all(catalog["capabilities"].values())
        assert Path(catalog["root"]).is_relative_to(deployment / "outputs")
        assert all(row["path"] != str(deployment) for row in catalog["workspaces"])
        folders = await workspace.list_server_folders()
        assert Path(folders["path"]).is_relative_to(deployment / "outputs")
        assert folders["path"] != str(deployment)
        with pytest.raises(HTTPException) as error:
            await workspace.create_workspace(
                workspace.CreateWorkspacePayload(name="Other", path=str(outside))
            )
        assert error.value.status_code == 400
        assert not (outside / "outputs").exists()
        service = get_content_workspace_service()
        service._save_registration(
            {
                "workspace_id": "legacy",
                "owner_id": "admin-two",
                "path": str(outside),
                "kind": "workspace",
                "display_name": "Legacy registration",
                "created_at": "",
            }
        )
        # Historical metadata does not authorize copying another account's data.
        from deeptutor.services.workspace.models import WorkspaceError

        with pytest.raises(WorkspaceError, match="outside the workspace roots"):
            service.migrate_workspace("legacy", str(root / "new"))
        assert not (root / "new").exists()
    finally:
        reset_current_user(token)

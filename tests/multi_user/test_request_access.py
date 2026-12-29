"""Service access follows the bound account and rechecks live MCP grants."""

import asyncio
import os
import subprocess
import sys

import pytest

from deeptutor.multi_user.grants import save_grant
from deeptutor.multi_user.models import LOCAL_ADMIN_ID
from deeptutor.services.rag.pipelines.mcp import source
from deeptutor.services.workspace.public import public_workspace_row


@pytest.mark.asyncio
async def test_nested_accounts_restore_owner_and_recheck_grants(as_user, seed_user):
    seed_user("admin", role="admin")
    learner = seed_user("student")["id"]
    row = {"path": "/private"}
    tool = "mcp_demo_search"

    with as_user(learner):
        assert source.current_owner_id() == learner
        assert source.allowed_mcp_tools() == set()
        assert public_workspace_row(row)["path"] == ""
        save_grant(learner, {"mcp_tools": [tool]})
        assert await asyncio.to_thread(source.allowed_mcp_tools) == {tool}

        with as_user("primary", role="admin"):
            assert source.current_owner_id() == LOCAL_ADMIN_ID
            assert source.allowed_mcp_tools() is None
            assert public_workspace_row(row) == row
            save_grant(learner, {"mcp_tools": []})

        assert source.current_owner_id() == learner
        assert source.allowed_mcp_tools() == set()
        assert public_workspace_row(row)["path"] == ""

    assert source.current_owner_id() == LOCAL_ADMIN_ID
    assert source.allowed_mcp_tools() is None
    assert public_workspace_row(row) == row


def test_partner_cannot_list_its_owners_mcp_sources(as_user, monkeypatch):
    def unexpected_config_load(owner):
        pytest.fail(f"Partner tried to read MCP configuration for {owner}")

    monkeypatch.setattr(source, "load_user_mcp_config", unexpected_config_load)
    with as_user("partner_demo"):
        assert source.sources() == {}


def test_cli_home_selection_precedes_grant_lookup(tmp_path):
    # Use a fresh interpreter so other tests cannot pre-load the grant store.
    selected = tmp_path / "selected"
    grants = selected / "data/system/grants"
    grants.mkdir(parents=True)
    (grants / "student.json").write_text('{"mcp_tools":["mcp_demo_search"]}', encoding="utf-8")
    probe = """
import os, sys
from pathlib import Path
from deeptutor_cli.init_cmd import _reset_runtime_singletons
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.multi_user.paths import user_context
from deeptutor.services.request_access import allowed_mcp_tools

os.environ["DEEPTUTOR_HOME"] = sys.argv[1]
_reset_runtime_singletons()
scope = UserScope("user", "student", Path(sys.argv[1]) / "data/users/student")
with user_context(CurrentUser("student", "student", "user", scope)):
    assert allowed_mcp_tools() == {"mcp_demo_search"}
"""
    subprocess.run(
        [sys.executable, "-c", probe, str(selected)],
        env={**os.environ, "DEEPTUTOR_HOME": str(tmp_path / "initial")},
        check=True,
        timeout=30,
    )

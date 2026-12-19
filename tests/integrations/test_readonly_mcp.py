"""Protocol tests for the opt-in external learning MCP server."""

from __future__ import annotations

from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session
import pytest

from deeptutor.app import mcp_server


@pytest.mark.asyncio
async def test_stdio_shares_only_selected_learning_data(tmp_path):
    env = {**os.environ, "DEEPTUTOR_HOME": str(tmp_path)}
    subprocess.run(
        [
            sys.executable,
            "-m",
            "deeptutor_cli.main",
            "init",
            "--non-interactive",
            "--home",
            str(tmp_path),
        ],
        env=env,
        check=True,
        capture_output=True,
        timeout=60,
    )
    seed = """
import asyncio, json
from deeptutor.services.notebook import get_notebook_manager
from deeptutor.services.session import get_sqlite_session_store
from deeptutor.multi_user.knowledge_access import current_kb_manager
from deeptutor.services.workspace import get_content_workspace_service
from deeptutor.services.workspace.context import workspace_context
from deeptutor.services.rag.index_versioning import legacy_storage_dir
from llama_index.core.schema import TextNode
from llama_index.core.storage.docstore import SimpleDocumentStore

async def main():
    notebooks = get_notebook_manager()
    shared = notebooks.create_notebook("Shared")
    private = notebooks.create_notebook("Private")
    metadata_only = notebooks.create_notebook("Metadata only")
    notebooks.add_record([shared["id"]], "chat", "Fractions", "Explain fractions.", "A fraction represents part of a whole.", metadata={"private": "never export"})
    notebooks.add_record([shared["id"]], "chat", "Denominator", "What is the denominator?", "It counts equal parts.")
    notebooks.add_record([metadata_only["id"]], "chat", "Hidden", "Internal", "Never return")

    manager = current_kb_manager()
    for name in ("Shared KB", "Private KB"):
        kb_dir = manager.base_dir / name
        raw = kb_dir / "raw"
        raw.mkdir(parents=True)
        (raw / "notes.txt").write_text("A fraction represents part of a whole.")
        (raw / "second.txt").write_text("The denominator counts equal parts.")
        index = legacy_storage_dir(kb_dir)
        index.mkdir()
        docstore = SimpleDocumentStore()
        docstore.add_documents([TextNode(text="A fraction represents part of a whole.", id_="source-id", metadata={"file_name": "notes.txt", "file_path": str(raw / "notes.txt")})])
        docstore.persist(str(index / "docstore.json"))
        manager.register_knowledge_base(name)
    store = get_sqlite_session_store()
    await store.create_session(title="Shared Session", session_id="shared-session")
    await store.add_message("shared-session", "user", "Explain fractions.")
    await store.add_message("shared-session", "assistant", "A fraction represents part of a whole.")
    await store.create_session(title="Private Session", session_id="private-session")
    await store.add_message("private-session", "user", "private text")
    await store.create_session(title="Deleted Session", session_id="deleted-session")
    await store.soft_delete_session("deleted-session")
    other = get_content_workspace_service().create_workspace("Other")["workspace_id"]
    with workspace_context(other):
        foreign_store = get_sqlite_session_store()
        await foreign_store.create_session(title="Foreign Session", session_id="foreign-session")
        await foreign_store.add_message("foreign-session", "user", "other workspace text")
    print(json.dumps({"notebook": shared["id"], "metadata_only": metadata_only["id"], "private": private["id"]}))
asyncio.run(main())
"""
    data = json.loads(
        subprocess.run(
            [sys.executable, "-c", seed],
            env=env,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "deeptutor_cli.main",
            "mcp",
            "serve",
            "--workspace",
            "general",
            "--kb",
            "Shared KB",
            "--notebook-content",
            data["notebook"],
            "--notebook",
            data["metadata_only"],
            "--session",
            "shared-session",
            "--session",
            "deleted-session",
            "--session",
            "foreign-session",
        ],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == {
                "list_capabilities",
                "list_knowledge_bases",
                "search_knowledge",
                "list_notebooks",
                "get_learning_session",
                "list_learning_sessions",
                "get_notebook",
                "list_documents",
                "fetch_knowledge_source",
            }
            assert all(tool.annotations.readOnlyHint for tool in tools)
            assert all(tool.title and tool.outputSchema for tool in tools)
            search_tool = next(tool for tool in tools if tool.name == "search_knowledge")
            assert set(search_tool.outputSchema["required"]) == {"knowledge_base", "sources"}
            assert search_tool.annotations.openWorldHint is True
            capabilities = await client.call_tool("list_capabilities", {})
            assert not capabilities.isError
            assert any(row["name"] == "chat" for row in capabilities.structuredContent["result"])
            notebooks = await client.call_tool("list_notebooks", {})
            assert {row["name"] for row in notebooks.structuredContent["result"]} == {
                "Shared",
                "Metadata only",
            }
            notebook = await client.call_tool(
                "get_notebook", {"notebook_id": data["notebook"], "limit": 1}
            )
            assert not notebook.isError
            assert (
                notebook.structuredContent["records"][0]["output"]
                == "A fraction represents part of a whole."
            )
            assert notebook.structuredContent["next_offset"] == 1
            assert "metadata" not in notebook.structuredContent["records"][0]
            for notebook_id in (data["metadata_only"], data["private"]):
                denied = await client.call_tool("get_notebook", {"notebook_id": notebook_id})
                assert denied.isError
            sessions = await client.call_tool("list_learning_sessions", {})
            assert sessions.structuredContent["sessions"] == [
                {"id": "shared-session", "title": "Shared Session"}
            ]
            kbs = await client.call_tool("list_knowledge_bases", {})
            assert kbs.structuredContent["result"] == [
                {"name": "Shared KB", "provider": "llamaindex"}
            ]
            docs = await client.call_tool("list_documents", {"name": "Shared KB", "limit": 1})
            assert not docs.isError
            assert docs.structuredContent["documents"][0]["name"] == "notes.txt"
            assert docs.structuredContent["next_offset"] == 1
            source = await client.call_tool(
                "fetch_knowledge_source",
                {"name": "Shared KB", "chunk_id": "source-id", "limit": 10},
            )
            assert not source.isError, source.content
            assert source.structuredContent["source"]["source"] == "notes.txt"
            assert source.structuredContent["source"]["excerpt"] == "A fraction"
            assert source.structuredContent["next_offset"] == 10
            for tool, args in [
                ("list_documents", {"name": "Private KB"}),
                ("fetch_knowledge_source", {"name": "Private KB", "chunk_id": "source-id"}),
                ("fetch_knowledge_source", {"name": "Shared KB", "chunk_id": "missing"}),
            ]:
                assert (await client.call_tool(tool, args)).isError
            denied = await client.call_tool(
                "search_knowledge", {"name": "Private KB", "query": "test"}
            )
            assert denied.isError
            first = await client.call_tool(
                "get_learning_session", {"session_id": "shared-session", "limit": 1}
            )
            assert first.structuredContent["messages"] == [
                {"role": "user", "content": "Explain fractions."}
            ]
            assert first.structuredContent["next_offset"] == 1
            assert json.loads(first.content[0].text) == first.structuredContent
            for session_id in ("private-session", "deleted-session", "foreign-session", "missing"):
                result = await client.call_tool("get_learning_session", {"session_id": session_id})
                assert result.isError
                assert "private text" not in str(result.content)


@pytest.mark.asyncio
async def test_search_returns_projected_evidence_and_rejects_unshared(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "learning_scope", lambda _: nullcontext())
    (tmp_path / "Shared").mkdir()
    resource = SimpleNamespace(name="Shared", base_dir=tmp_path)
    monkeypatch.setattr(mcp_server, "_shared_kbs", lambda _: {"Shared": resource})
    search = AsyncMock(
        return_value={
            "sources": [
                {
                    "title": "Lesson",
                    "source": "/private/lesson.pdf",
                    "page": 3,
                    "chunk_id": "chunk",
                    "evidence_text": "A fraction represents part of a whole.",
                    "private_metadata": "not for export",
                }
            ]
        }
    )
    from deeptutor.services import rag

    constructor = Mock(return_value=SimpleNamespace(search=search))
    monkeypatch.setattr(rag, "RAGService", constructor)
    server = mcp_server.create_server(mcp_server.LearningAccess(""))
    async with create_connected_server_and_client_session(server) as client:
        denied = await client.call_tool("search_knowledge", {"name": "Other", "query": "test"})
        assert denied.isError
        assert not search.called
        result = await client.call_tool(
            "search_knowledge", {"name": "Shared", "query": "fractions", "top_k": 1}
        )
        assert not result.isError
        assert result.structuredContent["sources"] == [
            {
                "title": "Lesson",
                "source": "lesson.pdf",
                "page": "3",
                "chunk_id": "chunk",
                "excerpt": "A fraction represents part of a whole.",
            }
        ]
        constructor.assert_called_once_with(kb_base_dir=str(tmp_path), provider="llamaindex")
        search.assert_awaited_once_with(
            query="fractions",
            kb_name="Shared",
            top_k=1,
            rewrite=False,
            record_memory=False,
            local_index_only=True,
        )
        invalid = await client.call_tool(
            "search_knowledge", {"name": "Shared", "query": "test", "top_k": 100}
        )
        assert invalid.isError
        assert search.await_count == 1


@pytest.mark.parametrize("auth,pocketbase", [(True, ""), (False, "https://example.test")])
def test_shared_profile_is_rejected_even_with_disabled_process_override(
    monkeypatch, auth, pocketbase
):
    from deeptutor.services import config

    settings = SimpleNamespace(
        load_auth=lambda *, include_process_overrides: {
            "enabled": auth and not include_process_overrides
        },
        load_integrations=lambda *, include_process_overrides: {
            "pocketbase_url": "" if include_process_overrides else pocketbase,
        },
    )
    monkeypatch.setattr(config, "get_runtime_settings_service", lambda: settings)
    with pytest.raises(mcp_server.ToolError):
        mcp_server.check_local_profile()


def test_local_kb_directory_validation_rejects_redirected_paths(tmp_path):
    from deeptutor.services.rag.kb_paths import validate_local_kb_tree

    base = tmp_path / "knowledge_bases"
    kb = base / "Study"
    (kb / "raw").mkdir(parents=True)
    assert validate_local_kb_tree(base, "Study") == kb
    # A benign fixture alias tests only the deny-by-default path guard.
    (kb / "raw" / "alias").symlink_to(tmp_path / "unused")
    with pytest.raises(ValueError, match="redirected"):
        validate_local_kb_tree(base, "Study")


def test_session_store_rejects_noncanonical_path(monkeypatch, tmp_path):
    from deeptutor.services import path_service, session

    monkeypatch.setattr(mcp_server, "_scope_data_root", lambda: tmp_path)
    monkeypatch.setattr(
        path_service,
        "get_path_service",
        lambda: SimpleNamespace(get_chat_history_db=lambda: tmp_path / "other.db"),
    )
    open_store = Mock()
    monkeypatch.setattr(session, "get_sqlite_session_store", open_store)
    with pytest.raises(mcp_server.ToolError, match="unavailable"):
        mcp_server._checked_session_store()
    open_store.assert_not_called()

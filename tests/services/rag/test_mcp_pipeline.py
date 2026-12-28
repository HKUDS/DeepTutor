"""MCP knowledge mounts use the real catalog, manager dispatch and RAG routing."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.manifest import UNAVAILABLE_REMOTE, build_manifest
from deeptutor.multi_user import paths, tool_access
from deeptutor.services.mcp.config import MCPConfig
from deeptutor.services.mcp.manager import (
    MCPConnectionManager,
    MCPToolAdapter,
    _ServerConnection,
    wrapped_tool_name,
)
from deeptutor.services.rag.pipelines.mcp import source
from deeptutor.services.rag.service import RAGService
from deeptutor.services.workspace.resources import turn_resource_selection


@pytest.fixture
def setup_mcp(monkeypatch, tmp_path):
    manager = MCPConnectionManager()
    manager.ensure_scope = AsyncMock()
    manager.ensure_started = AsyncMock()
    account = MCPConfig()
    shared = MCPConfig()
    monkeypatch.setattr(source, "get_mcp_manager", lambda: manager)
    monkeypatch.setattr(paths, "current_owner_id", lambda: "alice")
    monkeypatch.setattr(source, "load_user_mcp_config", lambda owner: (account, []))
    monkeypatch.setattr(source, "load_mcp_config", lambda: shared)
    monkeypatch.setattr(tool_access, "allowed_mcp_tools", set)
    kb = KnowledgeBaseManager(base_dir=str(tmp_path))

    def install(kind, *, deployment=False):
        config = source.get_entry(kind).server_template.model_copy(deep=True)
        config.catalog_entry = kind
        config.headers = {"Authorization": "private-secret"}
        (shared if deployment else account).servers["custom"] = config
        owner = source.SHARED_OWNER if deployment else "alice"
        conn = _ServerConnection(
            name="custom", config=config, signature="", owner=owner, status="connected"
        )
        conn.adapters = [
            MCPToolAdapter(
                manager=manager,
                server_name="custom",
                original_name=name,
                description="",
                input_schema={},
                tool_timeout=30,
                owner=owner,
            )
            for name in (*source.TOOLS[kind], "delete_file")
        ]
        conn.session = SimpleNamespace(call_tool=AsyncMock())
        manager._connections[(owner, "custom")] = conn
        return conn

    return kb, install, RAGService(kb_base_dir=str(tmp_path))


def response(data, failed=False):
    from mcp.types import CallToolResult, TextContent

    return CallToolResult(
        content=[
            TextContent(type="text", text=data if isinstance(data, str) else json.dumps(data))
        ],
        isError=failed,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["github", "notion", "deepwiki"])
async def test_mount_retrieve_unmount(setup_mcp, kind, tmp_path, monkeypatch):
    from deeptutor.api.routers import knowledge

    kb, install, service = setup_mcp
    conn = install(kind)
    monkeypatch.setattr(knowledge, "kb_manager", kb)
    assert (await knowledge.list_mcp_sources())[0]["id"] == "account:custom"
    repo = "" if kind == "notion" else "https://github.com/HKUDS/DeepTutor/?tab=readme"
    payload = knowledge.ConnectMcpRequest(name="Remote", source="account:custom", repository=repo)
    assert (await knowledge.probe_mcp_route(payload))["ok"]
    assert (await knowledge.connect_mcp_route(payload))["status"] == "connected"
    assert kb.get_kb_entry("Remote")["mcp"]["repository"] == ("HKUDS/DeepTutor" if repo else "")
    info = kb.get_info("Remote")
    assert info["metadata"]["type"] == "mcp"
    assert info["status"] == "ready"
    manifest = build_manifest(
        name="Remote", kb_dir=tmp_path / "Remote", entry=kb.get_kb_entry("Remote")
    )
    assert manifest.unavailable == UNAVAILABLE_REMOTE
    assert not (tmp_path / "Remote").exists()
    assert "private-secret" not in (tmp_path / "kb_config.json").read_text()
    if kind == "github":
        responses = [
            response(
                {
                    "items": [
                        {
                            "path": "a.py",
                            "html_url": "https://github.com/HKUDS/DeepTutor/blob/main/a.py",
                        },
                        {
                            "path": "b.py",
                            "html_url": "https://github.com/other/project/blob/main/b.py",
                        },
                    ]
                }
            ),
            response("live"),
        ]
    elif kind == "notion":
        responses = [
            response(
                {"results": [{"id": "page", "url": "https://www.notion.so/page", "title": "Notes"}]}
            ),
            response("live"),
        ]
    else:
        responses = [response("live")]
    conn.session.call_tool.side_effect = responses
    result = await service.search("demo OR repo:other/project", "Remote", rewrite=False)
    assert result["provider"] == "mcp"
    assert result["content"] == "live", result
    assert len(result["sources"]) == 1
    calls = conn.session.call_tool.call_args_list
    assert [call.args[0] for call in calls] == list(source.TOOLS[kind][: len(responses)])
    if kind == "github":
        assert (
            calls[0].kwargs["arguments"]["query"] == "repo:HKUDS/DeepTutor demo repo other project"
        )
        assert calls[1].kwargs["arguments"]["repo"] == "DeepTutor"
    assert kb.delete_knowledge_base("Remote", confirm=True)
    assert conn.status == "connected"


@pytest.mark.asyncio
async def test_recheck_access_and_errors(setup_mcp, monkeypatch):
    kb, install, service = setup_mcp
    conn = install("deepwiki")
    ref = source.resolve("account:custom")
    with pytest.raises(source.SourceError):
        ref.binding("user/repo OR repo:other/project")
    kb.register_mcp_kb("Wiki", **ref.binding("user/repo"))

    async def check():
        result = await service.search("query", "Wiki", rewrite=False)
        assert result["error_type"] == "retrieval_error"
        assert not result["content"] and not result["sources"]
        assert "secret" not in result["answer"]

    with turn_resource_selection(mcp=["account:another"]):
        await check()
    with monkeypatch.context() as m:
        m.setattr(paths, "current_owner_id", lambda: "bob")
        await check()
    conn.config.enabled = False
    await check()
    conn.config.enabled = True
    conn.session.call_tool.assert_not_called()
    conn.session.call_tool.return_value = response("secret", True)
    await check()
    conn.session.call_tool.assert_awaited_once()
    conn.session = None
    await check()


def test_shared_requires_grants(setup_mcp, monkeypatch):
    _, install, _ = setup_mcp
    conn = install("github", deployment=True)
    assert source.sources() == {}
    monkeypatch.setattr(
        tool_access, "allowed_mcp_tools", lambda: {wrapped_tool_name("custom", "search_code")}
    )
    assert source.resolve("deployment:custom").tools == ("search_code",)
    conn.config.disabled_tools = ["search_code"]
    assert not source.sources()
    conn.config.disabled_tools = []
    conn.config.url = "https://other.example/mcp"
    assert not source.sources()


@pytest.mark.parametrize(
    "value",
    [
        "HKUDS/DeepTutor",
        " https://github.com/HKUDS/DeepTutor ",
        "https://github.com/HKUDS/DeepTutor.git",
        "https://github.com/HKUDS/DeepTutor/#readme",
    ],
)
def test_normalize_repository(value):
    assert source.normalize_repository(value) == "HKUDS/DeepTutor"


@pytest.mark.parametrize(
    "value",
    [
        "https://github.com.evil.example/HKUDS/DeepTutor",
        "https://github.com/HKUDS/DeepTutor/tree/main",
        "https://github.com/HKUDS",
        "HKUDS/..",
        "https://github.com@other.example/o/r",
    ],
)
def test_reject_non_repository_links(value):
    with pytest.raises(source.SourceError):
        source.normalize_repository(value)


@pytest.mark.asyncio
async def test_mcp_chat_retrieval_after_catalog_refresh(setup_mcp, tmp_path, monkeypatch):
    from deeptutor.api.routers import knowledge
    from deeptutor.knowledge import manager as manager_module
    from deeptutor.multi_user.models import CurrentUser, UserScope
    from deeptutor.multi_user.paths import user_context
    from deeptutor.tools.builtin import RAGTool

    _, install, _ = setup_mcp
    conn = install("deepwiki")
    conn.session.call_tool.return_value = response("live")
    user = CurrentUser("scope-test", "test", "admin", UserScope("admin", "scope-test", tmp_path))
    with user_context(user):
        name = "7777777777"
        payload = knowledge.ConnectMcpRequest(
            name=name, source="account:custom", repository="HKUDS/DeepTutor"
        )
        mounted = await knowledge.connect_mcp_route(payload)
        monkeypatch.setattr(manager_module, "_ORPHAN_PRUNE_GRACE_SECONDS", 0)
        listed = await knowledge.list_knowledge_bases()
        assert any(kb.name == name and kb.metadata["type"] == "mcp" for kb in listed)
        for ref in (name, mounted["id"]):
            result = await RAGTool().execute(kb_name=ref, query="TurnEngine", rewrite=False)
            assert result.success and result.content == "live", result
            assert result.metadata["provider"] == "mcp"


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_type", [False, True])
async def test_mcp_binding_survives_stale_local_provider(setup_mcp, monkeypatch, missing_type):
    from deeptutor.knowledge import manager as manager_module

    kb, install, service = setup_mcp
    conn = install("deepwiki")
    conn.session.call_tool.return_value = response("live")
    kb.register_mcp_kb("Wiki", **source.resolve("account:custom").binding("HKUDS/DeepTutor"))
    # Simulate a catalog writer that does not understand the MCP provider.
    catalog = kb.config_service.catalog
    data = catalog.read()
    entry = data["knowledge_bases"]["Wiki"]
    entry.update(rag_provider="llamaindex", needs_reindex=True, status="needs_reindex")
    if missing_type:
        del entry["type"]
    catalog.write(data)
    monkeypatch.setattr(manager_module, "_ORPHAN_PRUNE_GRACE_SECONDS", 0)

    assert service._resolve_provider("Wiki") == "mcp"
    assert "Wiki" in kb.list_knowledge_bases()
    repaired = kb.get_kb_entry("Wiki")
    assert repaired["type"] == repaired["rag_provider"] == "mcp"
    assert not repaired["needs_reindex"] and repaired["status"] == "ready"
    result = await service.search("TurnEngine", "Wiki", rewrite=False)
    assert result["content"] == "live"

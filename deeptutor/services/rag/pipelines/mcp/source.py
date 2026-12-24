"""Resolve a catalog connection under the current caller's live MCP policy."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import re
from typing import Any

from deeptutor.core.identities import is_partner_user_id
from deeptutor.multi_user.context import get_current_user
from deeptutor.multi_user.paths import current_owner_id
from deeptutor.multi_user.tool_access import allowed_mcp_tools
from deeptutor.services.mcp import get_mcp_manager, load_mcp_config
from deeptutor.services.mcp.catalog import get_entry
from deeptutor.services.mcp.manager import SHARED_OWNER, MCPResponse, wrapped_tool_name
from deeptutor.services.mcp.user_config import load_user_mcp_config
from deeptutor.services.workspace.resources import current_resources

# Only these read operations may ever be dispatched by this provider.
TOOLS = {
    "github": ("search_code", "get_file_contents"),
    "notion": ("notion-search", "notion-fetch"),
    "deepwiki": ("ask_wiki_question", "ask_question"),
}


class SourceError(ValueError):
    """A safe, user-visible error without server response bodies or credentials."""


def normalize_repository(value: str) -> str:
    """Store only owner/repository, never a pasted URL or its query parameters."""
    value = value.strip()
    link = re.fullmatch(
        r"https?://(?:www\.)?github\.com/([^/?#]+/[^/?#]+)/?(?:[?#].*)?",
        value,
        re.IGNORECASE | re.ASCII,
    )
    repository = (link[1] if link else value.removesuffix("/")).removesuffix(".git")
    if not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[\w.-]{1,100}", repository, re.ASCII
    ) or repository.split("/")[-1] in {".", ".."}:
        raise SourceError("Enter a GitHub repository URL or owner/repository.")
    return repository


@dataclass(frozen=True)
class Source:
    id: str
    catalog: str
    owner: str
    name: str
    url: str
    timeout: int
    tools: tuple[str, ...]
    repo_parameter: str = "repoName"

    def binding(self, repository: str) -> dict[str, str]:
        if self.catalog == "notion":
            if repository:
                raise SourceError("Notion does not accept a repository.")
        else:
            repository = normalize_repository(repository)
        return dict(
            source=self.id,
            catalog_entry=self.catalog,
            repository=repository,
            owner=current_owner_id(),
        )

    async def connect(self) -> Source:
        manager = get_mcp_manager()
        try:
            async with asyncio.timeout(12):
                if self.owner == SHARED_OWNER:
                    await manager.ensure_started()
                else:
                    await manager.ensure_scope(self.owner)
        except Exception as exc:
            raise SourceError("MCP connection failed. Reconnect the server.") from exc
        live = {
            a.original_name: a
            for a in manager.adapters_for(self.owner)
            if a.provider_id == self.name
        }
        tools = tuple(t for t in self.tools if t in live)
        if not tools or (self.catalog != "deepwiki" and TOOLS[self.catalog][0] not in tools):
            raise SourceError("Reconnect the MCP server and enable its search tool.")
        schema = live[tools[0]].get_definition().raw_parameters or {}
        properties = schema.get("properties", {})
        repo_parameter = "repo_name" if "repo_name" in properties else "repoName"
        return replace(self, tools=tools, repo_parameter=repo_parameter)

    async def call(self, tool: str, **arguments: Any) -> MCPResponse:
        if tool not in self.tools:
            raise SourceError("MCP tool unavailable.")
        result = await get_mcp_manager().call_tool_result(
            self.owner, self.name, tool, arguments, timeout=self.timeout, expected_url=self.url
        )
        if not isinstance(result, MCPResponse) or result.failed:
            raise SourceError("MCP retrieval failed. Check the connection and access permissions.")
        return result


def sources() -> dict[str, Source]:
    if is_partner_user_id(get_current_user().id):
        return {}
    owner = current_owner_id()
    allowed = current_resources().mcp
    grant = allowed_mcp_tools()
    personal, _ = load_user_mcp_config(owner)
    result = {}
    for origin, account, config in (
        ("account", owner, personal),
        ("deployment", SHARED_OWNER, load_mcp_config()),
    ):
        for name, cfg in config.servers.items():
            key = f"{origin}:{name}"
            if not cfg.enabled or (allowed is not None and key not in allowed):
                continue
            catalog = cfg.catalog_entry
            if catalog not in TOOLS:
                continue
            entry = get_entry(catalog)
            if (
                not entry
                or cfg.url != entry.server_template.url
                or cfg.resolved_type() != "streamableHttp"
            ):
                continue
            tools = tuple(
                t
                for t in TOOLS[catalog]
                if cfg.tool_allowed(t, wrapped_tool_name(name, t))
                and (origin == "account" or grant is None or wrapped_tool_name(name, t) in grant)
            )
            if tools and (catalog == "deepwiki" or TOOLS[catalog][0] in tools):
                result[key] = Source(key, catalog, account, name, cfg.url, cfg.tool_timeout, tools)
    return result


def resolve(source: str) -> Source:
    selected = sources().get(source)
    if not selected:
        raise SourceError("MCP source unavailable. Check server and workspace permissions.")
    return selected

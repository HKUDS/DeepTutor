"""
Tool Registry
=============

Central registry that discovers and manages all tools (built-in and plugin).
Provides lookup, listing, and OpenAI schema generation.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any

from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolPromptHints
from deeptutor.modules.catalog import contribution_enabled
from deeptutor.plugins.entry_points import load_entry_point_group
from deeptutor.tools.builtin_specs import (
    BUILTIN_TOOL_NAMES,
    BUILTIN_TOOL_SPEC_BY_NAME,
    TOOL_ALIASES,
    BuiltinToolSpec,
)
from deeptutor.tools.prompting import compose_prompt_text

logger = logging.getLogger(__name__)


class ToolRegistry:
    """
    Singleton-ish registry of all available tools.

    Usage::

        registry = ToolRegistry()
        registry.load_builtins()
        rag = registry.get("rag")
        result = await rag.execute(query="hello")
    """

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}
        self._builtin_specs: dict[str, BuiltinToolSpec] = {}

    def without(self, names: tuple[str, ...]) -> ToolRegistry:
        """为本轮排除指定工具，同时覆盖已加载实例和延迟加载的内置工具。"""
        registry = ToolRegistry()
        registry._tools = {k: v for k, v in self._tools.items() if k not in names}
        registry._builtin_specs = {k: v for k, v in self._builtin_specs.items() if k not in names}
        return registry

    def register(self, tool: BaseTool) -> None:
        name = tool.name
        self._tools[name] = tool
        logger.debug("Registered tool: %s", name)

    def unregister(self, name: str) -> None:
        """Remove a tool (no-op when absent). Used by MCP reloads."""
        self._tools.pop(name, None)

    def deferred_tools(self) -> list[BaseTool]:
        """Tools flagged for progressive disclosure (see ``BaseTool.deferred``)."""
        return [t for t in self._tools.values() if getattr(t, "deferred", False)]

    def load_builtins(self) -> None:
        """Register import-cheap descriptors for all built-in tools."""
        self._builtin_specs.update(BUILTIN_TOOL_SPEC_BY_NAME)

    def _load_builtin(self, name: str) -> BaseTool | None:
        spec = self._builtin_specs.get(name)
        if spec is None:
            return None
        try:
            tool = spec.create()
        except Exception:
            logger.warning("Failed to instantiate built-in tool %s", spec.class_path, exc_info=True)
            return None
        existing = self._tools.get(name)
        if existing is not None:
            return existing
        self._tools[name] = tool
        logger.debug("Loaded built-in tool: %s", name)
        return tool

    def load_plugins(self) -> None:
        from deeptutor.plugins.registry import PluginRegistry
        from deeptutor.plugins.runtime import load_enabled_tools

        def coerce(name, loaded):
            candidate = loaded() if inspect.isclass(loaded) else loaded
            if callable(candidate) and not isinstance(candidate, BaseTool):
                candidate = candidate()
            if not isinstance(candidate, BaseTool):
                return None
            if candidate.name in BUILTIN_TOOL_SPEC_BY_NAME or candidate.name in self._tools:
                return None
            return candidate

        for tool in (
            *load_entry_point_group("deeptutor.tools", coerce, log=logger),
            *load_enabled_tools(PluginRegistry()),
        ):
            if tool.name not in BUILTIN_TOOL_SPEC_BY_NAME and tool.name not in self._tools:
                self.register(tool)

    def _resolve_request(
        self,
        name: str,
        kwargs: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        if name in self._tools:
            return name, dict(kwargs or {})

        resolved_name, default_kwargs = TOOL_ALIASES.get(name, (name, {}))
        merged_kwargs = {**default_kwargs, **(kwargs or {})}

        return resolved_name, merged_kwargs

    def resolve_request(
        self,
        name: str,
        kwargs: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Return the canonical tool name and alias-defaulted arguments."""
        return self._resolve_request(name, kwargs)

    def get(self, name: str) -> BaseTool | None:
        resolved_name, _ = self._resolve_request(name)
        if not contribution_enabled("tools", resolved_name):
            return None
        return self._tools.get(resolved_name) or self._load_builtin(resolved_name)

    def list_tools(self) -> list[str]:
        builtin = [name for name in BUILTIN_TOOL_NAMES if name in self._builtin_specs]
        return [
            name
            for name in [
                *builtin,
                *(name for name in self._tools if name not in self._builtin_specs),
            ]
            if contribution_enabled("tools", name)
        ]

    def get_enabled(self, names: list[str]) -> list[BaseTool]:
        """Return tool instances for the given names (skipping unknown)."""
        enabled: list[BaseTool] = []
        seen: set[str] = set()
        for name in names:
            tool = self.get(name)
            if tool is None or tool.name in seen:
                continue
            enabled.append(tool)
            seen.add(tool.name)
        return enabled

    def get_definitions(self, names: list[str] | None = None) -> list[ToolDefinition]:
        """Return definitions for *names* (or all if None)."""
        tools = self.get_enabled(self.list_tools()) if names is None else self.get_enabled(names)
        return [t.get_definition() for t in tools]

    def get_prompt_hints(
        self,
        names: list[str],
        language: str = "en",
    ) -> list[tuple[str, ToolPromptHints]]:
        """Return prompt hints for the given tool names."""
        entries: list[tuple[str, ToolPromptHints]] = []
        for tool in self.get_enabled(names):
            entries.append((tool.name, tool.get_prompt_hints(language=language)))
        return entries

    def build_prompt_text(
        self,
        names: list[str],
        format: str = "list",
        language: str = "en",
        **opts: Any,
    ) -> str:
        """Compose prompt text for the given tools."""
        return compose_prompt_text(
            self.get_prompt_hints(names, language=language),
            format=format,
            language=language,
            **opts,
        )

    def build_openai_schemas(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        """Build OpenAI function-calling tool schemas."""
        return [d.to_openai_schema() for d in self.get_definitions(names)]

    async def execute(self, name: str, /, **kwargs: Any):
        """Resolve aliases, execute the tool, and return its ToolResult.

        ``name`` (the tool to run) is positional-only so it never collides
        with a tool argument that happens to also be called ``name`` — e.g.
        ``read_skill(name=...)`` or an MCP tool whose schema declares a
        ``name`` parameter. All callers already pass the tool name
        positionally.
        """
        resolved_name, resolved_kwargs = self._resolve_request(name, kwargs)
        tool = self.get(resolved_name)
        if tool is None:
            raise KeyError(f"Unknown tool: {name}")
        return await tool.execute(**resolved_kwargs)


_default_registry: ToolRegistry | None = None
_default_plugin_scope: tuple[str, int, int] | None = None


def get_tool_registry() -> ToolRegistry:
    """Return the global ToolRegistry (creating & loading builtins on first call)."""
    global _default_registry, _default_plugin_scope
    from deeptutor.plugins.registry import PluginRegistry

    path = PluginRegistry().state_path
    try:
        stat = path.stat()
        scope = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    except FileNotFoundError:
        scope = (str(path.resolve()), 0, 0)
    if _default_registry is None or _default_plugin_scope != scope:
        _default_plugin_scope = scope
        shared = (
            [
                tool
                for tool in _default_registry._tools.values()
                if getattr(tool, "provider_kind", "") == "mcp"
                and getattr(tool, "owner", None) == "_shared"
            ]
            if _default_registry is not None
            else []
        )
        _default_registry = ToolRegistry()
        _default_registry.load_builtins()
        for tool in shared:
            _default_registry.register(tool)
        _default_registry.load_plugins()
    return _default_registry

"""Assemble one turn's external-provider tool surface.

This is the composition seam that used to live inline in the chat pipeline:
start the providers, work out what this caller may use, filter the pool,
build the progressive-disclosure loader, and render the manifest block. It
lives here so the policy is testable on its own and so a second consumer (or
a second provider kind) does not mean a second copy inside a pipeline.

Contract: :func:`build_tool_view` **never raises**. A provider that is down,
misconfigured, or slow degrades to "no external tools this turn" — the turn
itself must still run.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from typing import Any, Iterable

from deeptutor.core.tool_protocol import BaseTool, ToolLookup, ToolResult
from deeptutor.runtime.providers.allowlist import Allowlist
from deeptutor.runtime.providers.authorize import authorize_mcp_tools
from deeptutor.runtime.providers.scope import ToolScope
from deeptutor.runtime.registry.deferred_tools import (
    DeferredToolLoader,
    render_deferred_tools_manifest,
)
from deeptutor.runtime.registry.scoped_registry import ScopedToolRegistry

logger = logging.getLogger(__name__)

#: Ceiling on connecting a caller's own servers. This runs before the turn's
#: first stream event, so it is the one place a slow third-party host could
#: present as "DeepTutor hung".
_OWNER_SCOPE_TIMEOUT_S = 3.0

#: Provider kinds whose admission depends on ``_build``'s authorisation
#: pipeline (grants, workspace selection, ownership). Never admitted by the
#: degraded fallback path.
_AUTHORIZED_PROVIDER_KINDS = frozenset({"mcp", "cli"})

_DEFAULT_REFUSAL = (
    "This tool is not available in this conversation. Only the tools listed in "
    "the prompt can be called."
)

#: MCP connection states indicating a configured server is transiently
#: unavailable (as opposed to explicitly disabled or connected).
_UNAVAILABLE_SERVER_STATUSES = frozenset({"connecting", "error", "needs_auth"})
_COMPLETE_SERVER_STATUSES = frozenset({"connected", "disabled"})


@dataclass(frozen=True)
class ProviderToolView:
    """One turn's resolved provider surface."""

    #: Registry the turn should use for lookup and dispatch (scoped view).
    registry: ToolLookup
    #: ``None`` when this turn has no external tools at all.
    loader: DeferredToolLoader | None
    #: Provider tools visible this turn — the manifest's contents, and what
    #: the context-budget chip counts as "unloaded extended tools".
    pool: tuple[BaseTool, ...]
    #: Rendered ``extended_tools`` system-prompt block ("" when suppressed).
    manifest: str

    @classmethod
    def empty(cls, registry: ToolLookup) -> "ProviderToolView":
        return cls(registry=registry, loader=None, pool=(), manifest="")

    def attach(self, tool_schemas: list[dict[str, Any]]) -> None:
        """Add already-loaded schemas and bind the turn's live schema list.

        The loader appends to this list as the model calls ``load_tools``, and
        the agent loop re-reads it every round, so tools become callable
        without rebuilding the request.
        """
        if self.loader is None:
            return
        tool_schemas.extend(self.loader.initial_schemas())
        self.loader.bind_live_schemas(tool_schemas)


async def build_tool_view(
    *,
    base_registry: ToolLookup,
    scope: ToolScope,
    language: str = "en",
    refusal_message: str = "",
    overlay_tools: Iterable[BaseTool] = (),
    preloaded_names: Iterable[str] = (),
) -> ProviderToolView:
    """Resolve the provider tools *scope* may use this turn."""
    overlay: tuple[BaseTool, ...] = ()
    try:
        overlay = tuple(overlay_tools)
        return await _build(
            base_registry=base_registry,
            scope=scope,
            language=language,
            refusal_message=refusal_message,
            overlay_tools=overlay,
            preloaded_names=frozenset(preloaded_names),
        )
    except Exception:
        logger.warning("provider tool view assembly failed; continuing without", exc_info=True)
        return degraded_tool_view(
            base_registry=base_registry,
            overlay_tools=overlay,
            refusal_message=refusal_message,
        )


class _DenyAllRegistry:
    """Last-resort lookup: exposes nothing and refuses every execution.

    Used only when the scoped registry itself cannot be constructed; it keeps
    the fail-closed posture without delegating to the unfiltered base.
    """

    def __init__(self, refusal_message: str) -> None:
        self._refusal_message = refusal_message or _DEFAULT_REFUSAL

    def get(self, name: str) -> BaseTool | None:
        return None

    def get_enabled(self, names: list[str]) -> list[BaseTool]:
        return []

    def get_definitions(self, names: list[str] | None = None) -> list[Any]:
        return []

    def deferred_tools(self) -> list[BaseTool]:
        return []

    def list_tools(self) -> list[str]:
        return []

    def build_openai_schemas(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        return []

    def get_prompt_hints(self, names: list[str], language: str = "en") -> list[tuple[str, Any]]:
        return []

    def build_prompt_text(
        self,
        names: list[str],
        format: str = "list",
        language: str = "en",
        **opts: Any,
    ) -> str:
        return ""

    async def execute(self, name: str, /, **kwargs: Any) -> ToolResult:
        return ToolResult(content=self._refusal_message, success=False)


def degraded_tool_view(
    *,
    base_registry: ToolLookup,
    overlay_tools: Iterable[BaseTool] = (),
    refusal_message: str = "",
) -> ProviderToolView:
    """Fail-closed view: deny provider tools, keep resource-bound overlays.

    MCP / CLI adapters only enter a turn after ``_build`` has applied grant,
    workspace-selection and ownership checks. When that path fails those checks
    never ran, so such tools are dropped here; resource-bound overlays
    (e.g. PageIndex SDK tools, authorised by possessing the selected resource)
    stay callable. Never raises.
    """
    try:
        overlay = tuple(overlay_tools)
    except Exception:
        logger.warning("overlay tools unavailable for degraded view", exc_info=True)
        overlay = ()
    safe_overlay: list[BaseTool] = []
    safe_names: list[str] = []
    for tool in overlay:
        try:
            if getattr(tool, "provider_kind", "") in _AUTHORIZED_PROVIDER_KINDS:
                continue
            name = tool.name
        except Exception:
            continue
        if not name:
            continue
        safe_overlay.append(tool)
        safe_names.append(name)
    try:
        registry: ToolLookup = ScopedToolRegistry(
            base=base_registry,
            overlay=safe_overlay,
            allowed=Allowlist.of(safe_names),
            refusal_message=refusal_message,
        )
    except Exception:
        logger.warning("fallback scoped registry failed; denying all provider tools", exc_info=True)
        registry = _DenyAllRegistry(refusal_message)
    return ProviderToolView.empty(registry)


async def _build(
    *,
    base_registry: ToolLookup,
    scope: ToolScope,
    language: str,
    refusal_message: str,
    overlay_tools: tuple[BaseTool, ...],
    preloaded_names: frozenset[str],
) -> ProviderToolView:
    from deeptutor.services.mcp import get_mcp_manager, load_loaded_tools

    manager = get_mcp_manager()
    check_shared = scope.workspace_mcp is None or any(
        r.startswith("deployment:") for r in scope.workspace_mcp
    )
    check_owned = scope.workspace_mcp is None or any(
        r.startswith("account:") for r in scope.workspace_mcp
    )
    if check_shared:
        await manager.ensure_started()

    shared_pool = list(base_registry.deferred_tools())
    adapters_for = getattr(manager, "adapters_for", None)
    if callable(adapters_for):
        from deeptutor.services.mcp.manager import SHARED_OWNER

        shared_pool = [
            tool
            for tool in shared_pool
            if not (
                getattr(tool, "provider_kind", "") == "mcp"
                and getattr(tool, "owner", None) == SHARED_OWNER
            )
        ]
        shared_pool.extend(adapters_for(SHARED_OWNER))
    owned_pool, owned_incomplete = (
        await _owned_tools(manager, scope) if check_owned else ([], False)
    )
    cli_pool = _cli_app_tools(scope)
    if not shared_pool and not owned_pool and not cli_pool and not overlay_tools:
        return ProviderToolView.empty(base_registry)

    allowed = authorize_mcp_tools(
        scope=scope,
        user_grant=_user_grant(scope),
        # Servers the caller configured themselves are authorised by ownership:
        # the admin grant governs the deployment's shared servers, and applying
        # it here would make self-service configuration silently useless.
        owned_names=[tool.get_definition().name for tool in owned_pool],
    )
    # CLI apps are authorised by *app id*, not by tool name, and by a different
    # grant field — so their decision is made in ``cli_apps.provider`` and the
    # names it approved are widened in here. Widening an unrestricted allowlist
    # is identity, so an administrator is unaffected.
    allowed = allowed.widen(tool.get_definition().name for tool in cli_pool)
    # Resource-bound overlays (including PageIndex SDK tools) are authorised by
    # possession of the selected resource and live only in this turn's registry.
    allowed = allowed.widen(tool.get_definition().name for tool in overlay_tools)

    if scope.workspace_mcp is not None:
        from deeptutor.core.tool_protocol import provider_identity
        from deeptutor.services.mcp.manager import SHARED_OWNER

        workspace_names = []
        for tool in (*shared_pool, *owned_pool, *cli_pool, *overlay_tools):
            kind, server = provider_identity(tool)
            origin = (
                "deployment" if getattr(tool, "owner", SHARED_OWNER) == SHARED_OWNER else "account"
            )
            if kind != "mcp" or f"{origin}:{server}" in scope.workspace_mcp:
                workspace_names.append(tool.name)
        allowed = allowed.narrow(Allowlist.of(workspace_names))

    pool = tuple(
        tool
        for tool in (*shared_pool, *owned_pool, *cli_pool, *overlay_tools)
        if allowed.allows(tool.get_definition().name)
    )
    registry = ScopedToolRegistry(
        base=base_registry,
        # Owner-scoped tools live only in this turn's overlay — they are never
        # published to the process registry, so two accounts whose servers share
        # a name cannot resolve to each other's session.
        overlay=[
            *(tool for tool in shared_pool if getattr(tool, "provider_kind", "") == "mcp"),
            *owned_pool,
            *cli_pool,
            *overlay_tools,
        ],
        allowed=allowed,
        refusal_message=refusal_message,
    )
    if not pool:
        # Nothing authorised: no manifest, no loader — but keep the scoped
        # registry so dispatch still refuses names the model may invent.
        return ProviderToolView(registry=registry, loader=None, pool=(), manifest="")

    persisted_loaded = load_loaded_tools(scope.session_id)
    discovery_incomplete = owned_incomplete
    if not discovery_incomplete and persisted_loaded and scope.workspace_mcp is None:
        from deeptutor.services.mcp.manager import SHARED_OWNER

        if check_shared and _has_unavailable_servers(manager, SHARED_OWNER):
            discovery_incomplete = True
        elif (
            check_owned
            and scope.owner_id
            and not scope.is_partner
            and _has_unavailable_servers(manager, scope.owner_id)
        ):
            discovery_incomplete = True

    loader = DeferredToolLoader(
        registry=registry,
        session_id=scope.session_id,
        # Resource-authorised tools are preloaded: holding the resource is the
        # permission, so the model should not have to spend a `load_tools`
        # round-trip before its first retrieval.
        loaded=persisted_loaded | set(preloaded_names),
        allowed=allowed.as_set(),
        prune_missing=not discovery_incomplete,
    )
    manifest = (
        ""
        if scope.exclusive_capability
        else render_deferred_tools_manifest(list(pool), language=language)
    )
    return ProviderToolView(registry=registry, loader=loader, pool=pool, manifest=manifest)


async def _owned_tools(manager: Any, scope: ToolScope) -> tuple[list[BaseTool], bool]:
    """Tools from servers this caller configured for themselves.

    Returns ``(tools, incomplete)`` where ``incomplete`` is ``True`` when the
    scope timed out or failed rather than completing discovery.

    Bounded by a per-scope timeout: connecting somebody's own remote server is a
    network round-trip on the turn's critical path, before a single stream event
    has been emitted. A slow server must cost this turn its own tools, not the
    whole turn's first token.
    """
    if scope.is_partner or not scope.owner_id:
        # A partner has no account of its own, so it has no self-configured
        # servers; its surface is the deployment's, filtered by its own list.
        return [], False
    try:
        return (
            list(
                await asyncio.wait_for(
                    manager.ensure_scope(scope.owner_id),
                    timeout=_OWNER_SCOPE_TIMEOUT_S,
                )
            ),
            False,
        )
    except asyncio.TimeoutError:
        logger.warning(
            "per-user MCP scope for %s did not connect in %ss; continuing without",
            scope.owner_id,
            _OWNER_SCOPE_TIMEOUT_S,
        )
        return [], True
    except Exception:
        logger.warning("per-user MCP scope for %s failed", scope.owner_id, exc_info=True)
        return [], True


def _has_unavailable_servers(manager: Any, owner: str) -> bool:
    """Whether *owner* has any MCP server in a transient or unknown state."""
    try:
        status_fn = getattr(manager, "status", None)
        if not callable(status_fn):
            return False
        rows = status_fn(owner)
        if not isinstance(rows, Iterable) or isinstance(rows, (str, bytes, dict)):
            logger.warning(
                "MCP status inspection for %s returned malformed payload (%s); "
                "preserving persisted tool state",
                owner,
                type(rows).__name__,
            )
            return True
        for row in rows:
            if not isinstance(row, dict):
                logger.warning(
                    "MCP status inspection for %s yielded malformed row (%s); "
                    "preserving persisted tool state",
                    owner,
                    type(row).__name__,
                )
                return True
            status = row.get("status")
            if not isinstance(status, str):
                logger.warning(
                    "MCP status inspection for %s yielded non-string status (%s); "
                    "preserving persisted tool state",
                    owner,
                    type(status).__name__,
                )
                return True
            if status in _COMPLETE_SERVER_STATUSES:
                continue
            if status not in _UNAVAILABLE_SERVER_STATUSES:
                logger.warning(
                    "MCP status inspection for %s reported unknown status %r; "
                    "preserving persisted tool state",
                    owner,
                    status,
                )
            return True
        return False
    except Exception:
        logger.warning(
            "MCP status inspection for %s failed; preserving persisted tool state",
            owner,
            exc_info=True,
        )
        return True


def _cli_app_tools(scope: ToolScope) -> list[BaseTool]:
    """Installed CLI apps this caller may invoke, as tools.

    Synchronous and cheap on purpose — it reads two small JSON files. Unlike the
    MCP side there is nothing to connect, so there is no timeout to bound and no
    reason for this to be on the turn's critical path as an awaited task.

    An exclusive knowledge capability replaces the tool surface entirely, so it
    gets none of these (the same rule ``authorize_mcp_tools`` applies to MCP).
    """
    if scope.exclusive_capability:
        return []
    try:
        from deeptutor.multi_user.tool_access import allowed_cli_apps, exec_override
        from deeptutor.services.cli_apps.provider import authorized_apps, build_app_tools

        access = authorized_apps(
            owner_id=scope.owner_id,
            is_partner=scope.is_partner,
            granted=allowed_cli_apps(),
            exec_allowed=exec_override(),
        )
        return build_app_tools(access.apps)
    except Exception:
        logger.warning("CLI app tools unavailable this turn; continuing", exc_info=True)
        return []


def _user_grant(scope: ToolScope) -> Allowlist:
    """The caller's ``grant.mcp_tools``, or unrestricted for a partner turn.

    A partner has no account and therefore no grant; its surface is decided by
    the partner's own configured whitelist, which reaches us as
    ``scope.caller_whitelist``.
    """
    if scope.is_partner:
        return Allowlist.unrestricted()
    from deeptutor.multi_user.tool_access import allowed_mcp_tools

    return Allowlist.of(allowed_mcp_tools())


__all__ = ["ProviderToolView", "build_tool_view", "degraded_tool_view"]

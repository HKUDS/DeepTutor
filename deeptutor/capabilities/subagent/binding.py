"""Resolve which connected subagent (if any) the current turn targets.

Mirrors :mod:`deeptutor.capabilities.obsidian.binding`: the binding is derived
once per turn from the user's selected knowledge bases — the first selection
whose KB metadata is ``type == subagent`` wins, and its ``agent_kind`` plus its
target (``cwd`` for a local CLI, ``partner_id`` for a partner) become the live
connection the consult tool drives. Cached in the extension namespace so
``is_active`` / ``augment_kwargs`` / ``system_block`` share one lookup. Pure
read; access errors resolve to "no connection".
"""

from __future__ import annotations

import logging

from deeptutor.core.context import UnifiedContext
from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE

logger = logging.getLogger(__name__)

# Backends that do not execute a local CLI in a host working directory.
_NON_LOCAL_CWD_KINDS = frozenset({"partner", "partner_group", "hermes_remote"})

# Cached per extension: a {"name", "kind", "cwd", "partner_id"} dict, or ""
# once we've looked and found none. Absence of the key means "not resolved yet".
_CACHE_KEY = "_subagent_connection"
_UNSET = object()


def connection_for_turn(context: UnifiedContext) -> dict[str, str] | None:
    """Return ``{"name", "kind", "cwd", "partner_id"}`` of the selected subagent, or ``None``."""
    state = context.extension("subagent")
    cached = state.get(_CACHE_KEY, _UNSET)
    if cached is not _UNSET:
        return cached or None
    resolved = _resolve(context)
    state[_CACHE_KEY] = resolved or ""
    return resolved


def _resolve(context: UnifiedContext) -> dict[str, str] | None:
    group_id = str(context.runtime.partner_discussion_group_id or "").strip()
    if group_id:
        from deeptutor.services.partner_groups.manager import get_partner_group_manager

        group = get_partner_group_manager().get_group(group_id)
        # Keep an unavailable selection active so the consult reports the error;
        # never silently answer as though a requested discussion had happened.
        return {
            "name": group.name if group else group_id,
            "kind": "partner_group",
            "partner_id": group_id,
            "cwd": "",
        }

    partner_id = str(context.runtime.consult_partner_id or "").strip()
    if partner_id:
        from deeptutor.multi_user.partner_access import visible_partner_cards

        partner = next((p for p in visible_partner_cards() if p["partner_id"] == partner_id), None)
        return {
            "name": partner["name"] if partner else partner_id,
            "kind": "partner",
            "partner_id": partner_id,
            "cwd": "",
        }

    if not context.knowledge_bases:
        return None
    from deeptutor.multi_user.knowledge_access import resolve_kb_metadata

    for ref in context.knowledge_bases or []:
        ref = str(ref).strip()
        if not ref:
            continue
        meta = resolve_kb_metadata(ref)
        if not meta or meta.get("type") != SUBAGENT_KB_TYPE:
            continue
        kind = str(meta.get("agent_kind") or "").strip()
        if not kind or kind == "partner":
            continue
        return {
            "name": str(meta.get("name") or ref),
            "kind": kind,
            "cwd": str(meta.get("cwd") or "").strip(),
            "partner_id": str(meta.get("partner_id") or "").strip(),
        }
    return None


def subagent_refs(context: UnifiedContext) -> set[str]:
    """Return every selected KB ref that resolves to a connected subagent.

    A subagent "KB" is a delegate consulted via ``consult_subagent``, not a rag
    index — exclude these refs from the rag surface so a co-selected real KB
    stays reachable (issue #650) and the agent ref never appears as a rag choice.
    """
    from deeptutor.multi_user.knowledge_access import resolve_kb_metadata

    refs: set[str] = set()
    for ref in context.knowledge_bases or []:
        ref = str(ref).strip()
        if not ref:
            continue
        meta = resolve_kb_metadata(ref)
        if (
            meta
            and meta.get("type") == SUBAGENT_KB_TYPE
            and str(meta.get("agent_kind") or "").strip()
        ):
            refs.add(ref)
    return refs


def resolve_subagent_cwd(
    configured_cwd: str | None,
    *,
    kind: str,
    context: UnifiedContext | None = None,
) -> str:
    """Resolve the working directory for a connected subagent turn.

    Returns the connection's explicit ``cwd`` when configured. Otherwise, for
    local CLI backends, falls back to the active workspace root (or the turn
    output directory when no root is set) so relative paths like
    ``outputs/chat/...`` land where the chat looks for workspace files.
    """
    explicit = str(configured_cwd or "").strip()
    if explicit:
        return explicit
    if kind in _NON_LOCAL_CWD_KINDS or context is None:
        return ""
    workspace = getattr(getattr(context, "runtime", None), "workspace", None)
    if workspace is None:
        return ""
    candidate = str(
        getattr(workspace, "root", "") or getattr(workspace, "output_dir", "") or ""
    ).strip()
    if not candidate:
        return ""
    from deeptutor.services.subagent.process import SubagentBoundaryError, validate_subagent_cwd

    try:
        validated = validate_subagent_cwd(candidate)
    except SubagentBoundaryError:
        logger.warning(
            "Default workspace cwd %r for %s subagent is outside allowed roots; leaving cwd unset.",
            candidate,
            kind,
        )
        return ""
    return validated or ""


__all__ = ["connection_for_turn", "resolve_subagent_cwd", "subagent_refs"]

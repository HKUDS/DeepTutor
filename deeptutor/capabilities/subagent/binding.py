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

from deeptutor.core.context import UnifiedContext
from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE

# Cached per extension: a {"name", "kind", "cwd", "partner_id"} dict, or ""
# once we've looked and found none. Absence of the key means "not resolved yet".
_CACHE_KEY = "_subagent_connection"
_GEN_CACHE_KEY = "_subagent_connection_generation"
_CONN_ID_CACHE_KEY = "_subagent_connection_id"
_UNSET = object()


def connection_for_turn(context: UnifiedContext) -> dict[str, str] | None:
    """Return ``{"name", "kind", "cwd", "partner_id"}`` of the selected subagent, or ``None``."""
    state = context.extension("subagent")
    cached = state.get(_CACHE_KEY, _UNSET)
    if cached is not _UNSET:
        return cached or None
    resolved, generation, connection_id = _resolve_with_lifecycle(context)
    state[_CACHE_KEY] = resolved or ""
    if resolved and resolved.get("kind") not in {"partner_group", "partner"}:
        state[_GEN_CACHE_KEY] = generation
        state[_CONN_ID_CACHE_KEY] = connection_id
    return resolved


def _resolve(context: UnifiedContext) -> dict[str, str] | None:
    resolved, _, _ = _resolve_with_lifecycle(context)
    return resolved


def _resolve_with_lifecycle(
    context: UnifiedContext,
) -> tuple[dict[str, str] | None, int | None, str]:
    group_id = str(context.runtime.partner_discussion_group_id or "").strip()
    if group_id:
        from deeptutor.services.partner_groups.manager import get_partner_group_manager

        group = get_partner_group_manager().get_group(group_id)
        # Keep an unavailable selection active so the consult reports the error;
        # never silently answer as though a requested discussion had happened.
        return (
            {
                "name": group.name if group else group_id,
                "kind": "partner_group",
                "partner_id": group_id,
                "cwd": "",
            },
            None,
            "",
        )

    partner_id = str(context.runtime.consult_partner_id or "").strip()
    if partner_id:
        from deeptutor.multi_user.partner_access import visible_partner_cards

        partner = next((p for p in visible_partner_cards() if p["partner_id"] == partner_id), None)
        return (
            {
                "name": partner["name"] if partner else partner_id,
                "kind": "partner",
                "partner_id": partner_id,
                "cwd": "",
            },
            None,
            "",
        )

    if not context.knowledge_bases:
        return None, None, ""
    from deeptutor.multi_user.knowledge_access import resolve_kb_metadata
    from deeptutor.services.subagent.sessions import connection_generation, lifecycle_epoch

    for ref in context.knowledge_bases or []:
        ref = str(ref).strip()
        if not ref:
            continue
        epoch_before = lifecycle_epoch()
        meta = resolve_kb_metadata(ref)
        if not meta or meta.get("type") != SUBAGENT_KB_TYPE:
            continue
        kind = str(meta.get("agent_kind") or "").strip()
        if not kind or kind == "partner":
            continue
        canonical_name = str(meta.get("name") or ref)
        cwd = str(meta.get("cwd") or "").strip()
        conn_id = str(meta.get("connection_id") or "")
        generation = connection_generation(canonical_name)
        # Fast path: if no connection lifecycle change occurred during metadata
        # resolution, ``meta`` and ``generation`` are already consistent with a
        # single ``resolve_kb_metadata`` call. Otherwise re-read to confirm.
        if lifecycle_epoch() != epoch_before:
            meta2 = resolve_kb_metadata(ref)
            if (
                not meta2
                or meta2.get("type") != SUBAGENT_KB_TYPE
                or str(meta2.get("name") or ref) != canonical_name
                or str(meta2.get("connection_id") or "") != conn_id
                or str(meta2.get("agent_kind") or "").strip() != kind
                or str(meta2.get("cwd") or "").strip() != cwd
            ):
                continue
        return (
            {
                "name": canonical_name,
                "kind": kind,
                "cwd": cwd,
                "partner_id": str(meta.get("partner_id") or "").strip(),
            },
            generation,
            conn_id,
        )
    return None, None, ""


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


__all__ = ["connection_for_turn", "subagent_refs"]

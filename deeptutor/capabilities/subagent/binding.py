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

from pathlib import Path, PurePosixPath

from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
from deeptutor.knowledge.kb_types import SUBAGENT_KB_TYPE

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


def is_local_cli_backend(kind: str) -> bool:
    """Return whether *kind* executes a local CLI in a host working directory."""
    normalized = str(kind or "").strip()
    if not normalized or normalized in _NON_LOCAL_CWD_KINDS:
        return False
    from deeptutor.services.subagent import get_backend

    backend = get_backend(normalized)
    if backend is not None and not getattr(backend, "local_cli", True):
        return False
    return True


def _turn_output_subdir(
    session_dir: str,
    workspace: WorkspaceRuntimeContext | None,
    *,
    ensure_dirs: bool,
) -> str:
    """Return the turn output folder name when it is a direct child of *session_dir*."""
    output_dir = str(getattr(workspace, "output_dir", "") or "").strip()
    if not output_dir:
        return ""
    logical = str(getattr(workspace, "logical_output_dir", "") or "")
    if len(PurePosixPath(logical).parts) < 4:
        return ""
    turn_dir = Path(output_dir)
    try:
        if turn_dir.parent.resolve() != Path(session_dir).resolve():
            return ""
    except OSError:
        return ""
    from deeptutor.services.subagent.process import validate_subagent_cwd

    validated_turn = validate_subagent_cwd(str(turn_dir)) or str(turn_dir)
    if ensure_dirs:
        try:
            Path(validated_turn).mkdir(parents=True, exist_ok=True)
        except OSError:
            return ""
    return turn_dir.name


def resolve_subagent_cwd(
    configured_cwd: str | None,
    *,
    kind: str,
    context: UnifiedContext | None = None,
    workspace: WorkspaceRuntimeContext | None = None,
    remembered_cwd: str | None = None,
    ensure_dirs: bool = True,
) -> tuple[str, str]:
    """Resolve ``(cwd, output_subdir)`` uniformly for consult, handoff, and sidebar.

    Policy:
    1. Non-local backends (partners, partner groups, remote APIs) never receive
       a local working directory or ``output_subdir``.
    2. An explicitly configured connection ``cwd`` always wins unchanged
       (``output_subdir`` empty).
    3. When unset on a local CLI backend, reuse the session's remembered
       ``cwd`` so consult, handoff, and sidebar share one stable working
       directory for the resumed backend session (e.g. OpenCode servers keyed
       by ``(cli_command, cwd)``).
    4. Otherwise default to the chat session's stable output directory — the
       parent of ``outputs/<capability>/<session>/<turn>`` (or ``output_dir``
       when the logical path is shorter) — and return the turn directory's
       name as ``output_subdir``.

    Allowed-root violations fail closed by propagating
    :class:`~deeptutor.services.subagent.process.SubagentBoundaryError` before
    creating directories or spawning any backend process, rather than falling
    back to ``""`` (which would let the child inherit the server process cwd).
    """
    if not is_local_cli_backend(kind):
        return "", ""

    from deeptutor.services.subagent.process import validate_subagent_cwd

    explicit = str(configured_cwd or "").strip()
    if explicit:
        validated = validate_subagent_cwd(explicit)
        return validated or explicit, ""

    active_workspace = (
        workspace
        if workspace is not None
        else getattr(getattr(context, "runtime", None), "workspace", None)
    )

    remembered = str(remembered_cwd or "").strip()
    if remembered:
        validated = validate_subagent_cwd(remembered) or remembered
        output_subdir = _turn_output_subdir(
            validated,
            active_workspace,
            ensure_dirs=ensure_dirs,
        )
        return validated, output_subdir

    output_dir = str(getattr(active_workspace, "output_dir", "") or "").strip()
    if not output_dir:
        return "", ""

    turn_dir = Path(output_dir)
    logical = str(getattr(active_workspace, "logical_output_dir", "") or "")
    # Only step up to the session directory when the logical path has the
    # outputs/<capability>/<session>/<turn> shape; otherwise the turn
    # directory itself is the safest stable-enough default.
    session_dir = turn_dir.parent if len(PurePosixPath(logical).parts) >= 4 else turn_dir
    validated_session = validate_subagent_cwd(str(session_dir)) or str(session_dir)
    validated_turn = (
        validate_subagent_cwd(str(turn_dir)) or str(turn_dir)
        if session_dir != turn_dir
        else validated_session
    )
    if ensure_dirs:
        try:
            Path(validated_session).mkdir(parents=True, exist_ok=True)
            Path(validated_turn).mkdir(parents=True, exist_ok=True)
        except OSError:
            return "", ""
    output_subdir = turn_dir.name if session_dir != turn_dir else ""
    return validated_session, output_subdir


def append_output_subdir_note(question: str, output_subdir: str) -> str:
    """Annotate *question* with this turn's deliverable folder when defaulted."""
    cleaned_question = question.strip()
    cleaned_subdir = str(output_subdir or "").strip()
    if not cleaned_question or not cleaned_subdir:
        return question
    return (
        f"{question}\n\n"
        f"[Working directory note: files you create with relative "
        f"paths persist here across turns. Put files meant as this "
        f"turn's deliverables in ./{cleaned_subdir}/ (already created) "
        f"so they surface in the chat.]"
    )


__all__ = [
    "append_output_subdir_note",
    "connection_for_turn",
    "is_local_cli_backend",
    "resolve_subagent_cwd",
    "subagent_refs",
]

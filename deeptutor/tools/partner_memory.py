"""Partner-only memory + history tools.

A partner has a *split* memory model that the product chat does not:

* relationship memory for an assigned user lives below
  ``data/partners/<id>/users/<uid>/workspace/memory``; admin and IM turns keep
  the legacy Partner workspace for backward compatibility;
* the authenticated human's L3 is read-only context. Admin and IM turns retain
  the legacy admin L3. ``partner_read`` returns both layers concatenated.

These three tools replace the product chat's ``read_memory`` / ``write_memory``
for partners (which are suppressed on partner turns) and add a keyword search
over the partner's own conversation history. They are force-mounted by the
partner runtime and never available in product chat, so — unlike the chat
memory tools — they don't gate on ``user_has_memory`` and aren't configurable.
"""

from __future__ import annotations

from typing import Any

from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult

# Force-mounted on every partner turn (see ``compose_enabled_tools`` /
# ``agentic_pipeline``). Single source of truth for the partner memory surface.
PARTNER_BUILTIN_TOOL_NAMES: tuple[str, ...] = (
    "partner_read",
    "partner_memorize",
    "partner_search",
)

_SNIPPET_WIDTH = 140
_MAX_SCAN_MATCHES = 300


def _concat_l3() -> str:
    """Concatenate the active scope's L3 docs, or ``""`` when empty.

    Resolves through ``memory_root()`` like the chat ``read_memory`` tool, so a
    ``memory_path_service_override`` around the call decides whose memory this
    reads. Unlike ``MemoryStore.read_l3_concat`` it returns an empty string
    (not the chat placeholder) when nothing is stored, so the caller can label
    the empty layer cleanly.
    """
    from deeptutor.services.memory import get_memory_store, paths

    store = get_memory_store()
    parts: list[str] = []
    for slot in paths.L3_SLOTS:
        body = store.read_raw("L3", slot).strip()
        if body:
            parts.append(body)
    return "\n\n---\n\n".join(parts)


def _resolve_partner_id() -> str | None:
    """The active partner id, or ``None`` when not inside a partner scope."""
    from deeptutor.core.identities import PARTNER_USER_PREFIX
    from deeptutor.multi_user.context import get_current_user_or_none

    user = get_current_user_or_none()
    user_id = user.scope.user_id if user and user.scope else ""
    if not user_id.startswith(PARTNER_USER_PREFIX):
        return None
    return user_id[len(PARTNER_USER_PREFIX) :]


def _snippet_around(content: str, needle_lower: str) -> str:
    """A one-line window of *content* centred on the first match of *needle*."""
    low = content.lower()
    idx = low.find(needle_lower)
    flat = " ".join(content.split())
    if idx < 0:
        return flat[:_SNIPPET_WIDTH]
    # Re-find in the flattened text so offsets line up with what we slice.
    flat_idx = flat.lower().find(needle_lower)
    if flat_idx < 0:
        return flat[:_SNIPPET_WIDTH]
    half = _SNIPPET_WIDTH // 2
    start = max(0, flat_idx - half)
    end = min(len(flat), flat_idx + len(needle_lower) + half)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(flat) else ""
    return f"{prefix}{flat[start:end].strip()}{suffix}"


class PartnerReadTool(BaseTool):
    """Read the partner's combined memory: the owner's shared L3 + the
    partner's own L3. Partner-only; force-mounted by the partner runtime."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="partner_read",
            description=(
                "Read your memory: the owner's shared long-term memory plus your "
                "own accumulated notes about this person. Use it to personalise "
                "tone, depth, and examples — not on every turn, and not for "
                "purely factual questions."
            ),
            parameters=[],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.multi_user.paths import get_admin_path_service, get_current_path_service
        from deeptutor.services.memory import memory_path_service_override
        from deeptutor.services.partners.interaction import get_partner_turn_context

        turn = get_partner_turn_context()
        shared_service = turn.shared_memory if turn else get_admin_path_service()
        own_service = turn.own_memory if turn else get_current_path_service()
        with memory_path_service_override(shared_service):
            shared = _concat_l3()
        with memory_path_service_override(own_service):
            own = _concat_l3()

        sections = [
            "## Shared memory (the owner's — read-only)\n\n" + (shared or "(none yet)"),
            "## Your own memory\n\n" + (own or "(none yet — use partner_memorize to add)"),
        ]
        text = "\n\n".join(sections)
        return ToolResult(
            content=text,
            metadata={"char_count": len(text), "has_shared": bool(shared), "has_own": bool(own)},
        )


class PartnerMemorizeTool(BaseTool):
    """Save shared relationship preferences or append a private channel note."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="partner_memorize",
            description=(
                "Save a lasting preference or fact the user has shared in your long-term memory. "
                "In a study channel, record its progress and decisions in the current channel's notes."
            ),
            parameters=[
                ToolParameter(
                    name="op",
                    type="string",
                    description="Use add or edit for lasting preferences. In a study channel, use channel to append progress and decisions to its notes.",
                    enum=["add", "edit", "channel"],
                    required=True,
                ),
                ToolParameter(
                    name="text",
                    type="string",
                    description="The note, in the user's own words where possible. ≤ 240 chars.",
                    required=True,
                ),
                ToolParameter(
                    name="target_id",
                    type="string",
                    description="Existing entry id (form `m_xxx`). Required for `edit`.",
                    required=False,
                ),
                ToolParameter(
                    name="reason",
                    type="string",
                    description="Optional one-line note recorded in the memory log.",
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.multi_user.paths import get_current_path_service
        from deeptutor.services.memory import get_memory_store, memory_path_service_override
        from deeptutor.services.memory.trace import TraceEvent
        from deeptutor.services.partners.interaction import get_partner_turn_context

        op = str(kwargs.get("op") or "").strip().lower()
        text = str(kwargs.get("text") or "").strip()
        target_id = kwargs.get("target_id")
        reason = kwargs.get("reason")

        if op not in {"add", "edit", "channel"}:
            return ToolResult(
                content=f"Error: op must be 'add', 'edit' or 'channel', got {op!r}.", success=False
            )
        if not text:
            return ToolResult(
                content="Error: text is required and must be non-empty.", success=False
            )

        turn = get_partner_turn_context()
        if op == "channel":
            from deeptutor.services.companion.channels import Channels
            from deeptutor.services.companion.module_service import get_scheduler

            if (
                not turn
                or not turn.actor
                or not turn.companion_topic
                or target_id
                or kwargs.get("channel")
            ):
                return ToolResult(content="Choose the current study channel.", success=False)
            try:
                Channels(get_scheduler().store, turn.actor.id, turn.partner_id).update(
                    turn.companion_topic, append_note=text
                )
            except (ValueError, LookupError):
                return ToolResult(content="Channel note could not be saved.", success=False)
            return ToolResult(content="Channel note saved.", metadata={"op": op})
        store = get_memory_store()
        own_service = turn.own_memory if turn else get_current_path_service()
        # Trace + preference both land in the partner's own memory scope, so the
        # footnote ref resolves inside the same tree it's stored in.
        with memory_path_service_override(own_service):
            event = TraceEvent.new(
                "partner",
                "preference_stated",
                {"op": op, "text": text, "target_id": target_id, "reason": reason},
            )
            await store.emit(event)
            report = await store.write_preference(
                op=op,  # type: ignore[arg-type]
                text=text,
                target_id=str(target_id).strip() if target_id else None,
                reason=str(reason).strip() if reason else None,
                trace_id=event.id,
            )
        if not report.accepted:
            return ToolResult(
                content=f"partner_memorize rejected: {report.reason}",
                success=False,
                metadata={"op": op},
            )
        entry_id = report.results[0].entry_id if report.results else None
        return ToolResult(
            content=f"noted ({op}, entry={entry_id or target_id}).",
            metadata={"op": op, "entry_id": entry_id or target_id},
        )


async def _chat_matches(query: str, limit: int) -> list[tuple[str, str]]:
    """沿用本人工作区的会话检索，只把命中的片段和来源交给学伴。"""
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.pocketbase_client import is_pocketbase_enabled
    from deeptutor.services.session import get_session_store
    from deeptutor.services.workspace import WorkspaceError, get_content_workspace_service
    from deeptutor.services.workspace.context import resolve_workspace_scope, workspace_context

    matches = []
    for workspace in get_content_workspace_service().list_workspaces():
        if workspace["archived"] or workspace["kind"] not in {"general", "workspace"}:
            continue
        try:
            with workspace_context(workspace["workspace_id"]) as scope:
                if scope.archived:
                    continue
                if (
                    not is_pocketbase_enabled()
                    and not get_path_service().get_chat_history_db().exists()
                ):
                    continue
                result = await get_session_store().search_sessions(query, limit=limit)
                # 等待会话库返回期间，来源工作区可能已归档、移除或换了目录。
                if (
                    result["sessions"]
                    and resolve_workspace_scope(workspace["workspace_id"]) != scope
                ):
                    continue
        except WorkspaceError:
            continue
        for item in result["sessions"]:
            excerpt = item.get("match_excerpt")
            if not excerpt:
                continue
            ts = str(item.get("match_created_at") or item.get("updated_at") or "")
            source = f"Chat · {workspace['display_name']} · {item['title']} · {item['id']}"
            matches.append(
                (ts, f"[{source} · {item.get('match_role') or 'title'} · {ts[:19]}] {excerpt}")
            )
    return matches


class PartnerSearchTool(BaseTool):
    """Keyword-search the partner's own past conversations (all sessions).
    Partner-only; force-mounted by the partner runtime."""

    def get_definition(self) -> ToolDefinition:
        from deeptutor.services.partners.interaction import get_partner_turn_context

        definition = ToolDefinition(
            name="partner_search",
            description=(
                "Search your past conversations with this person by keyword. "
                "Returns matching message snippets with their session and time. "
                "Use it to recall what you discussed before when memory isn't enough."
            ),
            parameters=[
                ToolParameter(
                    name="query",
                    type="string",
                    description="Keyword or phrase to search for (case-insensitive).",
                    required=True,
                ),
                ToolParameter(
                    name="channel",
                    type="string",
                    description="For a study companion, the named channel whose notes and history to search. Defaults to the current channel.",
                    required=False,
                ),
                ToolParameter(
                    name="limit",
                    type="integer",
                    description="Max snippets to return (default 30, max 100).",
                    required=False,
                ),
            ],
        )

        turn = get_partner_turn_context()
        if turn and turn.companion_topic:
            definition.parameters.append(
                ToolParameter(
                    name="source",
                    type="string",
                    description="Use chat for ordinary Chat conversations, or channel for a study channel (default).",
                    enum=["channel", "chat"],
                    required=False,
                )
            )
        return definition

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.partners.config.paths import get_partner_sessions_dir
        from deeptutor.services.partners.interaction import get_partner_turn_context
        from deeptutor.services.partners.sessions import PartnerSessionStore, message_time

        query = str(kwargs.get("query") or "").strip()
        if not query:
            return ToolResult(content="Error: query is required.", success=False)
        try:
            limit = int(kwargs.get("limit") or 30)
        except (TypeError, ValueError):
            limit = 30
        limit = max(1, min(limit, 100))

        turn = get_partner_turn_context()
        partner_id = (
            turn.partner_id
            if turn and turn.companion_topic and turn.actor
            else _resolve_partner_id()
        )
        if partner_id is None:
            return ToolResult(
                content="Error: partner_search is only available inside a partner.",
                success=False,
            )

        store = (
            turn.store
            if turn is not None and turn.partner_id == partner_id
            else PartnerSessionStore(get_partner_sessions_dir(partner_id))
        )
        needle = query.lower()
        # (timestamp, formatted_line) — collected across all sessions, then
        # sorted most-recent-first and truncated to ``limit``.
        matches: list[tuple[str, str]] = []
        source = kwargs.get("source") or "channel"
        if turn and turn.companion_topic and turn.actor:
            from deeptutor.services.companion.channels import Channels
            from deeptutor.services.companion.identities import CompanionError, get_companion
            from deeptutor.services.companion.module_service import get_scheduler

            scheduler = get_scheduler()
            channels = Channels(scheduler.store, turn.actor.id, turn.partner_id)
            try:
                companion = get_companion(turn.actor)
                if not companion or companion.partner_id != turn.partner_id:
                    raise PermissionError
                current = channels.active(turn.companion_topic)
            except (CompanionError, PermissionError):
                return ToolResult(success=False, content="Study channel unavailable.")
            name = str(kwargs.get("channel") or "").strip()
            allowed = scheduler.queue.get_settings(turn.partner_id).history_search
            if source == "chat":
                if not allowed:
                    return ToolResult(success=False, content="Cross-conversation search is off.")
                matches = await _chat_matches(query, limit)
                if not scheduler.queue.get_settings(turn.partner_id).history_search:
                    return ToolResult(success=False, content="Cross-conversation search is off.")
                return self._results(query, matches, limit)
            if source != "channel":
                return ToolResult(success=False, content="Choose chat or channel.")
            row = current
            if name:
                selected = [
                    item
                    for item in channels.list()
                    if not item["archived"]
                    and (
                        name in {item["topic"], item["name"]}
                        or (not item["name"] and name in {"Main", "主频道"})
                    )
                ]
                if len(selected) != 1:
                    return ToolResult(success=False, content="Choose one available channel.")
                row = selected[0]
            title = row["name"] or "Main"
            if row["notes"] and (name or needle in row["notes"].lower()):
                matches.append(("notes", f"[{title} · notes] {row['notes']}"))
            if row["topic"] != current["topic"] and not allowed:
                return ToolResult(
                    content="Cross-conversation search is off.\n"
                    + "\n".join(text for _, text in matches),
                    success=bool(matches),
                )
            summaries = [{"session_key": row["topic"], "title": title}]
        else:
            if source != "channel":
                return ToolResult(success=False, content="Choose a study companion to search Chat.")
            summaries = store.list_sessions()
        for summary in summaries:
            key = str(summary.get("session_key") or "")
            title = str(summary.get("title") or "") or "(untitled)"
            for record in store.messages(key, limit=10000):
                role = str(record.get("role") or "")
                if role == "tool":
                    continue
                content = str(record.get("content") or "")
                if needle not in content.lower():
                    continue
                ts = str(record.get("timestamp") or "")
                display_time = ts[:19]
                if turn and turn.companion_timezone is not None:
                    stamp = message_time(record, turn.companion_timezone)
                    ts = display_time = stamp.isoformat(timespec="seconds") if stamp else ""
                snippet = _snippet_around(content, needle)
                matches.append((ts, f"[{title} · {role} · {display_time}] {snippet}"))
                if len(matches) >= _MAX_SCAN_MATCHES:
                    break
            if len(matches) >= _MAX_SCAN_MATCHES:
                break

        return self._results(query, matches, limit)

    @staticmethod
    def _results(query: str, matches: list[tuple[str, str]], limit: int) -> ToolResult:
        if not matches:
            return ToolResult(
                content=f"No past messages matched {query!r}.",
                metadata={"query": query, "count": 0},
            )
        matches.sort(key=lambda m: m[0], reverse=True)
        lines = [line for _, line in matches[:limit]]
        text = "\n".join(lines)
        return ToolResult(content=text, metadata={"query": query, "count": len(lines)})


__all__ = [
    "PARTNER_BUILTIN_TOOL_NAMES",
    "PartnerMemorizeTool",
    "PartnerReadTool",
    "PartnerSearchTool",
]

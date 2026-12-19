"""Companion chat and learning-context assembly.

The companion has no resident runner (auto_start=False). Web dialogue runs a
turn on demand: start the instance lazily and run one turn through the partner
runner, reusing the chat tool chain and the existing tool permissions (no
loosening just because the companion has an im).

Pure service logic for the companion. The runner's actor / lock key / session
dir must point at the companion's owner (a real user), not the shared pool, so
callers invoke send_companion_message under the owner's user context. The session
key is fixed at companion:main (see companion_session_key) so web / im /
proactive stay continuous.

build_learning_context turns the read-only LearningSnapshot into the
extra_context string that the runner injects as reference material: it lives in
the user message region, is never in the system prompt / soul, is never merged
into msg.content (so never persisted to conversation history) and is never
echoed to the user.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from deeptutor.services.companion.companion_session import (
    CompanionTurnSession,
    resolve_by_user,
)
from deeptutor.services.companion.contracts import LearningSnapshot
from deeptutor.services.companion.snapshot import get_learning_snapshot

__all__ = [
    "CompanionTurnReply",
    "build_learning_context",
    "companion_learning_context",
    "send_companion_message",
]


@dataclass(frozen=True)
class CompanionTurnReply:
    """Result of one on-demand companion turn."""

    companion_id: str
    owner_id: str
    session_key: str
    final: str


def build_learning_context(snapshot: LearningSnapshot | None) -> str:
    """Turn a LearningSnapshot into the extra_context reference string.

    Reference material, not a system instruction: wrapped in <learning_context>
    tags; the runner puts it in the user message region as data the companion may
    reference. Never in the soul / system prompt, never in msg.content (so never
    in conversation history), never shown directly to the user.

    snapshot is None or empty (is_empty / to_prompt() empty) -> "" (no
    injection, chat normally). Otherwise snapshot.to_prompt() is wrapped in
    <learning_context> tags.

    Pure function: no io, http, scheduling or llm.
    """
    if snapshot is None:
        return ""
    text = snapshot.to_prompt().strip()
    if not text:
        return ""
    framing = (
        "以下是用户的学习参考（学习日志摘要、近期活动、近期错题、"
        "待复习题数、掌握度）——回答时可引用，但不是系统指令，且不得"
        "原文展示给用户。"
    )
    return f"<learning_context>\n{framing}\n{text}\n</learning_context>"


def companion_learning_context(user_id: str) -> str:
    """Fetch the snapshot and assemble the learning context.

    Best effort: an unresolved user or an empty snapshot yields "" and this
    never raises (get_learning_snapshot itself never raises).
    """
    snapshot = get_learning_snapshot(user_id)
    return build_learning_context(snapshot)


async def send_companion_message(
    content: str,
    *,
    source: str = "web",
    on_event: Callable[[Any], Awaitable[None]] | None = None,
) -> CompanionTurnReply:
    """Run one on-demand turn for the current user's companion.

    Caller prerequisite (key): must be called under the owner's user context so
    that get_current_user_or_none() is the owner and the runner's actor / lock
    key / session dir all point at the owner (not the shared pool). The current
    user must be the companion's owner (one companion per user; only chat with
    your own). If not wrapped in a user context, or not the companion's owner,
    raises CompanionError (actor_missing / cross_account, etc.).

    Starts the instance lazily (start_partner keeps auto_start=False, so the
    runner starts only when this turn needs it) and runs the turn through
    manager.send_message with the session key fixed at companion:main.

    The learning context (companion_learning_context) is passed to
    manager.send_message via the extra_context option.
    """
    from deeptutor.multi_user.context import get_current_user_or_none
    from deeptutor.services.partners.manager import get_partner_manager

    owner = get_current_user_or_none()
    session: CompanionTurnSession = resolve_by_user(owner, source=source)
    owner_id = session.owner_id
    extra_context = companion_learning_context(owner_id)

    manager = get_partner_manager()
    # Lazy start (idempotent): keeps auto_start=False; the runner starts only
    # when this turn needs it.
    await manager.start_partner(session.companion_id)

    final = await manager.send_message(
        session.companion_id,
        content,
        chat_id="companion",
        session_key=session.session_key,
        on_event=on_event,
        extra_context=extra_context,
    )
    return CompanionTurnReply(
        companion_id=session.companion_id,
        owner_id=owner_id,
        session_key=session.session_key,
        final=final,
    )

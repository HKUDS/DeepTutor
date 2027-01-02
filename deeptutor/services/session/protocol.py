"""
Structural protocol for session stores.

Both SQLiteSessionStore and PocketBaseSessionStore satisfy this protocol,
allowing the rest of the codebase to be store-agnostic.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence, runtime_checkable

# Internal admission fields shared by the store and turn runtime. The runtime
# consumes them before returning a public turn receipt (#1793).
SUBMISSION_REPLAY_FIELD = "_submission_replay"
SUBMISSION_USER_FIELD = "_submission_user_message_id"
SUBMISSION_ASSISTANT_FIELD = "_submission_assistant_message_id"
SUBMISSION_PREVIOUS_TURN_FIELD = "_submission_previous_turn_id"

# A request that writes no user row (a confirmed research outline) leaves
# nothing in the transcript to resend from. Its ID therefore admits at most one
# turn, whatever became of that turn. The stored digest carries the kind, so the
# store can apply the rule inside its own transaction.
HIDDEN_SUBMISSION_PREFIX = "hidden:"


class SubmissionNotFound(LookupError):
    """The conversation or submission is not visible in this scope.

    It says nothing about whether the request ran.
    """


class NoLlmAccess(RuntimeError):
    """The current user has no usable LLM assigned."""

    def __init__(self) -> None:
        super().__init__(
            "No LLM model is assigned to your account. Please contact an administrator."
        )


class ActiveTurnConflict(RuntimeError):
    """A session already owns a turn that has not reached a terminal state.

    Named rather than a bare ``RuntimeError`` so a caller can tell "this
    session is busy" from any other runtime failure without matching on the
    message. Subclasses ``RuntimeError`` because every existing handler
    catches that, and the message is unchanged for the same reason.

    ``turn_id`` is the row that blocks the session, when the store knows it;
    the unique-index race reports the session instead, having lost the race
    to read it.
    """

    rejection_reason = "active_turn_conflict"
    blocking_submission_id = ""

    def __init__(self, message: str, *, turn_id: str = "") -> None:
        super().__init__(message)
        self.turn_id = turn_id


@dataclass(frozen=True, slots=True)
class ResearchAttempt:
    """The outline a hidden research request executes, and what it replaces."""

    outline_message_id: int
    restart_of: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ResearchAttempt | None:
        outline = payload.get("research_outline_message_id")
        if outline is None:
            return None
        return cls(
            outline_message_id=int(outline),
            restart_of=str(payload.get("research_restart_of") or ""),
        )


class ResearchOutlineActive(ActiveTurnConflict):
    """This outline's own latest attempt still holds the conversation."""

    rejection_reason = "research_outline_active"

    def __init__(self, *, submission_id: str, turn_id: str) -> None:
        super().__init__("This outline is already being researched.", turn_id=turn_id)
        self.blocking_submission_id = submission_id


class ResearchOutlineRejected(RuntimeError):
    """The outline's recorded history does not allow this attempt.

    Not an ``ActiveTurnConflict``: nothing is running, so neither waiting nor
    reclaiming a lost worker's row could change the answer.
    """

    def __init__(
        self, message: str, *, reason: str, submission_id: str = "", turn_id: str = ""
    ) -> None:
        super().__init__(message)
        self.rejection_reason = reason
        self.blocking_submission_id = submission_id
        self.turn_id = turn_id


@runtime_checkable
class SessionRepository(Protocol):
    async def migrate_workspace_preferences(self) -> int: ...

    async def create_session(
        self,
        title: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def get_session(self, session_id: str) -> dict[str, Any] | None: ...

    async def ensure_session(self, session_id: str | None = None) -> dict[str, Any]: ...

    async def import_legacy_session(
        self,
        session_id: str,
        title: str,
        created_at: float,
        updated_at: float,
        preferences: dict[str, Any],
        messages: list[dict[str, Any]],
    ) -> dict[str, Any]: ...

    async def list_sessions(
        self, limit: int = 50, offset: int = 0, *, workspace_id: str | None = None
    ) -> list[dict[str, Any]]: ...

    async def search_sessions(
        self, query: str, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]: ...

    async def update_session_title(self, session_id: str, title: str) -> bool: ...

    async def soft_delete_session(self, session_id: str) -> bool: ...

    async def restore_session(self, session_id: str) -> bool: ...

    async def hard_delete_session(self, session_id: str) -> bool: ...

    async def list_deleted_sessions(
        self, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]: ...

    async def delete_session(self, session_id: str, *, raise_on_error: bool = False) -> bool: ...


@runtime_checkable
class TurnRepository(Protocol):
    async def begin_turn(
        self,
        session_id: str,
        capability: str = "",
        *,
        turn_id: str | None = None,
        owner_id: str = "",
        fencing_token: int = 0,
    ) -> dict[str, Any]: ...

    async def get_turn(self, turn_id: str) -> dict[str, Any] | None: ...

    async def get_active_turn(self, session_id: str) -> dict[str, Any] | None: ...

    async def list_active_turns(self, session_id: str) -> list[dict[str, Any]]: ...

    async def list_orphaned_failed_turns(self, session_id: str) -> list[dict[str, Any]]: ...

    async def list_nonterminal_turns(self) -> list[dict[str, Any]]: ...

    async def transition_turn(
        self,
        turn_id: str,
        status: str,
        *,
        expected_status: str | None = None,
        fencing_token: int | None = None,
        error: str = "",
        failure_code: str = "",
        retryable: bool = False,
        branch_choices: dict[str, int | str] | None = None,
    ) -> bool: ...

    async def append_events(
        self,
        turn_id: str,
        events: list[dict[str, Any]],
        *,
        fencing_token: int | None = None,
    ) -> list[dict[str, Any]]: ...

    async def get_events(self, turn_id: str, after_seq: int = 0) -> list[dict[str, Any]]: ...


@runtime_checkable
class MessageRepository(Protocol):
    async def usage_records(self, start_at: float, end_at: float) -> list[dict[str, Any]]: ...

    async def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        capability: str = "",
        events: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
        parent_message_id: int | str | None = None,
        replace_assistant_message_id: int | str | None = None,
    ) -> int | str: ...

    async def get_messages(self, session_id: str) -> list[dict[str, Any]]: ...


@runtime_checkable
class SessionStoreProtocol(SessionRepository, TurnRepository, MessageRepository, Protocol):
    async def migrate_workspace_preferences(self) -> int: ...

    async def create_session(
        self,
        title: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def get_session(self, session_id: str) -> dict[str, Any] | None: ...

    async def ensure_session(
        self,
        session_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def create_turn(self, session_id: str, capability: str = "") -> dict[str, Any]: ...

    async def get_turn(self, turn_id: str) -> dict[str, Any] | None: ...

    async def get_active_turn(self, session_id: str) -> dict[str, Any] | None: ...

    async def list_active_turns(self, session_id: str) -> list[dict[str, Any]]: ...

    async def list_orphaned_failed_turns(self, session_id: str) -> list[dict[str, Any]]: ...

    async def update_turn_status(self, turn_id: str, status: str, error: str = "") -> bool: ...

    async def append_turn_event(self, turn_id: str, event: dict[str, Any]) -> dict[str, Any]: ...

    async def get_turn_events(self, turn_id: str, after_seq: int = 0) -> list[dict[str, Any]]: ...

    async def link_turn_message(self, turn_id: str, assistant_message_id: int | str) -> bool: ...

    async def get_message_trace(
        self,
        session_id: str,
        message_id: int | str,
        after_seq: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any] | None: ...

    async def update_session_title(self, session_id: str, title: str) -> bool: ...

    async def soft_delete_session(self, session_id: str) -> bool: ...

    async def restore_session(self, session_id: str) -> bool: ...

    async def hard_delete_session(self, session_id: str) -> bool: ...

    async def list_deleted_sessions(
        self, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]: ...

    async def delete_session(self, session_id: str, *, raise_on_error: bool = False) -> bool: ...

    async def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        capability: str = "",
        events: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
        parent_message_id: int | str | None = None,
        replace_assistant_message_id: int | str | None = None,
    ) -> int | str: ...

    async def delete_message(self, message_id: int | str) -> bool: ...

    async def delete_turn_by_message(
        self, session_id: str, message_id: int | str
    ) -> dict[str, Any]: ...

    async def get_message_role(self, session_id: str, message_id: int | str) -> str | None: ...

    async def get_last_message(
        self, session_id: str, role: str | None = None
    ) -> dict[str, Any] | None: ...

    async def get_messages(self, session_id: str) -> list[dict[str, Any]]: ...

    async def get_messages_for_context(
        self, session_id: str, leaf_message_id: int | str | None = None
    ) -> list[dict[str, Any]]: ...

    async def list_sessions(
        self,
        limit: int = 50,
        offset: int = 0,
        *,
        workspace_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    async def search_sessions(
        self,
        query: str,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]: ...

    async def get_session_summaries(
        self,
        session_ids: list[str],
    ) -> list[dict[str, Any]]: ...

    async def update_summary(
        self,
        session_id: str,
        summary: str,
        up_to_msg_id: int | str,
        *,
        expected: dict[str, Any] | None = None,
    ) -> bool: ...

    async def update_session_preferences(
        self,
        session_id: str,
        preferences: dict[str, Any],
        *,
        touch: bool = True,
        merge_selected_branches: bool = False,
    ) -> bool: ...

    async def update_session_preferences_if_unset(
        self,
        session_id: str,
        preferences: dict[str, Any],
        *,
        unset: Sequence[str],
        touch: bool = True,
    ) -> bool:
        """Merge only while every key in ``unset`` is still empty.

        A conditional write for derived metadata (the legacy tutor-thread
        backfill): it must never overwrite an anchor a live turn moved, or
        resurrect one the learner detached after the caller's snapshot.
        """
        ...

    async def get_session_with_messages(self, session_id: str) -> dict[str, Any] | None: ...


__all__ = [
    "MessageRepository",
    "SessionRepository",
    "SessionStoreProtocol",
    "TurnRepository",
]

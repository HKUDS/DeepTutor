"""Branch-scoped inspection and explicit compression of ordinary chat history."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from typing import Any, Protocol
import uuid

from deeptutor.services.model_selection.runtime import activate_llm_selection, reset_llm_selection
from deeptutor.services.workspace.activity import workspace_writer
from deeptutor.services.workspace.context import get_workspace_scope

from .context_builder import (
    ContextBuilder,
    branch_summary,
    format_messages_as_transcript,
)
from .model_history import model_route, with_current_summary_only
from .protocol import SessionStoreProtocol
from .scope import coordination_scope
from .turns.request_preparer import resolve_turn_model_selection
from .workspace_preferences import WORKSPACE_MODE_MASTERY, upgrade_workspace_preferences


class HistoryChanged(RuntimeError):
    """The selected branch is busy or no longer matches the inspected history."""


class SummaryUnavailable(RuntimeError):
    """The model did not produce a usable summary."""


class _TurnCoordinator(Protocol):
    """The session lease port supplied by the turn application service."""

    async def acquire_turn(self, turn_id: str, session_id: str, owner_id: str) -> Any: ...
    async def renew_turn(self, lease: Any) -> Any: ...
    async def release_turn(self, lease: Any) -> bool: ...
    async def get_lease(self, turn_id: str) -> Any: ...


@dataclass
class SummaryStatus:
    summary: str
    summary_up_to_msg_id: int | str | None
    compacted: bool
    retained_messages: int
    summarized_messages: int
    previous_history_tokens: int
    history_tokens: int


@asynccontextmanager
async def _idle_session(
    store: SessionStoreProtocol, session_id: str, coordinator: _TurnCoordinator
):
    """Use the ordinary turn lease so a second model call cannot race this one."""
    key = f"{coordination_scope(store)}:{session_id}"
    operation_id = f"compact_{uuid.uuid4().hex}"
    lease = await coordinator.acquire_turn(operation_id, key, operation_id)
    if lease is None:
        raise HistoryChanged

    async def renew():
        nonlocal lease
        while True:
            await asyncio.sleep(
                max(0.1, min(10.0, getattr(coordinator, "lease_ttl_seconds", 30) / 3))
            )
            renewed = await coordinator.renew_turn(lease)
            if renewed is None:
                return
            lease = renewed

    task = asyncio.create_task(renew())
    try:
        if await store.get_active_turn(session_id):
            raise HistoryChanged
        yield operation_id
    finally:
        task.cancel()
        try:
            with suppress(asyncio.CancelledError):
                await task
        finally:
            await coordinator.release_turn(lease)


async def _branch(store: SessionStoreProtocol, session_id: str, leaf_message_id: str | int | None):
    session = await store.get_session(session_id)
    if session is None:
        raise LookupError
    preferences = upgrade_workspace_preferences(session.get("preferences"))
    scope = get_workspace_scope()
    if (
        scope is not None
        and "workspace_id" in preferences
        and (str(preferences.get("workspace_id") or "") != scope.workspace_id)
    ):
        raise LookupError
    if preferences.get("workspace_mode") == WORKSPACE_MODE_MASTERY:
        # Guided learning owns a separate structured memory format.
        raise HistoryChanged
    if leaf_message_id is None:
        latest = await store.get_last_message(session_id)
        if latest is None:
            return session, []
        leaf_message_id = latest["id"]
    try:
        rows = await store.get_messages_for_context(session_id, leaf_message_id=leaf_message_id)
    except (ValueError, OverflowError) as exc:
        raise LookupError from exc
    if not rows or str(rows[-1]["id"]) != str(leaf_message_id):
        raise LookupError
    return session, rows


def _status(builder, rows, summary, covered, *, route=None, before=None):
    count = builder._model_tokens(
        with_current_summary_only(rows[covered:], summary), summary, route
    )
    return SummaryStatus(
        summary=summary,
        summary_up_to_msg_id=rows[covered - 1]["id"] if covered else None,
        compacted=before is not None,
        retained_messages=len(rows) - covered,
        summarized_messages=covered,
        previous_history_tokens=count if before is None else before,
        history_tokens=count,
    )


async def inspect_summary(
    store: SessionStoreProtocol, session_id: str, leaf_message_id: int | str | None
) -> SummaryStatus:
    session, rows = await _branch(store, session_id, leaf_message_id)
    return _status(ContextBuilder(store), rows, *branch_summary(session, rows))


@workspace_writer
async def compact_history(
    store: SessionStoreProtocol,
    session_id: str,
    leaf_message_id: int | str | None,
    coordinator: _TurnCoordinator,
    *,
    language: str | None = None,
    llm_selection: dict[str, Any] | None = None,
) -> SummaryStatus:
    """Fold older complete turns and preserve the latest exchange verbatim."""
    from deeptutor.services.settings.interface_settings import get_response_language

    async with _idle_session(store, session_id, coordinator) as operation_id:
        session, rows = await _branch(store, session_id, leaf_message_id)
        preferences = session.get("preferences") or {}
        builder = ContextBuilder(store)
        summary, covered = branch_summary(session, rows)
        # End on an assistant row, never between a question and its answer.
        # Also protect older sessions without private model-turn metadata.
        cutoff = next(
            (
                i + 1
                for i in range(len(rows) - 2, covered - 1, -1)
                if rows[i]["role"] == "assistant"
            ),
            0,
        )
        if not cutoff:
            return _status(builder, rows, summary, covered)
        selected = resolve_turn_model_selection(llm_selection or preferences.get("llm_selection"))
        language = (
            preferences.get("reply_language_override")
            or language
            or get_response_language(default="en")
        )
        config, token = activate_llm_selection(selected)
        try:
            route = model_route(config)
            before = _status(builder, rows, summary, covered, route=route).history_tokens
            # Use the display transcript for a user-visible summary. Do not
            # turn provider reasoning, system instructions or schemas into text.
            transcript = format_messages_as_transcript(rows[covered:cutoff])
            if not transcript:
                return _status(builder, rows, summary, covered, route=route)
            budget = builder._summary_budget(builder._history_budget(config), config)
            if summary:
                transcript = (
                    f"Existing summary:\n{summary}\n\nOlder turns to fold in:\n{transcript}"
                )

            async def check_lease() -> None:
                if not await coordinator.get_lease(operation_id):
                    raise HistoryChanged

            try:
                updated, _ = await builder._summarize(
                    session_id=session_id,
                    language=language,
                    source_text=transcript,
                    summary_budget=budget,
                    context_window=builder._effective_context_window(config),
                    check_lease=check_lease,
                )
            except HistoryChanged:
                raise
            except Exception as exc:
                raise SummaryUnavailable from exc
            if not updated.strip():
                raise SummaryUnavailable
            await check_lease()
            if await store.get_active_turn(session_id):
                raise HistoryChanged
            result = _status(builder, rows, updated, cutoff, route=route, before=before)
            if result.history_tokens >= before:
                return _status(builder, rows, summary, covered, route=route)
            if not await store.update_summary(
                session_id, updated, rows[cutoff - 1]["id"], expected=session
            ):
                raise HistoryChanged
            return result
        finally:
            reset_llm_selection(token)

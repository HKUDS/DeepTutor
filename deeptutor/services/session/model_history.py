"""Private, versioned model messages retained independently of display text.

Each assistant row owns one complete turn, including its prepared user input,
context updates and tool exchanges. Retention operates on these whole turns;
an older database without this metadata continues to use display history.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

from .provider_response_state import portable_tool_call_id

MODEL_TURN_KEY = "model_turn"
MODEL_TURN_VERSION = 1
# Structured Little Tutor source, written beside ``model_turn`` on the
# assistant row. Unlike the prompt text, it is a stable identity: the backfill
# can read it without parsing localized instructions.
SOURCE_MESSAGE_METADATA_KEY = "selection_source"
# Exact legacy runtime envelope, not a general delimiter in user text.
_MASTERY_SNAPSHOT_NOTICE = (
    "[Current-turn mastery_status snapshot]\n"
    "The runtime has already read mastery_status for this turn and active path. "
    "Use this result directly; do not call mastery_status again just to begin. "
    "Refresh with mastery_status after changing the path, mode, outline, or progress "
    "when updated state is needed. Earlier turns' snapshots are historical only.\n"
)
_MESSAGE_KEYS = frozenset(
    {
        "role",
        "content",
        "tool_calls",
        "tool_call_id",
        "name",
        "reasoning_content",
        "thinking_blocks",
        "_provider_response_state",
        "_context_snapshot",
        "_lesson_packet",
    }
)


def model_route(
    config: Any, *, provider: str | None = None, model: str | None = None
) -> dict[str, str]:
    """Scope private continuations to a connection, not just a public model ID.

    Two compatible gateways can share both model and binding. Persist only a
    digest of the endpoint, protocol and credential identity, never the values.
    """
    route = {
        "provider": provider or getattr(config, "binding", "") or "",
        "model": model or getattr(config, "model", "") or "",
    }
    identity = {}
    for key in (
        "provider_name",
        "provider_mode",
        "base_url",
        "effective_url",
        "api_format",
        "wire_api",
        "api_version",
        "api_key",
        "extra_headers",
    ):
        value = getattr(config, key, None)
        if isinstance(value, (str, dict, list)) and value:
            identity[key] = value
    if identity:
        serialized = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        route["connection"] = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return route


def matches_model_route(previous_route: Any, route: Any) -> bool:
    """A legacy record cannot prove ownership on a connection-aware route."""
    return isinstance(previous_route, dict) and bool(previous_route) and previous_route == route


def invalidate_snapshots(metadata: dict[str, Any]) -> bool:
    """Remove derived facts after a deletion, keeping whole model/tool exchanges."""
    turn = metadata.get(MODEL_TURN_KEY)
    if not isinstance(turn, dict) or not isinstance(turn.get("messages"), list):
        return False
    rows = turn["messages"]
    retained = [
        row
        for row in rows
        if not (
            isinstance(row, dict) and row.get("role") == "user" and row.get("_context_snapshot")
        )
    ]
    if len(retained) == len(rows):
        return False
    turn["messages"] = retained
    return True


def _is_complete_model_turn(value: Any) -> bool:
    """Acceptance checks shared with :func:`normalize_model_turn`.

    Existence-only callers (grouping, budget guards) must not pay for the
    cleaning and deep copy: re-serializing whole requests on the event loop
    starved long sessions (#2788).
    """
    if not isinstance(value, dict) or value.get("version") != MODEL_TURN_VERSION:
        return False
    if "system" in value and not isinstance(value["system"], str):
        return False
    tools = value.get("tools")
    if tools is not None:
        if not isinstance(tools, list):
            return False
        for tool in tools:
            if (
                not isinstance(tool, dict)
                or not isinstance(tool.get("function"), dict)
                or not isinstance(tool["function"].get("name"), str)
            ):
                return False
    route = value.get("route")
    if route is not None and (
        not isinstance(route, dict)
        or any(not isinstance(route.get(key), str) for key in ("provider", "model"))
    ):
        return False
    messages = value.get("messages")
    if not isinstance(messages, list) or not messages:
        return False
    pending: set[str] = set()
    for message in messages:
        if not isinstance(message, dict):
            return False
        role = message.get("role")
        if not isinstance(role, str) or role not in {"system", "user", "assistant", "tool"}:
            return False
        if role == "tool":
            call_id = message.get("tool_call_id")
            if not isinstance(call_id, str) or call_id not in pending:
                return False
            pending.remove(call_id)
        elif pending:
            return False
        calls = message.get("tool_calls")
        if calls is None:
            calls = []
        if not isinstance(calls, list) or (calls and role != "assistant"):
            return False
        for call in calls:
            if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                return False
            call_id = call.get("id")
            if not isinstance(call_id, str) or not call_id or call_id in pending:
                return False
            pending.add(call_id)
        if message.get("content") is not None and not isinstance(message["content"], (str, list)):
            return False
    return not pending


def normalize_model_turn(value: Any) -> dict[str, Any] | None:
    """Read an internal turn record only when its tool protocol is complete.

    Unknown versions and incomplete writes fall back to the displayed exchange.
    Do not truncate reasoning, image blocks or tool arguments during replay.
    """
    if not _is_complete_model_turn(value):
        return None
    cleaned: list[dict[str, Any]] = []
    for message in value["messages"]:
        cleaned.append({k: v for k, v in message.items() if k in _MESSAGE_KEYS})
    record = {"version": MODEL_TURN_VERSION, "messages": cleaned}
    for key in ("system", "tools", "route", "request_fingerprint", "tool_schemas_rejected"):
        if key in value:
            record[key] = value[key]
    calibration = value.get("context_calibration")
    if (
        isinstance(calibration, dict)
        and isinstance(calibration.get("counter"), str)
        and all(
            type(calibration.get(key)) is int and calibration[key] > 0
            for key in ("observed", "estimated")
        )
    ):
        record["context_calibration"] = {
            key: calibration[key] for key in ("counter", "observed", "estimated")
        }
    try:
        return _json_copy(record)
    except (_NotPlainJson, RecursionError):
        pass
    try:
        return json.loads(json.dumps(record, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError):
        return None


class _NotPlainJson(Exception):
    pass


def _json_copy(value: Any) -> Any:
    """Copy a plain JSON tree without re-encoding its (immutable) strings.

    Stored turns can hold the whole request of a long session (megabytes of
    text), and history is grouped several times per context build. A JSON
    round-trip scales with bytes; this walk scales with nodes. Anything that
    is not already plain JSON defers to the round-trip, which decides.
    """
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is float:
        if value != value or value in (float("inf"), float("-inf")):
            raise _NotPlainJson
        return value
    if type(value) is dict:
        copied: dict[str, Any] = {}
        for key, item in value.items():
            if type(key) is not str:
                raise _NotPlainJson
            copied[key] = _json_copy(item)
        return copied
    if type(value) is list:
        return [_json_copy(item) for item in value]
    raise _NotPlainJson


def model_turn(row: dict[str, Any]) -> dict[str, Any] | None:
    metadata = row.get("metadata")
    return (
        normalize_model_turn(metadata.get(MODEL_TURN_KEY)) if isinstance(metadata, dict) else None
    )


def has_model_turn(row: dict[str, Any]) -> bool:
    """Whether the row carries an admissible private turn, without copying it."""
    metadata = row.get("metadata")
    return isinstance(metadata, dict) and _is_complete_model_turn(metadata.get(MODEL_TURN_KEY))


def history_groups(
    rows: list[dict[str, Any]], *, pair_legacy: bool = False
) -> list[list[dict[str, Any]]]:
    """Keep an admitted user and its assistant together across budget cuts."""
    groups: list[list[dict[str, Any]]] = []
    for row in rows:
        if (
            row.get("role") == "assistant"
            and (pair_legacy or has_model_turn(row))
            and groups
            and groups[-1][-1].get("role") == "user"
        ):
            groups[-1].append(row)
        else:
            groups.append([row])
    return groups


def _without_completed_thinking(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop prefix-bound Anthropic thoughts only at the durable turn boundary.

    Current-turn tool rounds never pass through history replay. Keep their
    signed state intact, and leave the stored transcript and other providers'
    replay state untouched.
    """
    result = deepcopy(messages)
    for message in result:
        if message.get("role") != "assistant":
            continue
        message.pop("thinking_blocks", None)
        state = message.get("_provider_response_state")
        if isinstance(state, dict):
            state.pop("thinking_blocks", None)
            if not state:
                message.pop("_provider_response_state", None)
        content = message.get("content")
        if isinstance(content, list):
            message["content"] = [
                block
                for block in content
                if not isinstance(block, dict)
                or block.get("type") not in {"thinking", "redacted_thinking"}
            ]
    return result


def replay_group(
    rows: list[dict[str, Any]], route: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Prefer the model's complete exchange over the corresponding UI rows."""
    from .context_builder import expand_message_context

    if rows and rows[-1].get("role") == "assistant":
        record = model_turn(rows[-1])
        if record is not None:
            messages = record["messages"]
            original_input = str(rows[0].get("content") or "")
            for message in messages:
                content = message.get("content")
                if (
                    message.get("role") != "user"
                    or not isinstance(content, str)
                    # A tagged snapshot is the current format, already its own
                    # message; replay it byte-for-byte to keep the cache prefix.
                    or isinstance(message.get("_context_snapshot"), str)
                ):
                    continue
                # Older prepared inputs fused a fresh status read with the
                # learner's words. Remove only that exact valid suffix, never
                # a literal quotation present in the original user message.
                if _MASTERY_SNAPSHOT_NOTICE not in original_input:
                    prefix, separator, payload = content.rpartition(_MASTERY_SNAPSHOT_NOTICE)
                    if separator:
                        try:
                            state = json.loads(payload)
                        except (ValueError, TypeError):
                            state = None
                        if isinstance(state, dict) and isinstance(state.get("path_id"), str):
                            message["content"] = prefix.rstrip()
            if route and not matches_model_route(record.get("route"), route):
                # Signed thinking/encrypted response items belong to the route
                # that produced them. Tool evidence and public text are portable.
                for message in messages:
                    for key in ("_provider_response_state", "thinking_blocks", "reasoning_content"):
                        message.pop(key, None)
                    for call in message.get("tool_calls") or []:
                        call["id"] = portable_tool_call_id(call["id"])
                        call.pop("extra_content", None)
                    if message.get("role") == "tool":
                        message["tool_call_id"] = portable_tool_call_id(message["tool_call_id"])
            return _without_completed_thinking(messages)
    messages = []
    for row in rows:
        expanded = expand_message_context(row)
        metadata = row.get("metadata") or {}
        if row.get("role") == "assistant" and expanded and not (route and route.get("connection")):
            from .provider_response_state import normalize_provider_response_state

            state = normalize_provider_response_state(metadata.get("provider_response_state"))
            if state:
                expanded[-1]["_provider_response_state"] = state
        messages.extend(expanded)
    return _without_completed_thinking(messages)


#: Snapshot name the rolling summary rides under when it is replayed.
SUMMARY_SNAPSHOT_NAME = "conversation_summary"


def summary_snapshot(summary: str) -> dict[str, Any] | None:
    """Render the rolling summary as a replayable trailing context snapshot."""
    cleaned = (summary or "").strip()
    if not cleaned:
        return None
    return {
        "role": "user",
        "content": f"[Conversation summary]\n{cleaned}",
        "_context_snapshot": SUMMARY_SNAPSHOT_NAME,
    }


def with_current_summary_only(rows: list[dict[str, Any]], summary: str) -> list[dict[str, Any]]:
    """Drop stale tagged summaries from a detached projection of the selected branch.

    Legacy deletions could clear the cursor while leaving an archived copy in
    a later model turn. Keep unchanged snapshots byte-for-byte for prompt reuse.
    Never match text alone, since the learner might quote a summary.
    """
    current = summary_snapshot(summary)
    projected = []
    for row in rows:
        metadata = row.get("metadata") or {}
        turn = metadata.get(MODEL_TURN_KEY) if isinstance(metadata, dict) else None
        messages = turn.get("messages") if isinstance(turn, dict) else None
        if isinstance(messages, list):
            kept = [
                message
                for message in messages
                if not (
                    isinstance(message, dict)
                    and message.get("role") == "user"
                    and message.get("_context_snapshot") == SUMMARY_SNAPSHOT_NAME
                    and (not current or message.get("content") != current["content"])
                )
            ]
            if len(kept) != len(messages):
                turn = {**turn, "messages": kept}
                row = {**row, "metadata": {**metadata, MODEL_TURN_KEY: turn}}
        projected.append(row)
    return projected


def replay_history(
    rows: list[dict[str, Any]],
    summary: str = "",
    route: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Replay the retained model turns. ``summary`` is *not* injected here.

    The rolling summary is delivered by the answer loop as a trailing runtime
    snapshot instead (see :data:`SUMMARY_SNAPSHOT_NAME`, emitted from
    ``context.metadata["conversation_summary"]``). Prepending it — or even
    appending it to this list — would still place it ahead of the newest turn's
    own messages, so a later rewrite would invalidate everything behind it.
    Emitted as a snapshot after those bytes, a rewrite is a plain append and
    the previous request stays a cache hit.
    """
    messages: list[dict[str, Any]] = []
    for group in history_groups(rows):
        messages.extend(replay_group(group, route))
    # Preserve the sent prefix, including snapshots superseded by later updates.
    return messages


def complete_tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Close calls interrupted before their results could be admitted."""
    result = deepcopy(messages)
    pending: dict[str, None] = {}
    for message in result:
        for call in message.get("tool_calls") or []:
            pending[call["id"]] = None
        if message.get("role") == "tool":
            pending.pop(message.get("tool_call_id"), None)
    for call_id in pending:
        result.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": "The turn was interrupted before this tool result was available. Do not assume it succeeded.",
            }
        )
    return result

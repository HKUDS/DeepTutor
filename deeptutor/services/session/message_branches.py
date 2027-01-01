"""Resolve the selected path through persisted session messages."""

from collections import Counter, defaultdict
from typing import Any


def _parent_key(row: dict[str, Any]) -> str:
    parent = row.get("parent_message_id")
    return "null" if parent is None else str(parent)


def choose_branch(
    messages: list[dict[str, Any]], target: int | str
) -> dict[str, int | str]:
    """Store only choices at the forks leading to an edited message."""
    rows = {str(row["id"]): row for row in messages if row.get("id") is not None}
    counts = Counter(_parent_key(row) for row in rows.values())
    selected: dict[str, int | str] = {}
    key = str(target)
    seen: set[str] = set()
    while (row := rows.get(key)) is not None:
        if key in seen:
            return {}
        seen.add(key)
        key = _parent_key(row)
        if counts[key] > 1:
            selected[key] = row["id"]
    return selected


def merge_branch_choices(
    current: dict[str, Any], preferences: dict[str, Any]
) -> dict[str, Any]:
    previous = current.get("selected_branches")
    choices = previous if isinstance(previous, dict) else {}
    return {
        **preferences,
        "selected_branches": {**choices, **preferences["selected_branches"]},
    }


def _retain_transcript_tree(
    messages: list[dict[str, Any]], legacy_parents: dict[int | str, int | str]
) -> set[str]:
    rows = {str(row["id"]): row for row in messages if row.get("id") is not None}
    retained: set[str] = set()
    for key, row in rows.items():
        if not (str(row.get("content") or "").strip() or row.get("attachments") or row.get("events")):
            continue
        while key not in retained and (ancestor := rows.get(key)) is not None:
            retained.add(key)
            parent = legacy_parents.get(ancestor["id"], ancestor.get("parent_message_id"))
            if parent is None:
                break
            key = str(parent)
    return retained


def visible_branch(
    messages: list[dict[str, Any]], preferences: dict[str, Any]
) -> list[dict[str, Any]]:
    """Apply the chat branch choice, retaining linear histories without links."""
    selection = preferences.get("selected_branches")
    if not isinstance(selection, dict):
        selection = {}
    roots_only = all(row.get("parent_message_id") is None for row in messages)
    if roots_only and (
        any(row.get("role") == "assistant" for row in messages)
        or not any(str(row.get("id")) == str(selection.get("null", "")) for row in messages)
    ):
        return messages

    children: dict[str, list[dict[str, Any]]] = defaultdict(list)
    # Older SQLite transcripts have a flat prefix with unlinked assistant rows.
    # An append to that prefix must not strand the earlier turns.
    prefix = []
    for row in messages:
        if row.get("parent_message_id") is not None:
            break
        prefix.append(row)
    legacy_parents = (
        {row["id"]: previous["id"] for previous, row in zip(prefix, prefix[1:])}
        if any(row.get("role") == "assistant" for row in prefix)
        and selection.get("null") is None
        else {}
    )
    retained = _retain_transcript_tree(messages, legacy_parents)
    for row in messages:
        if (message_id := row.get("id")) is not None and str(message_id) in retained:
            parent = legacy_parents.get(message_id, row.get("parent_message_id"))
            children["null" if parent is None else str(parent)].append(row)

    if not children:
        return []

    # Keep hidden rows in the tree so their visible descendants stay linked.
    # Persisted numeric ids sort by row id, opaque ids by store order.
    for siblings in children.values():
        siblings.sort(key=lambda row: row["id"] if isinstance(row["id"], int) else 0)
    ids = {str(row["id"]) for siblings in children.values() for row in siblings}
    start = "null"
    if not children.get(start):
        start = next((key for key in children if key not in ids), next(iter(children)))

    # Compute continuation lengths iteratively for long chats. A back edge
    # contributes no descendants and the walk stops before repeating a row.
    depths: dict[str, int] = {}
    active: set[str] = set()
    pending = [(start, False)]
    while pending:
        key, visited = pending.pop()
        if visited:
            depths[key] = max(
                (1 + depths.get(str(row["id"]), 0) for row in children.get(key, ())),
                default=0,
            )
            active.remove(key)
        elif key not in depths and key not in active:
            active.add(key)
            pending.append((key, True))
            pending.extend((str(row["id"]), False) for row in children.get(key, ()))

    path: list[dict[str, Any]] = []
    visited_keys: set[str] = set()
    while start not in visited_keys and (siblings := children.get(start)):
        visited_keys.add(start)
        selected = str(selection.get(start))
        chosen = next((row for row in siblings if str(row["id"]) == selected), None)
        if chosen is None:
            chosen = max(reversed(siblings), key=lambda row: depths.get(str(row["id"]), 0))
        path.append(chosen)
        start = str(chosen["id"])
    return path

"""Resolve the selected path through persisted session messages."""

from collections import defaultdict
from typing import Any


def visible_branch(
    messages: list[dict[str, Any]], preferences: dict[str, Any]
) -> list[dict[str, Any]]:
    """Apply the chat branch choice, retaining linear histories without links."""
    selection = preferences.get("selected_branches")
    if not isinstance(selection, dict):
        selection = {}
    if all(row.get("parent_message_id") is None for row in messages) and not any(
        str(row.get("id")) == str(selection.get("null", "")) for row in messages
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
    for row in messages:
        if (message_id := row.get("id")) is not None:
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

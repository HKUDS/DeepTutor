"""Isolated PocketBase write tracer; deliberately not wired to any runtime path."""

import json
import re
import time
from typing import TYPE_CHECKING, Any

from deeptutor.services.request_access import get_current_user_or_none
from deeptutor.services.workspace.context import get_workspace_scope

if TYPE_CHECKING:
    from pocketbase import PocketBase


def write_new_session_turn(
    client: "PocketBase",
    *,
    session_id: str,
    turn_id: str,
    user_content: str,
    assistant_content: str,
    event_metadata: dict[str, Any],
    worker_id: str,
) -> None:
    """Write one new chain on a disposable, exclusively controlled database.

    The caller supplies a dedicated authenticated client and pre-provisioned
    ownership schema, with no other writers. No existing record can be used as
    a starting point. Requests are not atomic: discard the database on failure,
    do not retry, resume, or use this in an application deployment. Cutover
    requires draining legacy text-ID writers, proving the full native-key
    lifecycle with cross-process isolation and fencing, and separately reviewing
    authoritative historical ownership and migration.
    """
    user = get_current_user_or_none()
    workspace = get_workspace_scope()
    if (
        not client.auth_store.token
        or user is None
        or not user.id
        or workspace is None
        or workspace.archived
        or workspace.account_root != user.scope.root
    ):
        raise ValueError("An authenticated account and writable workspace are required")
    for text_id in (session_id, turn_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", text_id):
            raise ValueError("Invalid session or turn ID")

    def records(name: str) -> str:
        return f"/api/collections/{name}/records"

    def verified(row: Any, name: str, expected: dict[str, Any]) -> str:
        record_id = row.get("id") if isinstance(row, dict) else None
        if (
            not isinstance(record_id, str)
            or not re.fullmatch(r"[a-z0-9]{15}", record_id)
            or any(key not in row or row[key] != value for key, value in expected.items())
        ):
            raise ValueError(f"Cannot verify {name} binding")
        return record_id

    def create(name: str, payload: dict[str, Any], identity: dict[str, Any]) -> str:
        row = client.send(records(name), {"method": "POST", "body": {**payload, **identity}})
        return verified(row, name, identity)

    def require(name: str, record_id: str, identity: dict[str, Any]) -> None:
        expected = {"id": record_id, **identity}
        row = client.send(
            f"{records(name)}/{record_id}",
            {"method": "GET", "params": {"fields": ",".join(expected)}},
        )
        verified(row, name, expected)

    # Text IDs can reject a collision, never select a parent or prove ownership.
    workspace_filter = f"preferences_json.workspace_id={json.dumps(workspace.workspace_id)}"
    if not workspace.workspace_id:
        workspace_filter = (
            '(preferences_json.workspace_id="" || preferences_json.workspace_id=null)'
        )
    existing = client.send(
        records("sessions"),
        {
            "method": "GET",
            "params": {
                "filter": (
                    f"session_id={json.dumps(session_id)} && user_id={json.dumps(user.id)}"
                    f" && {workspace_filter}"
                ),
                "fields": "items.id",
                "perPage": 1,
            },
        },
    )
    if existing.get("items") != []:
        raise ValueError("Session ID already exists in this workspace")

    now = time.time()
    session_identity = {
        "session_id": session_id,
        "user_id": user.id,
        "preferences_json": {"workspace_id": workspace.workspace_id},
        "deleted_at": 0,
    }
    session_ref = create(
        "sessions",
        {
            "title": "New conversation",
            "status": "idle",
            "session_created_at": now,
            "session_updated_at": now,
        },
        session_identity,
    )
    child_identity = {"session_id": session_id, "session_ref": session_ref}

    def add_message(role: str, content: str) -> str:
        require("sessions", session_ref, session_identity)
        return create(
            "messages",
            {"content": content, "msg_created_at": time.time()},
            {**child_identity, "role": role},
        )

    add_message("user", user_content)
    require("sessions", session_ref, session_identity)
    turn_identity = {
        **child_identity,
        "turn_id": turn_id,
        "owner_id": worker_id,
        "status": "running",
    }
    turn_ref = create(
        "turns",
        {"turn_created_at": now, "turn_updated_at": now, "state_version": 1},
        turn_identity,
    )

    def require_unlinked_turn() -> None:
        require("sessions", session_ref, session_identity)
        require("turns", turn_ref, {**turn_identity, "assistant_message_id": ""})

    require_unlinked_turn()
    create(
        "turn_events",
        {"type": "result", "metadata_json": event_metadata, "event_timestamp": time.time()},
        {"turn_id": turn_id, "turn_ref": turn_ref, "session_id": session_id, "seq": 1},
    )
    assistant_id = add_message("assistant", assistant_content)
    require_unlinked_turn()
    require("messages", assistant_id, {**child_identity, "role": "assistant"})
    row = client.send(
        f"{records('turns')}/{turn_ref}",
        {
            "method": "PATCH",
            "body": {"assistant_message_id": assistant_id, "turn_updated_at": time.time()},
        },
    )
    verified(row, "turns", {"id": turn_ref, **turn_identity, "assistant_message_id": assistant_id})

"""Companion telemetry: append-only JSONL event log + best-effort EventBus publish.

* One JSON line per event, appended to
  ``data/partners/<partner_id>/telemetry/companion_events.jsonl``.
  Fields: ``type`` / ``partner_id`` / ``timestamp`` (UTC, millisecond)
  plus the event-specific fields.
* Each event is also published to ``deeptutor.events.event_bus`` (global
  observability). The JSONL file is the source of truth — the bus side
  channel is non-blocking: this API is synchronous and cannot ``await
  publish``, so when no running event loop exists the publish is skipped
  silently; a failed publish is logged at debug and never raised to the
  caller.
* Only ids and result categories are recorded: companion id, owner id,
  workspace id, persona preset(s). Never the user's raw text, and never the
  learning-context snapshot content.

Events:

* ``companion.created`` — companion first created.
  Fields: ``owner_id`` / ``workspace_id`` / ``persona`` (None until confirmed).
* ``companion.persona.selected`` — persona chosen or switched.
  Fields: ``from`` (previously confirmed preset, None if unconfirmed) /
  ``to`` (new preset id).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
from typing import Any, Mapping

from deeptutor.partners.config.paths import get_partner_dir

logger = logging.getLogger(__name__)

_TELEMETRY_FILE = Path("telemetry") / "companion_events.jsonl"
_write_lock = threading.Lock()


def _telemetry_path(partner_id: str) -> Path:
    return get_partner_dir(partner_id) / _TELEMETRY_FILE


def _publish_to_bus(event: Mapping[str, Any]) -> None:
    """Best-effort side channel. Must never raise into the caller.

    The bus's ``Event.type`` enum currently holds only the three capability
    types. Passing a plain event name through is safe: the bus dispatches
    only to handlers registered for known types, so an unknown companion
    event falls through with no handlers. The JSONL file remains the source
    of truth either way.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return  # sync context: nothing to await, JSONL is the source of truth
    try:
        from deeptutor.events.event_bus import Event, get_event_bus

        loop.create_task(
            get_event_bus().publish(
                Event(
                    type=event["type"],
                    task_id=f"companion:{event['partner_id']}:{event['type']}",
                    user_input="",
                    agent_output="",
                    metadata={"companion_event": dict(event)},
                )
            )
        )
    except Exception:
        logger.debug(
            "Companion event %s: event bus publish unavailable",
            event.get("type"),
        )


def record(event_type: str, partner_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
    """Append one companion event (append-only JSONL). Never raises: a
    broken telemetry path must not block companion creation or persona
    switching.

    ``fields`` must contain only ids / result categories: owner id,
    workspace id, persona preset ids. No raw user text, no snapshot content.
    """
    event: dict[str, Any] = {
        "type": event_type,
        "partner_id": partner_id,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
    }
    event.update(fields)
    try:
        with _write_lock:
            path = _telemetry_path(partner_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        _publish_to_bus(event)
    except Exception:
        logger.warning(
            "Failed to record companion telemetry %s for partner %s",
            event_type,
            partner_id,
            exc_info=True,
        )
    return event

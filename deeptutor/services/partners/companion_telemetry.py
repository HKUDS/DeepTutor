"""Lightweight F9 telemetry for Companion proactive delivery & IM lifecycle.

Events are appended to ``data/partners/<partner_id>/telemetry/companion_events.jsonl``
using a cross-thread lock and also forwarded best-effort onto
``deeptutor.events.event_bus`` so global observers can consume them without
blocking delivery.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any

from deeptutor.partners.config.paths import get_partner_dir

logger = logging.getLogger(__name__)

_write_lock = threading.Lock()
_MAX_TELEMETRY_LINES = 5000
_TRIM_KEEP_LINES = 2500
_MAX_ERROR_MESSAGE_LEN = 200
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

COMPANION_TELEMETRY_EVENTS = frozenset(
    {
        "companion.im.bound",
        "companion.im.unbound",
        "companion.im.primary_changed",
        "companion.proactive.generated",
        "companion.proactive.rate_limited",
        "companion.proactive.delivered",
        "companion.proactive.delivery_failed",
        "companion.proactive.read",
        "companion.proactive.replied",
    }
)


def _sanitize_error_message(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = _URL_RE.sub("[url]", text)
    text = " ".join(text.split())
    if len(text) > _MAX_ERROR_MESSAGE_LEN:
        return text[: _MAX_ERROR_MESSAGE_LEN - 1] + "…"
    return text


def _rotate_if_needed(path: Path) -> None:
    """Keep companion_events.jsonl bounded so long-lived companions do not grow unbounded."""
    try:
        if not path.exists() or path.stat().st_size < 512_000:
            return
        lines = path.read_text(encoding="utf-8").splitlines()
        if len(lines) <= _MAX_TELEMETRY_LINES:
            return
        kept = "\n".join(lines[-_TRIM_KEEP_LINES:]) + "\n"
        tmp = path.with_suffix(".jsonl.tmp")
        tmp.write_text(kept, encoding="utf-8")
        tmp.replace(path)
    except OSError:
        logger.debug("Skipped telemetry rotation for %s", path, exc_info=True)


def _telemetry_path(partner_id: str) -> Path:
    telemetry_dir = get_partner_dir(partner_id) / "telemetry"
    telemetry_dir.mkdir(parents=True, exist_ok=True)
    return telemetry_dir / "companion_events.jsonl"


def _publish_to_event_bus(record: dict[str, Any]) -> None:
    """Best-effort publish onto the global EventBus when an event loop is live."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    try:
        from deeptutor.events.event_bus import Event, EventBus, EventType

        bus = EventBus()
        event = Event(
            type=EventType.COMPANION_EVENT,
            task_id=str(record.get("message_id") or record.get("partner_id") or "companion"),
            user_input=str(record.get("event") or ""),
            agent_output=str(record.get("status") or record.get("channel") or ""),
            success=record.get("event") != "companion.proactive.delivery_failed",
            metadata={"companion_telemetry": dict(record)},
        )
        loop.create_task(bus.publish(event))
    except Exception:
        logger.debug("Skipped EventBus publish for companion telemetry", exc_info=True)


def record_companion_event(
    partner_id: str,
    event_name: str,
    *,
    actor_id: str | None = None,
    payload: dict[str, Any] | None = None,
    timestamp: datetime | None = None,
) -> dict[str, Any]:
    """Append one companion telemetry event to JSONL and return the written record."""
    ts = timestamp or datetime.now(timezone.utc)
    record: dict[str, Any] = {
        "event": str(event_name),
        "partner_id": str(partner_id),
        "timestamp": ts.isoformat(),
    }
    if actor_id:
        record["actor_id"] = str(actor_id)
    if payload:
        for key, value in payload.items():
            if value is None:
                continue
            if key == "error_message":
                sanitized = _sanitize_error_message(value)
                if sanitized:
                    record[key] = sanitized
            else:
                record[key] = value

    try:
        path = _telemetry_path(partner_id)
        line = json.dumps(record, ensure_ascii=False)
        with _write_lock:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
            _rotate_if_needed(path)
    except Exception:
        logger.exception(
            "Failed to write companion telemetry event %s for %s", event_name, partner_id
        )

    _publish_to_event_bus(record)
    return record


def read_companion_events(
    partner_id: str,
    *,
    event_name: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Read recent telemetry events for *partner_id* (newest last)."""
    path = get_partner_dir(partner_id) / "telemetry" / "companion_events.jsonl"
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(item, dict):
                    continue
                if event_name and item.get("event") != event_name:
                    continue
                records.append(item)
    except OSError:
        logger.exception("Failed to read companion telemetry for %s", partner_id)
        return []
    if limit > 0:
        return records[-limit:]
    return records


def summarize_reply_metrics(partner_id: str) -> dict[str, Any]:
    """Compute F9 proactive reply rate and channel breakdown from stored events."""
    events = read_companion_events(partner_id, limit=0)
    generated_ids: set[str] = set()
    replied_within_24h_ids: set[str] = set()
    channel_replies: dict[str, int] = {}

    for item in events:
        name = item.get("event")
        message_id = str(item.get("message_id") or "").strip()
        if name == "companion.proactive.generated" and message_id:
            generated_ids.add(message_id)
        elif name == "companion.proactive.replied":
            source = str(item.get("source") or "unknown")
            channel_replies[source] = channel_replies.get(source, 0) + 1
            if message_id and item.get("within_24h") is True:
                replied_within_24h_ids.add(message_id)

    total_sent = len(generated_ids)
    replied_24h = (
        len(replied_within_24h_ids & generated_ids)
        if generated_ids
        else len(replied_within_24h_ids)
    )
    rate = (replied_24h / total_sent) if total_sent > 0 else 0.0
    return {
        "proactive_sent": total_sent,
        "replied_within_24h": replied_24h,
        "reply_rate_24h": round(rate, 4),
        "replies_by_channel": channel_replies,
    }


__all__ = [
    "COMPANION_TELEMETRY_EVENTS",
    "read_companion_events",
    "record_companion_event",
    "summarize_reply_metrics",
]

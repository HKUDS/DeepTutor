"""Companion proactive message delivery, unread state, and IM channel binding management.

Module C core service:
- Authoritative persistence in ``companion:main`` session store + atomic unread/delivery state.
- Daily disturbance cap (N) enforcement per user local calendar day.
- Strict-mode delivery to the sole ``primary_channel`` (Weixin or Feishu) with
  targeted retries for transient errors and fast-fail fallback to Web unread.
- Cross-device unread synchronization (SSE hub + Web/IM read clearing + F9 telemetry).
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys
from threading import Lock
import time
from typing import Any, Iterator, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from deeptutor.multi_user.models import CurrentUser
from deeptutor.partners.bus.events import OutboundMessage
from deeptutor.partners.channels.base import ChannelDeliveryError
from deeptutor.partners.config.paths import get_partner_dir, get_partner_user_dir
from deeptutor.services.partners.companion_telemetry import record_companion_event
from deeptutor.services.partners.links import linked_user_id

logger = logging.getLogger(__name__)

COMPANION_SESSION_KEY = "companion:main"
SUPPORTED_COMPANION_CHANNELS: tuple[str, ...] = ("weixin", "feishu")
DEFAULT_DISTURBANCE_CAP = 5
_MAX_DAILY_COUNT_DAYS = 14
_MAX_DELIVERY_RECORDS = 200
_STALE_PENDING_SECONDS = 60.0
_DEFAULT_RETRY_DELAYS: tuple[float, ...] = (1.0, 2.0, 4.0)

_state_thread_lock = Lock()


@dataclass(frozen=True)
class ProactiveDeliveryResult:
    """Structured result returned to callers (Module A/B, APIs, tests)."""

    ok: bool
    status: Literal[
        "delivered",
        "web_only",
        "failed_fallback_web",
        "rate_limited",
        "in_progress",
    ]
    message_id: str | None = None
    channel: str = "web"
    im_delivered: bool = False
    error_code: str | None = None
    error_message: str | None = None
    retry_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _default_state() -> dict[str, Any]:
    return {
        "unread_count": 0,
        "unread_message_ids": [],
        "pending_reply_message_ids": [],
        "pending_reply_timestamps": {},
        "last_proactive_at": None,
        "last_read_at": None,
        "last_read_source": None,
        "dismissed_failure_at": None,
        "daily_proactive_counts": {},
        "delivery_records": {},
    }


@contextmanager
def _state_lock(path: Path) -> Iterator[None]:
    """Serialize read-modify-write across backend workers as well as threads."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _state_thread_lock:
        lock_path = path.with_name(f".{path.name}.lock")
        with lock_path.open("a+b") as handle:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if sys.platform == "win32":  # pragma: no cover - Windows only
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                handle.seek(0)
                if sys.platform == "win32":  # pragma: no cover - Windows only
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _state_path(partner_id: str, actor_id: str | None) -> Path:
    cleaned_actor = str(actor_id or "").strip()
    if cleaned_actor:
        return get_partner_user_dir(partner_id, cleaned_actor) / "companion_delivery_state.json"
    return get_partner_dir(partner_id) / "companion_delivery_state.json"


def _read_state(path: Path, *, strict: bool = False) -> dict[str, Any]:
    base = _default_state()
    if not path.exists():
        return base
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        if strict:
            raise
        logger.warning("Corrupt or unreadable companion delivery state at %s; resetting", path)
        return base
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("Invalid delivery state")
        return base
    state = dict(base)
    state["unread_count"] = max(0, int(raw.get("unread_count", 0) or 0))
    state["unread_message_ids"] = [
        str(x) for x in (raw.get("unread_message_ids") or []) if str(x or "").strip()
    ]
    state["pending_reply_message_ids"] = [
        str(x) for x in (raw.get("pending_reply_message_ids") or []) if str(x or "").strip()
    ]
    raw_ts = raw.get("pending_reply_timestamps")
    state["pending_reply_timestamps"] = (
        {str(k): str(v) for k, v in raw_ts.items() if k and v} if isinstance(raw_ts, dict) else {}
    )
    state["last_proactive_at"] = raw.get("last_proactive_at")
    state["last_read_at"] = raw.get("last_read_at")
    state["last_read_source"] = raw.get("last_read_source")
    state["dismissed_failure_at"] = raw.get("dismissed_failure_at")
    raw_daily = raw.get("daily_proactive_counts")
    if strict and "daily_proactive_counts" in raw and not isinstance(raw_daily, dict):
        raise ValueError("Invalid daily count")
    state["daily_proactive_counts"] = (
        {str(k): max(0, int(v or 0)) for k, v in raw_daily.items() if str(k or "").strip()}
        if isinstance(raw_daily, dict)
        else {}
    )
    raw_records = raw.get("delivery_records")
    state["delivery_records"] = (
        {str(k): dict(v) for k, v in raw_records.items() if k and isinstance(v, dict)}
        if isinstance(raw_records, dict)
        else {}
    )
    return state


def _trim_state(state: dict[str, Any]) -> None:
    daily = state.get("daily_proactive_counts") or {}
    if len(daily) > _MAX_DAILY_COUNT_DAYS:
        keep_days = sorted(daily.keys())[-_MAX_DAILY_COUNT_DAYS:]
        state["daily_proactive_counts"] = {day: daily[day] for day in keep_days}

    records = state.get("delivery_records") or {}
    if len(records) > _MAX_DELIVERY_RECORDS:
        excess = len(records) - _MAX_DELIVERY_RECORDS
        for key in list(records.keys())[:excess]:
            records.pop(key, None)

    unread_ids = state.get("unread_message_ids") or []
    if len(unread_ids) > _MAX_DELIVERY_RECORDS:
        state["unread_message_ids"] = unread_ids[-_MAX_DELIVERY_RECORDS:]

    pending_list = state.get("pending_reply_message_ids") or []
    if len(pending_list) > _MAX_DELIVERY_RECORDS:
        state["pending_reply_message_ids"] = pending_list[-_MAX_DELIVERY_RECORDS:]

    pending_ids = set(state.get("pending_reply_message_ids") or [])
    ts_map = state.get("pending_reply_timestamps") or {}
    for key in list(ts_map.keys()):
        if key not in pending_ids:
            ts_map.pop(key, None)


def _write_state(path: Path, state: dict[str, Any]) -> None:
    _trim_state(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _resolve_actor_id(actor: CurrentUser | str | None) -> str | None:
    if actor is None:
        return None
    if isinstance(actor, str):
        cleaned = actor.strip()
        return cleaned or None
    from deeptutor.services.partners.interaction import personal_actor_id

    return personal_actor_id(actor)


def _owner_actor(partner_id: str, config: Any | None = None) -> CurrentUser | None:
    """The companion owner's account, or ``None`` when it has none (or is gone)."""
    if config is None:
        from deeptutor.services.partners.manager import get_partner_manager

        mgr = get_partner_manager()
        instance = mgr.get_partner(partner_id)
        config = instance.config if instance is not None else mgr.load_config(partner_id)
    owner_id = str(getattr(config, "owner_id", "") or "").strip()
    if not owner_id:
        return None
    from deeptutor.services.partners.interaction import actor_for_account

    try:
        return actor_for_account(owner_id)
    except Exception:
        logger.debug("Could not resolve companion owner %r", owner_id, exc_info=True)
        return None


def resolve_companion_actor_id(
    partner_id: str,
    actor: CurrentUser | str | None = None,
    *,
    config: Any | None = None,
) -> str | None:
    """The key that scopes one human's companion delivery state and unread stream.

    Every reader and writer — proactive delivery, Web/IM reply sync, the unread
    snapshot, mark-read, the SSE subscription and its publishes, delivery logs —
    resolves through here, so an unread badge is never written under one key
    and read under another.

    - A ``CurrentUser`` maps through ``personal_actor_id`` exactly like the
      Partner session stores: admins (including the single-user local admin)
      share the partner-level scope (``None``).
    - A string is an already-resolved personal actor id and is used as is.
    - ``None`` means no human context (a scheduled reminder, an unlinked IM
      sender): the state belongs to the companion's owner, resolved the same
      way as a ``CurrentUser`` — so a ``local-admin`` owner maps to ``None``.
    """
    if actor is not None:
        return _resolve_actor_id(actor)
    owner = _owner_actor(partner_id, config)
    if owner is None:
        return None
    from deeptutor.services.partners.interaction import personal_actor_id

    return personal_actor_id(owner)


def _reserve(
    state: dict[str, Any], mid: str, now_iso: str, today_local: str, counted: bool
) -> None:
    today_count = state["daily_proactive_counts"].get(today_local, 0)
    state["unread_count"] = int(state.get("unread_count", 0)) + 1
    if mid not in state["unread_message_ids"]:
        state["unread_message_ids"].append(mid)
    if mid not in state["pending_reply_message_ids"]:
        state["pending_reply_message_ids"].append(mid)
    state["pending_reply_timestamps"][mid] = now_iso
    state["last_proactive_at"] = now_iso
    if counted:
        state["daily_proactive_counts"][today_local] = today_count + 1


def _message_topic(state: dict[str, Any], mid: str) -> str:
    record = state["delivery_records"].get(mid, {})
    return record.get("_outbox", {}).get("topic", COMPANION_SESSION_KEY)


def _read_channel(state: dict[str, Any], topic: str, through: str | None = None) -> list[str]:
    ids = state["unread_message_ids"]
    if through is not None:
        if through not in ids:
            return []
        ids = ids[: ids.index(through) + 1]
    cleared = [mid for mid in ids if _message_topic(state, mid) == topic]
    seen = set(cleared)
    remaining = [mid for mid in state["unread_message_ids"] if mid not in seen]
    state["unread_message_ids"] = remaining
    state["unread_count"] = len(remaining)
    return cleared


def _visible_delivery(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key != "_outbox"}


def _undo_reservation(state: dict[str, Any], mid: str, date_local: str, counted: bool) -> bool:
    """Remove *mid*'s reservation from *state*: its record, unread entry and cap slot."""
    if state["delivery_records"].pop(mid, None) is None:
        return False
    if mid in state["unread_message_ids"]:
        state["unread_message_ids"].remove(mid)
        state["unread_count"] = max(0, int(state.get("unread_count", 0)) - 1)
    if mid in state["pending_reply_message_ids"]:
        state["pending_reply_message_ids"].remove(mid)
    state["pending_reply_timestamps"].pop(mid, None)
    daily = state["daily_proactive_counts"]
    if counted and date_local and int(daily.get(date_local, 0)) > 0:
        daily[date_local] = int(daily[date_local]) - 1
    return True


def _release_reservation(state_path: Path, mid: str, date_local: str, counted: bool) -> None:
    """Undo a delivery reservation whose message never reached companion:main."""
    try:
        with _state_lock(state_path):
            state = _read_state(state_path)
            if _undo_reservation(state, mid, date_local, counted):
                _write_state(state_path, state)
    except Exception:
        logger.exception("Could not release delivery reservation %s", mid)


def _default_timezone_name(config: Any | None = None) -> str | None:
    """Resolve user/companion timezone before falling back to server local time."""
    if config is not None:
        cfg_tz = str(getattr(config, "timezone", "") or "").strip()
        if cfg_tz:
            return cfg_tz
    try:
        from deeptutor.services.config.runtime_settings import load_runtime_settings

        settings = load_runtime_settings()
        if isinstance(settings, dict):
            for section_key in ("general", "calendar", "user", "companion"):
                section = settings.get(section_key)
                if isinstance(section, dict):
                    tz_val = str(
                        section.get("timezone")
                        or section.get("default_timezone")
                        or section.get("tzid")
                        or ""
                    ).strip()
                    if tz_val:
                        return tz_val
            top_tz = str(settings.get("timezone") or "").strip()
            if top_tz:
                return top_tz
    except Exception:
        pass
    return None


def _local_date_str(now: datetime, timezone_name: str | None, *, config: Any | None = None) -> str:
    effective_tz = timezone_name or _default_timezone_name(config)
    if effective_tz:
        try:
            tz = ZoneInfo(effective_tz)
            return now.astimezone(tz).strftime("%Y-%m-%d")
        except Exception:
            logger.debug("Invalid timezone %r; falling back to local time", effective_tz)
    return now.astimezone().strftime("%Y-%m-%d")


def _mask_recipient(recipient_id: str) -> str:
    value = str(recipient_id or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return f"{value[:2]}***{value[-2:]}" if len(value) > 4 else "***"
    return f"{value[:4]}…{value[-4:]}"


def _classify_delivery_exception(channel: str, exc: Exception) -> tuple[str, str, bool]:
    """Map an exception from channel.send() into (error_code, message, retryable)."""
    if isinstance(exc, ChannelDeliveryError):
        return exc.error_code, exc.message, exc.retryable
    if isinstance(
        exc, (httpx.TimeoutException, httpx.TransportError, TimeoutError, ConnectionError)
    ):
        # WeChat iLink has no server-side dedup key, so retrying an ambiguous
        # client timeout can deliver duplicate messages. Feishu sends a dedup uuid.
        retryable = channel != "weixin"
        return "network_timeout", str(exc) or type(exc).__name__, retryable
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code if exc.response is not None else 0
        if status_code >= 500:
            return "provider_5xx", f"Upstream HTTP {status_code}: {exc}", True
        code = "feishu_api_rejected" if channel == "feishu" else "channel_send_failed"
        return code, f"Upstream HTTP {status_code}: {exc}", False
    text = str(exc) or type(exc).__name__
    lowered = text.lower()
    if channel == "weixin":
        if "context_token" in lowered:
            return "weixin_context_token_missing", text, False
        if "errcode -14" in lowered or "session paused" in lowered or "session expired" in lowered:
            return "weixin_session_expired", text, False
        if "not initialized" in lowered or "not authenticated" in lowered:
            return "channel_not_running", text, False
    if "timeout" in lowered or "timed out" in lowered:
        retryable = channel != "weixin"
        return "network_timeout", text, retryable
    if channel == "feishu":
        return "feishu_api_rejected", text, False
    return "channel_send_failed", text, False


class CompanionUnreadHub:
    """In-process pub/sub hub backing ``GET /api/partners/companion/unread/stream``.

    Subscriptions are strictly scoped by ``(partner_id, actor_key)`` so one
    user's companion unread badge never leaks to other users or companions.
    """

    def __init__(self) -> None:
        self._subscribers: dict[tuple[str, str], set[asyncio.Queue[dict[str, Any]]]] = {}

    @staticmethod
    def _key(partner_id: str | None, actor_id: str | None) -> tuple[str, str]:
        return (str(partner_id or "").strip(), str(actor_id or "").strip())

    def subscribe(
        self,
        actor_id: str | None,
        *,
        partner_id: str | None = None,
    ) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        key = self._key(partner_id, actor_id)
        self._subscribers.setdefault(key, set()).add(queue)
        return queue

    def unsubscribe(
        self,
        actor_id: str | None,
        queue: asyncio.Queue[dict[str, Any]],
        *,
        partner_id: str | None = None,
    ) -> None:
        key = self._key(partner_id, actor_id)
        subs = self._subscribers.get(key)
        if subs is None:
            return
        subs.discard(queue)
        if not subs:
            self._subscribers.pop(key, None)

    def publish(
        self,
        actor_id: str | None,
        payload: dict[str, Any],
        *,
        partner_id: str | None = None,
    ) -> None:
        target_partner = str(partner_id or payload.get("companion_id") or "").strip()
        key = self._key(target_partner, actor_id)
        for queue in tuple(self._subscribers.get(key, ())):
            try:
                queue.put_nowait(dict(payload))
            except Exception:
                logger.debug("Failed to enqueue unread SSE update", exc_info=True)


_unread_hub = CompanionUnreadHub()


def get_companion_unread_hub() -> CompanionUnreadHub:
    return _unread_hub


class SourceUnavailable(Exception):
    """跟进所依据的原消息已被移除。"""


class CompanionDeliveryService:
    """Coordinates proactive delivery, unread state, and IM channel binding rules."""

    def __init__(self, *, retry_delays: tuple[float, ...] = _DEFAULT_RETRY_DELAYS) -> None:
        self._retry_delays = retry_delays

    # ── Unread & delivery state inspection ────────────────────────

    def unread_messages(self, partner_id: str, *, actor: CurrentUser) -> list[dict[str, str]]:
        path = _state_path(partner_id, resolve_companion_actor_id(partner_id, actor))
        with _state_lock(path):
            state = _read_state(path)
            return [
                {"message_id": mid, "topic": _message_topic(state, mid)}
                for mid in reversed(state["unread_message_ids"])
            ]

    def get_unread_state(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
    ) -> dict[str, Any]:
        actor_id = resolve_companion_actor_id(partner_id, actor)
        path = _state_path(partner_id, actor_id)
        with _state_lock(path):
            state = _read_state(path)
        has_failure = self._has_unread_failure(state)
        return {
            "companion_id": partner_id,
            "unread_count": state["unread_count"],
            "unread_message_ids": list(state["unread_message_ids"]),
            "last_proactive_at": state["last_proactive_at"],
            "last_read_at": state["last_read_at"],
            "last_read_source": state["last_read_source"],
            "has_delivery_failure": has_failure,
        }

    def _publish_unread(self, state_path: Path, actor_id: str | None, companion_id: str) -> None:
        """Push the unread badge as currently stored, never a value cached earlier."""
        with _state_lock(state_path):
            state = _read_state(state_path)
        _unread_hub.publish(
            actor_id,
            {
                "companion_id": companion_id,
                "unread_count": state["unread_count"],
                "last_proactive_at": state["last_proactive_at"],
                "has_delivery_failure": self._has_unread_failure(state),
            },
            partner_id=companion_id,
        )

    @staticmethod
    def _has_unread_failure(state: dict[str, Any]) -> bool:
        records = state.get("delivery_records") or {}
        unread_ids = set(state.get("unread_message_ids") or [])
        if unread_ids:
            return any((records.get(mid) or {}).get("status") == "failed" for mid in unread_ids)
        if not records:
            return False
        latest_key = list(records.keys())[-1]
        return (records.get(latest_key) or {}).get("status") == "failed"

    def get_delivery_logs(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        actor_id = resolve_companion_actor_id(partner_id, actor)
        path = _state_path(partner_id, actor_id)
        with _state_lock(path):
            state = _read_state(path)
        records = state.get("delivery_records") or {}
        items = [
            {"message_id": message_id, **_visible_delivery(record)}
            for message_id, record in records.items()
        ]
        items.reverse()
        return items[: max(1, limit)]

    def merge_delivery_metadata(
        self,
        partner_id: str,
        messages: list[dict[str, Any]],
        *,
        actor: CurrentUser | str | None = None,
    ) -> list[dict[str, Any]]:
        """Overlay latest delivery status onto history messages without rewriting JSONL."""
        if not messages:
            return messages
        actor_id = resolve_companion_actor_id(partner_id, actor)
        path = _state_path(partner_id, actor_id)
        if not path.exists():
            return messages
        with _state_lock(path):
            state = _read_state(path)
        records = state.get("delivery_records") or {}
        if not records:
            return messages
        for msg in messages:
            meta = msg.get("metadata")
            if not isinstance(meta, dict):
                continue
            mid = str(meta.get("message_id") or "").strip()
            if mid and mid in records:
                meta["delivery"] = _visible_delivery(records[mid])
        return messages

    # ── Channel binding summary & management ──────────────────────

    @staticmethod
    def _resolve_channel_recipient(config: Any, channel_name: str) -> str:
        recipients = dict(getattr(config, "channel_recipients", None) or {})
        direct = str(recipients.get(channel_name, "") or "").strip()
        if direct:
            return direct
        ch_cfg = (getattr(config, "channels", None) or {}).get(channel_name)
        if isinstance(ch_cfg, dict):
            stored = str(ch_cfg.get("recipient_id", "") or "").strip()
            if stored:
                return stored
            if channel_name == "feishu":
                allow_from = ch_cfg.get("allow_from") or []
                for item in allow_from:
                    candidate = str(item or "").strip()
                    if candidate and candidate != "*":
                        return candidate
        return ""

    @staticmethod
    def _is_channel_bound(config: Any, channel_name: str) -> bool:
        ch_cfg = (getattr(config, "channels", None) or {}).get(channel_name)
        if not isinstance(ch_cfg, dict) or not bool(ch_cfg.get("enabled", False)):
            return False
        if channel_name == "weixin":
            return bool(str(ch_cfg.get("token", "") or "").strip())
        if channel_name == "feishu":
            return bool(
                str(ch_cfg.get("app_id", "") or "").strip()
                and str(ch_cfg.get("app_secret", "") or "").strip()
            )
        return True

    def get_channel_binding_summary(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
    ) -> dict[str, Any]:
        from deeptutor.services.partners.manager import get_partner_manager

        mgr = get_partner_manager()
        instance = mgr.get_partner(partner_id)
        config = instance.config if instance is not None else mgr.load_config(partner_id)
        if config is None:
            raise KeyError(f"Partner '{partner_id}' not found")

        channel_manager = instance.channel_manager if instance is not None else None
        status_map = (
            channel_manager.get_status()
            if channel_manager is not None and hasattr(channel_manager, "get_status")
            else {}
        )
        channels_info: dict[str, dict[str, Any]] = {}
        for ch_name in SUPPORTED_COMPANION_CHANNELS:
            ch_cfg = (config.channels or {}).get(ch_name)
            enabled = bool(isinstance(ch_cfg, dict) and ch_cfg.get("enabled", False))
            bound = self._is_channel_bound(config, ch_name)
            recipient = self._resolve_channel_recipient(config, ch_name)
            live_ch = (
                channel_manager.channels.get(ch_name)
                if channel_manager is not None and hasattr(channel_manager, "channels")
                else None
            )
            ch_status = status_map.get(ch_name) if isinstance(status_map, dict) else None
            running = bool(
                (live_ch is not None and getattr(live_ch, "is_running", False))
                or (isinstance(ch_status, dict) and ch_status.get("running"))
            )
            setup = (
                dict(getattr(live_ch, "setup_state", {}) or {})
                if live_ch is not None
                else dict((ch_status or {}).get("setup") or {})
            )
            setup_status = str(setup.get("status") or "").strip().lower()
            has_connection_error = setup_status in {"error", "action_required"}
            error_message = str(setup.get("message") or "").strip() if has_connection_error else ""
            if has_connection_error:
                running = False
            session_expired = False
            needs_activation_message = False
            if ch_name == "weixin":
                if live_ch is not None and hasattr(live_ch, "is_session_paused"):
                    session_expired = bool(live_ch.is_session_paused())
                has_ctx = bool(
                    live_ch is not None
                    and recipient
                    and hasattr(live_ch, "has_active_context_token")
                    and live_ch.has_active_context_token(recipient)
                )
                proactive_ready = bool(
                    bound
                    and running
                    and not has_connection_error
                    and recipient
                    and has_ctx
                    and not session_expired
                )
                needs_activation_message = bool(
                    bound and not has_connection_error and not session_expired and not has_ctx
                )
            else:
                proactive_ready = bool(bound and running and not has_connection_error and recipient)
                needs_activation_message = bool(
                    bound and not has_connection_error and not recipient
                )

            channels_info[ch_name] = {
                "bound": bound,
                "enabled": enabled,
                "running": running,
                "connection_status": setup_status or ("running" if running else "stopped"),
                "error_message": error_message,
                "recipient_masked": _mask_recipient(recipient),
                "has_recipient": bool(recipient),
                "proactive_ready": proactive_ready,
                "needs_activation_message": needs_activation_message,
                "session_expired": session_expired,
                "setup": setup,
            }

        logs = self.get_delivery_logs(partner_id, actor=actor, limit=20)
        actor_id = resolve_companion_actor_id(partner_id, actor, config=config)
        state_path = _state_path(partner_id, actor_id)
        dismissed_at = ""
        if state_path.exists():
            with _state_lock(state_path):
                dismissed_at = str(_read_state(state_path).get("dismissed_failure_at") or "")

        # Keep only active, unrecovered failures (at most 1 latest per bound channel).
        # Once a channel succeeds later, its older failures auto-clear from the alert.
        seen_channels: set[str] = set()
        recent_failures: list[dict[str, Any]] = []
        for item in logs:
            ch = str(item.get("target_channel") or "").strip()
            if ch not in SUPPORTED_COMPANION_CHANNELS or ch in seen_channels:
                continue
            seen_channels.add(ch)
            if item.get("status") != "failed":
                continue
            if not channels_info.get(ch, {}).get("bound"):
                continue
            attempted_at = str(item.get("attempted_at") or "")
            if dismissed_at and attempted_at and attempted_at <= dismissed_at:
                continue
            recent_failures.append(item)

        return {
            "partner_id": partner_id,
            "primary_channel": str(getattr(config, "primary_channel", "") or "").strip(),
            "disturbance_cap": int(
                getattr(config, "disturbance_cap", DEFAULT_DISTURBANCE_CAP)
                or DEFAULT_DISTURBANCE_CAP
            ),
            "channels": channels_info,
            "recent_failures": recent_failures,
            "recent_logs": logs[:10],
        }

    def dismiss_delivery_failures(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
    ) -> dict[str, Any]:
        actor_id = resolve_companion_actor_id(partner_id, actor)
        path = _state_path(partner_id, actor_id)
        now_iso = datetime.now(timezone.utc).isoformat()
        with _state_lock(path):
            state = _read_state(path)
            state["dismissed_failure_at"] = now_iso
            _write_state(path, state)
        return {"ok": True, "dismissed_at": now_iso}

    def update_primary_channel_and_cap(
        self,
        partner_id: str,
        *,
        primary_channel: str | None = None,
        disturbance_cap: int | None = None,
        actor: CurrentUser | str | None = None,
    ) -> dict[str, Any]:
        from deeptutor.services.partners.manager import get_partner_manager

        mgr = get_partner_manager()
        instance = mgr.get_partner(partner_id)
        config = instance.config if instance is not None else mgr.load_config(partner_id)
        if config is None:
            raise KeyError(f"Partner '{partner_id}' not found")

        previous_primary = str(getattr(config, "primary_channel", "") or "").strip()
        if primary_channel is not None:
            cleaned = str(primary_channel).strip()
            if cleaned and cleaned not in SUPPORTED_COMPANION_CHANNELS:
                raise ValueError(
                    f"Unsupported companion primary channel: {cleaned!r} "
                    f"(expected one of {SUPPORTED_COMPANION_CHANNELS} or empty)"
                )
            if cleaned and not self._is_channel_bound(config, cleaned):
                raise ValueError(f"Channel '{cleaned}' must be bound before setting as primary")
            config.primary_channel = cleaned

        if disturbance_cap is not None:
            if not (1 <= int(disturbance_cap) <= 50):
                raise ValueError("disturbance_cap must be between 1 and 50")
            config.disturbance_cap = int(disturbance_cap)

        mgr.save_config(partner_id, config)

        if primary_channel is not None and config.primary_channel != previous_primary:
            record_companion_event(
                partner_id,
                "companion.im.primary_changed",
                actor_id=_resolve_actor_id(actor),
                payload={
                    "from_channel": previous_primary,
                    "to_channel": config.primary_channel,
                },
            )
        return self.get_channel_binding_summary(partner_id, actor=actor)

    async def unbind_channel(
        self,
        partner_id: str,
        channel: str,
        *,
        actor: CurrentUser | str | None = None,
    ) -> dict[str, Any]:
        from deeptutor.services.partners.channel_onboarding import save_channel_binding
        from deeptutor.services.partners.manager import get_partner_manager

        cleaned = str(channel or "").strip()
        if cleaned not in SUPPORTED_COMPANION_CHANNELS:
            raise ValueError(f"Unsupported companion channel: {cleaned!r}")

        mgr = get_partner_manager()
        instance = mgr.get_partner(partner_id)
        config = instance.config if instance is not None else mgr.load_config(partner_id)
        if config is None:
            raise KeyError(f"Partner '{partner_id}' not found")

        channels = dict(config.channels or {})
        channels.pop(cleaned, None)

        recipients = dict(getattr(config, "channel_recipients", None) or {})
        recipients.pop(cleaned, None)

        next_primary = str(getattr(config, "primary_channel", "") or "").strip()
        if next_primary == cleaned:
            next_primary = next(
                (
                    candidate
                    for candidate in SUPPORTED_COMPANION_CHANNELS
                    if candidate != cleaned and self._is_channel_bound(config, candidate)
                ),
                "",
            )

        updated = replace(
            config,
            channels=channels,
            channel_recipients=recipients,
            primary_channel=next_primary,
        )
        save_channel_binding(mgr, partner_id, config, updated, cleaned, sender_id=None)
        if instance is not None:
            try:
                await mgr.reload_channels(partner_id)
            except Exception:
                logger.warning(
                    "Channel reload after unbinding %s on %s failed",
                    cleaned,
                    partner_id,
                    exc_info=True,
                )

        record_companion_event(
            partner_id,
            "companion.im.unbound",
            actor_id=_resolve_actor_id(actor),
            payload={
                "channel": cleaned,
                "next_primary_channel": next_primary,
            },
        )
        summary = self.get_channel_binding_summary(partner_id, actor=actor)
        return {"ok": True, **summary}

    # ── Read & Reply Sync (F6 + F9) ───────────────────────────────

    def mark_companion_read(
        self,
        partner_id: str,
        actor_id: CurrentUser | str | None = None,
        *,
        source: str = "web",
        read_at: datetime | None = None,
        through: str | None = None,
    ) -> dict[str, Any]:
        cleaned_actor = resolve_companion_actor_id(partner_id, actor_id)
        now = read_at or datetime.now(timezone.utc)
        path = _state_path(partner_id, cleaned_actor)
        with _state_lock(path):
            state = _read_state(path)
            topic = _message_topic(state, through) if through else COMPANION_SESSION_KEY
            cleared_ids = _read_channel(state, topic, through)
            cleared_count = len(cleared_ids)
            state["last_read_at"] = now.isoformat()
            state["last_read_source"] = str(source or "web")
            _write_state(path, state)
            has_failure = self._has_unread_failure(state)

        if cleared_count > 0:
            record_companion_event(
                partner_id,
                "companion.proactive.read",
                actor_id=cleaned_actor,
                payload={
                    "source": str(source or "web"),
                    "cleared_count": cleared_count,
                    "message_ids": cleared_ids,
                },
                timestamp=now,
            )
        _unread_hub.publish(
            cleaned_actor,
            {
                "companion_id": partner_id,
                "unread_count": state["unread_count"],
                "last_proactive_at": state["last_proactive_at"],
                "has_delivery_failure": has_failure,
            },
            partner_id=partner_id,
        )
        return {
            "ok": True,
            "companion_id": partner_id,
            "unread_count": state["unread_count"],
            "cleared_count": cleared_count,
        }

    def on_user_reply(
        self,
        partner_id: str,
        actor_id: CurrentUser | str | None = None,
        *,
        source: str = "web",
        replied_at: datetime | None = None,
        topic: str = COMPANION_SESSION_KEY,
    ) -> dict[str, Any]:
        """Clear Web unread and record F9 replied telemetry for pending proactive messages."""
        cleaned_actor = resolve_companion_actor_id(partner_id, actor_id)
        now = replied_at or datetime.now(timezone.utc)
        path = _state_path(partner_id, cleaned_actor)

        replied_entries: list[tuple[str, float | None, bool]] = []
        with _state_lock(path):
            state = _read_state(path)
            cleared_ids = _read_channel(state, topic)
            cleared_count = len(cleared_ids)
            pending_ids = [
                mid
                for mid in state["pending_reply_message_ids"]
                if _message_topic(state, mid) == topic
            ]
            ts_map = {mid: state["pending_reply_timestamps"].pop(mid, None) for mid in pending_ids}
            state["pending_reply_message_ids"] = [
                mid for mid in state["pending_reply_message_ids"] if mid not in ts_map
            ]
            if cleared_count > 0 or pending_ids:
                state["last_read_at"] = now.isoformat()
                state["last_read_source"] = str(source or "web")
            _write_state(path, state)
            has_failure = self._has_unread_failure(state)

        for mid in pending_ids:
            sent_iso = ts_map.get(mid)
            latency_seconds: float | None = None
            within_24h = False
            if sent_iso:
                try:
                    sent_dt = datetime.fromisoformat(sent_iso)
                    if sent_dt.tzinfo is None:
                        sent_dt = sent_dt.replace(tzinfo=timezone.utc)
                    delta = (
                        now.astimezone(timezone.utc) - sent_dt.astimezone(timezone.utc)
                    ).total_seconds()
                    latency_seconds = max(0.0, round(delta, 2))
                    within_24h = latency_seconds <= 86400.0
                except ValueError:
                    latency_seconds = None
            replied_entries.append((mid, latency_seconds, within_24h))

        if cleared_count > 0:
            record_companion_event(
                partner_id,
                "companion.proactive.read",
                actor_id=cleaned_actor,
                payload={
                    "source": str(source or "web"),
                    "cleared_count": cleared_count,
                    "message_ids": cleared_ids,
                },
                timestamp=now,
            )

        for mid, latency_seconds, within_24h in replied_entries:
            record_companion_event(
                partner_id,
                "companion.proactive.replied",
                actor_id=cleaned_actor,
                payload={
                    "message_id": mid,
                    "source": str(source or "web"),
                    "latency_seconds": latency_seconds,
                    "within_24h": within_24h,
                },
                timestamp=now,
            )

        if cleared_count > 0:
            _unread_hub.publish(
                cleaned_actor,
                {
                    "companion_id": partner_id,
                    "unread_count": state["unread_count"],
                    "last_proactive_at": state["last_proactive_at"],
                    "has_delivery_failure": has_failure,
                },
                partner_id=partner_id,
            )

        return {
            "cleared_count": cleared_count,
            "replied_message_ids": [entry[0] for entry in replied_entries],
        }

    # ── Core Proactive Delivery (F5 + F6 + F9) ────────────────────

    @staticmethod
    def _is_stale_pending(record: dict[str, Any], now: datetime) -> bool:
        attempted = str(record.get("attempted_at") or "").strip()
        if not attempted:
            return True
        try:
            dt = datetime.fromisoformat(attempted)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (
                now.astimezone(timezone.utc) - dt.astimezone(timezone.utc)
            ).total_seconds() >= _STALE_PENDING_SECONDS
        except ValueError:
            return True

    def announce(
        self,
        companion_id: str,
        actor_id: str | None,
        content: str,
        msg_metadata: dict[str, Any],
        current_time: datetime,
        *,
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        """发布事务提交后再推送实时消息。"""
        from deeptutor.services.partners.manager import get_partner_manager

        instance = get_partner_manager().get_partner(companion_id)
        state_path = _state_path(companion_id, actor_id)
        mid = msg_metadata["message_id"]
        trigger_type = msg_metadata["trigger_type"]
        scheduled_job_id = msg_metadata.get("scheduled_job_id")
        now_iso = current_time.isoformat()
        record_companion_event(
            companion_id,
            "companion.proactive.generated",
            actor_id=actor_id,
            payload={
                "message_id": mid,
                "trigger_type": trigger_type,
                "scheduled_job_id": scheduled_job_id,
            },
            timestamp=current_time,
        )

        # Step 3: Push Web real-time frames (activity feed + SSE unread hub).
        if instance is not None:
            instance.activity_feed.publish(
                actor_id,
                {
                    "type": "proactive",
                    "content": content,
                    "message_id": mid,
                    "activity_id": mid,
                    "session_key": msg_metadata.get("topic", COMPANION_SESSION_KEY),
                    "channel": "companion_proactive",
                    "trigger_type": trigger_type,
                    "timestamp": now_iso,
                    "metadata": msg_metadata,
                    "attachments": attachments or [],
                    "external": True,
                },
            )

        self._publish_unread(state_path, actor_id, companion_id)

    @staticmethod
    def scheduled_owner(companion_id: str, user_id: str) -> tuple[CurrentUser, Any]:
        """每次都读取已保存的配置，避免其他进程更新后使用旧绑定。"""
        from deeptutor.multi_user.paths import user_context
        from deeptutor.services.companion.identities import CompanionError, require_companion_owner
        from deeptutor.services.partners.manager import get_partner_manager

        config = get_partner_manager().load_config(companion_id)
        actor = _owner_actor(companion_id, config) if config else None
        if actor is None or actor.id != user_id:
            raise PermissionError("Companion owner unavailable")
        with user_context(actor):
            try:
                require_companion_owner(actor, companion_id, config)
            except CompanionError as exc:
                raise PermissionError("Companion ownership changed") from exc
        return actor, config

    def get_proactive_count_today(
        self, companion_id: str, user_id: str, timezone_name: str | None, now: datetime
    ) -> int:
        actor, config = self.scheduled_owner(companion_id, user_id)
        day = _local_date_str(now, timezone_name, config=config)
        path = _state_path(companion_id, _resolve_actor_id(actor))
        with _state_lock(path):
            return _read_state(path, strict=True)["daily_proactive_counts"].get(day, 0)

    def notification_target(self, companion_id: str, config: Any) -> dict[str, str]:
        from deeptutor.services.partners.links import list_links

        channel = config.primary_channel
        if channel in SUPPORTED_COMPANION_CHANNELS and self._is_channel_bound(config, channel):
            recipient = self._resolve_channel_recipient(config, channel)
            for link in list_links(companion_id, config.owner_id):
                if (
                    recipient
                    and link.get("channel") == channel
                    and link.get("sender_id") == recipient
                    and link.get("linked_at")
                ):
                    return {
                        "channel": channel,
                        "recipient": recipient,
                        "linked_at": link["linked_at"],
                    }
        return {"channel": "", "recipient": "", "linked_at": ""}

    def publish(
        self,
        companion_id: str,
        user_id: str,
        mid: str,
        content: str,
        trigger_type: str,
        timezone_name: str,
        now: datetime,
        *,
        source_message_id: str | None = None,
        expected_workspace: str | None = None,
        counted: bool = True,
        attachments: list[dict[str, Any]] | None = None,
        topic: str = COMPANION_SESSION_KEY,
    ) -> tuple[str | None, dict[str, Any], dict[str, Any]] | None:
        """调用方持有 SQLite 写锁。状态文件先预留，历史落盘后才算发布。"""
        from deeptutor.services.partners.manager import get_partner_manager

        actor, config = self.scheduled_owner(companion_id, user_id)
        if expected_workspace is not None and expected_workspace != config.workspace_id:
            raise PermissionError("The publication workspace changed.")
        actor_id = _resolve_actor_id(actor)
        store = get_partner_manager().session_store(companion_id, actor=actor)
        path = _state_path(companion_id, actor_id)
        day = _local_date_str(now, timezone_name, config=config)
        with _state_lock(path):
            state = _read_state(path, strict=True)
            if source_message_id and not store.conversation_history(
                topic, from_message_id=source_message_id
            ):
                raise SourceUnavailable
            if mid in state["delivery_records"]:
                raise RuntimeError("Publication requires reconciliation")
            cap = int(config.disturbance_cap or DEFAULT_DISTURBANCE_CAP)
            if counted and state["daily_proactive_counts"].get(day, 0) >= cap:
                return None
            target = self.notification_target(companion_id, config)
            snapshot = {
                **target,
                "topic": topic,
                "workspace_id": config.workspace_id,
                "timezone": timezone_name,
                "web_at_ms": round(now.timestamp() * 1000),
            }
            delivery = {
                "target_channel": target["channel"] or "web",
                "status": "pending" if target["channel"] else "web_only",
                "attempted_at": now.isoformat(),
                "retry_count": 0,
                "delivered_at": None if target["channel"] else now.isoformat(),
                "managed_by": "outbox",
            }
            metadata = {
                "message_id": mid,
                "topic": topic,
                "web_at_ms": snapshot["web_at_ms"],
                "proactive": True,
                "trigger_type": trigger_type,
                "delivery": delivery,
            }
            _reserve(state, mid, now.isoformat(), day, counted)
            state["delivery_records"][mid] = {
                **delivery,
                "date_local": day,
                "counted": counted,
                "_outbox": snapshot,
            }
            _write_state(path, state)
            try:
                store.project_turn(
                    topic,
                    mid,
                    [
                        {
                            "role": "assistant",
                            "content": content,
                            "channel": "companion_proactive",
                            "metadata": metadata,
                            "attachments": attachments or [],
                        }
                    ],
                )
            except Exception:
                if not store.message_by_id(topic, mid):
                    _undo_reservation(state, mid, day, counted)
                    _write_state(path, state)
                    raise
            return actor_id, snapshot, metadata

    def recover_publication(
        self, companion_id: str, user_id: str, mid: str
    ) -> tuple[dict[str, Any], str] | None:
        """已写入 JSONL 就补回原发布信息，否则只退回本条预留。"""
        from deeptutor.services.partners.manager import get_partner_manager

        actor, _ = self.scheduled_owner(companion_id, user_id)
        store = get_partner_manager().session_store(companion_id, actor=actor)
        path = _state_path(companion_id, _resolve_actor_id(actor))
        with _state_lock(path):
            state = _read_state(path, strict=True)
            record = state["delivery_records"].get(mid)
            if not record or record.get("managed_by") != "outbox":
                return None
            saved = store.message_by_id(_message_topic(state, mid), mid)
            if saved:
                return record["_outbox"], saved["content"]
            _undo_reservation(state, mid, record["date_local"], record["counted"])
            _write_state(path, state)
            return None

    async def deliver_proactive_message(
        self,
        companion_id: str,
        content: str,
        *,
        actor: CurrentUser | str | None = None,
        trigger_type: str = "reminder",
        scheduled_job_id: str | None = None,
        scheduled_description: str | None = None,
        timezone_name: str | None = None,
        media: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        message_id: str | None = None,
        already_persisted: bool = False,
        bypass_cap: bool = False,
        now: datetime | None = None,
    ) -> ProactiveDeliveryResult:
        """Persist a proactive message to Web, update unread, and deliver to primary IM channel.

        Guarantees:
        - Idempotent by ``message_id`` for terminal deliveries (and returns
          ``in_progress`` for concurrent in-flight attempts, while recovering
          stale crashed reservations or failed pre-persistence attempts).
        - Never raises uncaught exceptions.
        - Enforces daily ``disturbance_cap`` per local calendar day (suppressed
          ``rate_limited`` messages are not persisted to Web).
        - Retains accepted messages and unread badges on Web even when IM
          delivery fails.
        """
        from deeptutor.services.partners.manager import get_partner_manager

        started_monotonic = time.monotonic()
        current_time = now or datetime.now(timezone.utc)
        now_iso = current_time.isoformat()
        # Set once the reservation is written and once the message is in
        # companion:main: a failure in between must release the reservation,
        # or a retry with the same message_id would find the record and
        # report web_only for a message that was never saved.
        reservation: tuple[Path, str, str, bool] | None = None
        persisted = False

        try:
            mgr = get_partner_manager()
            instance = mgr.get_partner(companion_id)
            config = instance.config if instance is not None else mgr.load_config(companion_id)
            if config is None:
                return ProactiveDeliveryResult(
                    ok=False,
                    status="failed_fallback_web",
                    channel="web",
                    im_delivered=False,
                    error_code="partner_not_found",
                    error_message=f"Companion '{companion_id}' not found",
                )

            # No actor means a scheduler-style call on the owner's behalf; the
            # state key must match what the owner's Web session reads.
            actor_id = resolve_companion_actor_id(companion_id, actor, config=config)
            resolved_actor: CurrentUser | None = actor if isinstance(actor, CurrentUser) else None
            if actor is None:
                resolved_actor = _owner_actor(companion_id, config)
            elif resolved_actor is None and actor_id:
                try:
                    from deeptutor.services.partners.interaction import actor_for_account

                    resolved_actor = actor_for_account(actor_id)
                except Exception:
                    resolved_actor = None

            state_path = _state_path(companion_id, actor_id)
            mid = str(message_id or "").strip() or f"pro_{uuid4().hex[:12]}"
            today_local = _local_date_str(current_time, timezone_name, config=config)
            cap = int(
                getattr(config, "disturbance_cap", DEFAULT_DISTURBANCE_CAP)
                or DEFAULT_DISTURBANCE_CAP
            )

            # A crashed worker may already have saved the message, so recovery
            # looks it up by message_id before deciding whether to write again.
            store = mgr.session_store(companion_id, actor=resolved_actor)
            # Set when a stale reservation already saved this message to Web.
            resumed: dict[str, Any] | None = None

            # Step 0 & 1: Idempotency check + daily disturbance cap check + atomic state reserve.
            with _state_lock(state_path):
                state = _read_state(state_path)
                existing_record = (state.get("delivery_records") or {}).get(mid)
                if isinstance(existing_record, dict):
                    if existing_record.get("managed_by") == "outbox":
                        return self._result_from_record(mid, existing_record)
                    existing_status = str(existing_record.get("status") or "")
                    if existing_status == "pending":
                        if not self._is_stale_pending(existing_record, current_time):
                            return ProactiveDeliveryResult(
                                ok=False,
                                status="in_progress",
                                message_id=mid,
                                channel=str(existing_record.get("target_channel") or "web"),
                                im_delivered=False,
                                error_code="delivery_in_progress",
                                error_message="Delivery for this message_id is currently in progress.",
                                retry_count=int(existing_record.get("retry_count", 0) or 0),
                            )
                        # Stale pending: the worker died mid-delivery. Keep a message
                        # it already saved (and the unread / cap slot it took);
                        # otherwise give its reservation back and start over.
                        if already_persisted or store.has_message_id(COMPANION_SESSION_KEY, mid):
                            resumed = existing_record
                        else:
                            _undo_reservation(
                                state,
                                mid,
                                str(existing_record.get("date_local") or ""),
                                existing_record.get("counted") is True,
                            )
                    else:
                        return self._result_from_record(mid, existing_record)

                today_count = int((state.get("daily_proactive_counts") or {}).get(today_local, 0))
                if resumed is None and not bypass_cap and today_count >= cap:
                    record_companion_event(
                        companion_id,
                        "companion.proactive.rate_limited",
                        actor_id=actor_id,
                        payload={
                            "cap": cap,
                            "today_count": today_count,
                            "date_local": today_local,
                            "trigger_type": trigger_type,
                        },
                        timestamp=current_time,
                    )
                    return ProactiveDeliveryResult(
                        ok=False,
                        status="rate_limited",
                        message_id=None,
                        channel="web",
                        im_delivered=False,
                        error_code="rate_limited",
                        error_message=f"Daily proactive cap reached ({today_count}/{cap} on {today_local})",
                    )

                primary_channel = str(getattr(config, "primary_channel", "") or "").strip()
                initial_target = (
                    primary_channel if primary_channel in SUPPORTED_COMPANION_CHANNELS else "web"
                )
                initial_delivery = {
                    "target_channel": initial_target,
                    "status": "pending",
                    "attempted_at": now_iso,
                    "delivered_at": None,
                    "error_code": None,
                    "error_message": None,
                    "retry_count": 0,
                }

                if resumed is None:
                    reserved_date, counted = today_local, not bypass_cap
                    _reserve(state, mid, now_iso, today_local, counted)
                else:
                    # Same message, already saved and counted: only resume delivery.
                    reserved_date = str(resumed.get("date_local") or "")
                    counted = resumed.get("counted") is True
                    already_persisted = True
                state["delivery_records"][mid] = {
                    **initial_delivery,
                    "date_local": reserved_date,
                    "counted": counted,
                }
                _write_state(state_path, state)
                reservation = (state_path, mid, reserved_date, counted)

            # Step 2: Persist into authoritative companion:main JSONL session (unless already persisted).
            msg_metadata: dict[str, Any] = {
                **(dict(metadata) if metadata else {}),
                "message_id": mid,
                "proactive": True,
                "trigger_type": trigger_type,
                "delivery": {
                    **initial_delivery,
                    "status": "pending" if initial_target != "web" else "web_only",
                },
            }
            if scheduled_job_id:
                msg_metadata["scheduled_job_id"] = scheduled_job_id
            if scheduled_description:
                msg_metadata["scheduled_description"] = scheduled_description

            if not already_persisted:
                store.append(
                    COMPANION_SESSION_KEY,
                    "assistant",
                    content,
                    channel="companion_proactive",
                    metadata=msg_metadata,
                )
            persisted = True

            self.announce(companion_id, actor_id, content, msg_metadata, current_time)

            # Step 4: Route to primary channel if configured; otherwise finish as web_only.
            if not primary_channel:
                final_delivery = {
                    "target_channel": "web",
                    "status": "web_only",
                    "attempted_at": now_iso,
                    "delivered_at": now_iso,
                    "error_code": None,
                    "error_message": None,
                    "retry_count": 0,
                }
                self._update_delivery_record(state_path, mid, final_delivery)
                duration_ms = int((time.monotonic() - started_monotonic) * 1000)
                record_companion_event(
                    companion_id,
                    "companion.proactive.delivered",
                    actor_id=actor_id,
                    payload={
                        "message_id": mid,
                        "channel": "web",
                        "retry_count": 0,
                        "duration_ms": duration_ms,
                    },
                    timestamp=datetime.now(timezone.utc),
                )
                return ProactiveDeliveryResult(
                    ok=True,
                    status="web_only",
                    message_id=mid,
                    channel="web",
                    im_delivered=False,
                    retry_count=0,
                )

            # Step 5: Strict delivery to primary IM channel with targeted retries.
            attempt_result = await self._send_strict_to_primary(
                companion_id=companion_id,
                actor=resolved_actor,
                config=config,
                instance=instance,
                primary_channel=primary_channel,
                content=content,
                media=list(media or []),
                message_id=mid,
                trigger_type=trigger_type,
            )

            finished_at = datetime.now(timezone.utc)
            duration_ms = int((time.monotonic() - started_monotonic) * 1000)

            if attempt_result["ok"]:
                final_delivery = {
                    "target_channel": primary_channel,
                    "status": "delivered",
                    "attempted_at": now_iso,
                    "delivered_at": finished_at.isoformat(),
                    "error_code": None,
                    "error_message": None,
                    "retry_count": attempt_result["retry_count"],
                }
                self._update_delivery_record(state_path, mid, final_delivery)
                if instance is not None:
                    instance.activity_feed.publish(
                        actor_id,
                        {
                            "type": "proactive_delivery_update",
                            "message_id": mid,
                            "session_key": COMPANION_SESSION_KEY,
                            "delivery": final_delivery,
                        },
                    )
                record_companion_event(
                    companion_id,
                    "companion.proactive.delivered",
                    actor_id=actor_id,
                    payload={
                        "message_id": mid,
                        "channel": primary_channel,
                        "retry_count": attempt_result["retry_count"],
                        "duration_ms": duration_ms,
                    },
                    timestamp=finished_at,
                )
                return ProactiveDeliveryResult(
                    ok=True,
                    status="delivered",
                    message_id=mid,
                    channel=primary_channel,
                    im_delivered=True,
                    retry_count=attempt_result["retry_count"],
                )

            # Fallback: preserve Web message & unread badge, record failure reason & notify Web.
            final_delivery = {
                "target_channel": primary_channel,
                "status": "failed",
                "attempted_at": now_iso,
                "delivered_at": None,
                "error_code": attempt_result["error_code"],
                "error_message": attempt_result["error_message"],
                "retry_count": attempt_result["retry_count"],
            }
            self._update_delivery_record(state_path, mid, final_delivery)
            if instance is not None:
                instance.activity_feed.publish(
                    actor_id,
                    {
                        "type": "proactive_delivery_update",
                        "message_id": mid,
                        "session_key": COMPANION_SESSION_KEY,
                        "delivery": final_delivery,
                    },
                )
            # Read the state again: the user may have opened the chat while the
            # IM send was in flight, and that read must not be undone here.
            self._publish_unread(state_path, actor_id, companion_id)
            record_companion_event(
                companion_id,
                "companion.proactive.delivery_failed",
                actor_id=actor_id,
                payload={
                    "message_id": mid,
                    "channel": primary_channel,
                    "error_code": attempt_result["error_code"],
                    "error_message": attempt_result["error_message"],
                    "retry_count": attempt_result["retry_count"],
                },
                timestamp=finished_at,
            )
            return ProactiveDeliveryResult(
                ok=True,
                status="failed_fallback_web",
                message_id=mid,
                channel=primary_channel,
                im_delivered=False,
                error_code=attempt_result["error_code"],
                error_message=attempt_result["error_message"],
                retry_count=attempt_result["retry_count"],
            )
        except Exception as exc:
            logger.exception("Unexpected error during proactive delivery for %s", companion_id)
            if reservation is not None and not persisted:
                _release_reservation(*reservation)
            elif reservation is not None:
                self._update_delivery_record(
                    reservation[0],
                    reservation[1],
                    {
                        "target_channel": "web",
                        "status": "failed",
                        "attempted_at": now_iso,
                        "delivered_at": None,
                        "error_code": "unexpected_delivery_error",
                        "error_message": str(exc) or type(exc).__name__,
                        "retry_count": 0,
                    },
                )
            return ProactiveDeliveryResult(
                ok=False,
                status="failed_fallback_web",
                message_id=message_id,
                channel="web",
                im_delivered=False,
                error_code="unexpected_delivery_error",
                error_message=str(exc) or type(exc).__name__,
            )

    @staticmethod
    def _result_from_record(message_id: str, record: dict[str, Any]) -> ProactiveDeliveryResult:
        raw_status = str(record.get("status") or "web_only")
        channel = str(record.get("target_channel") or "web")
        retry_count = int(record.get("retry_count", 0) or 0)
        if raw_status == "delivered":
            return ProactiveDeliveryResult(
                ok=True,
                status="delivered",
                message_id=message_id,
                channel=channel,
                im_delivered=True,
                retry_count=retry_count,
            )
        if raw_status == "failed":
            return ProactiveDeliveryResult(
                ok=True,
                status="failed_fallback_web",
                message_id=message_id,
                channel=channel,
                im_delivered=False,
                error_code=record.get("error_code"),
                error_message=record.get("error_message"),
                retry_count=retry_count,
            )
        if raw_status in {"pending", "sending", "retry", "unknown"}:
            return ProactiveDeliveryResult(
                ok=False,
                status="in_progress",
                message_id=message_id,
                channel=channel,
                im_delivered=False,
                error_code="delivery_in_progress",
                error_message="Delivery for this message_id is currently in progress.",
                retry_count=retry_count,
            )
        return ProactiveDeliveryResult(
            ok=True,
            status="web_only",
            message_id=message_id,
            channel=channel,
            im_delivered=False,
            retry_count=retry_count,
        )

    @staticmethod
    def _update_delivery_record(
        state_path: Path, message_id: str, delivery: dict[str, Any]
    ) -> None:
        with _state_lock(state_path):
            state = _read_state(state_path)
            state["delivery_records"][message_id] = dict(delivery)
            _write_state(state_path, state)

    async def send_once(self, row: dict[str, Any], parts: Any) -> dict[str, Any]:
        """定时通知每次领取只发送一次。发送前核对账户、工作区和绑定版本。"""
        from deeptutor.services.partners.manager import get_partner_manager

        pid = row["companion_id"]
        try:
            actor, config = self.scheduled_owner(pid, row["user_id"])
        except PermissionError:
            return {"ok": False, "error_code": "owner_unavailable"}
        target = self.notification_target(pid, config)
        if config.workspace_id != row["workspace_id"] or any(
            row[k] != v for k, v in target.items()
        ):
            return {"ok": False, "error_code": "target_changed"}
        return await self._send_strict_to_primary(
            companion_id=pid,
            actor=actor,
            config=config,
            instance=get_partner_manager().get_partner(pid),
            primary_channel=row["channel"],
            content=row["turn_content"],
            media=[],
            message_id=row["message_id"],
            trigger_type=row["trigger_type"],
            single_attempt=True,
            parts=parts,
        )

    def notify_result(self, row: dict[str, Any]) -> None:
        """将 Outbox 的结果同步到现有投递日志和实时界面，保留已读状态。"""
        from deeptutor.services.partners.manager import get_partner_manager

        pid, mid = row["companion_id"], row["message_id"]
        actor, _ = self.scheduled_owner(pid, row["user_id"])
        actor_id = _resolve_actor_id(actor)
        path = _state_path(pid, actor_id)
        status = row["im_status"]
        now = datetime.now(timezone.utc)
        with _state_lock(path):
            state = _read_state(path, strict=True)
            record = state["delivery_records"].get(mid)
            if not record or record.get("managed_by") != "outbox":
                return
            if record.get("attempt", 0) > row["im_attempts"]:
                return
            record.update(
                status=status,
                retry_count=max(0, row["im_attempts"] - 1),
                attempt=row["im_attempts"],
                error_code=row["error_code"] or None,
                delivered_at=now.isoformat() if status == "delivered" else None,
            )
            _write_state(path, state)
        instance = get_partner_manager().get_partner(pid)
        if instance is not None:
            instance.activity_feed.publish(
                actor_id,
                {
                    "type": "proactive_delivery_update",
                    "message_id": mid,
                    "session_key": _message_topic(state, mid),
                    "delivery": _visible_delivery(record),
                },
            )
        self._publish_unread(path, actor_id, pid)
        if status in {"failed", "delivered", "unknown"}:
            record_companion_event(
                pid,
                "companion.proactive.delivered"
                if status == "delivered"
                else "companion.proactive.delivery_failed",
                actor_id=actor_id,
                payload={
                    "message_id": mid,
                    "channel": row["channel"],
                    "error_code": row["error_code"],
                    "retry_count": record["retry_count"],
                },
                timestamp=now,
            )

    async def _send_strict_to_primary(
        self,
        *,
        companion_id: str,
        actor: CurrentUser | None,
        config: Any,
        instance: Any,
        primary_channel: str,
        content: str,
        media: list[str],
        message_id: str,
        trigger_type: str,
        single_attempt: bool = False,
        parts: Any = None,
    ) -> dict[str, Any]:
        from deeptutor.multi_user.paths import user_context
        from deeptutor.services.companion.identities import CompanionError, require_companion_owner

        if primary_channel not in SUPPORTED_COMPANION_CHANNELS or not self._is_channel_bound(
            config, primary_channel
        ):
            return {
                "ok": False,
                "error_code": "channel_not_configured",
                "error_message": f"Primary channel '{primary_channel}' is not configured or enabled.",
                "retry_count": 0,
            }

        recipient = self._resolve_channel_recipient(config, primary_channel)
        if not recipient:
            return {
                "ok": False,
                "error_code": "recipient_missing",
                "error_message": f"Recipient ID is missing for channel '{primary_channel}'.",
                "retry_count": 0,
            }

        channel_manager = (
            getattr(instance, "channel_manager", None) if instance is not None else None
        )
        live_channel = (
            channel_manager.channels.get(primary_channel)
            if channel_manager is not None and hasattr(channel_manager, "channels")
            else None
        )
        if live_channel is None:
            return {
                "ok": False,
                "error_code": "channel_not_running",
                "error_message": f"Channel '{primary_channel}' is not currently running for '{companion_id}'.",
                "retry_count": 0,
            }

        outbound = OutboundMessage(
            channel=primary_channel,
            chat_id=recipient,
            content=content,
            media=media,
            metadata={
                "_strict_delivery": True,
                "proactive": True,
                "companion_message_id": message_id,
                "trigger_type": trigger_type,
            },
        )

        if parts is not None:
            outbound.metadata["_outbox_parts"] = parts
        max_retries = 0 if single_attempt else len(self._retry_delays)
        last_code = "channel_send_failed"
        last_message = "Delivery failed"

        for attempt in range(max_retries + 1):
            # 收件人配置只选地址。重试期间账号可能已注销，私聊也可能已解绑。
            current = instance.config
            if (
                actor is None
                or linked_user_id(companion_id, primary_channel, recipient) != actor.id
            ):
                return {
                    "ok": False,
                    "error_code": "recipient_not_linked",
                    "error_message": "Use /link in a private chat to connect the owner's account.",
                    "retry_count": max(0, attempt - 1),
                }
            try:
                with user_context(actor):
                    require_companion_owner(actor, companion_id, current)
            except CompanionError:
                return {
                    "ok": False,
                    "error_code": "owner_unavailable",
                    "error_message": "The companion owner or workspace is unavailable.",
                    "retry_count": max(0, attempt - 1),
                }
            if (
                current.primary_channel != primary_channel
                or not self._is_channel_bound(current, primary_channel)
                or self._resolve_channel_recipient(current, primary_channel) != recipient
            ):
                return {
                    "ok": False,
                    "error_code": "channel_not_configured",
                    "error_message": "The primary channel or recipient changed before delivery.",
                    "retry_count": max(0, attempt - 1),
                }
            try:
                await live_channel.send(outbound)
                return {
                    "ok": True,
                    "error_code": None,
                    "error_message": None,
                    "retry_count": attempt,
                }
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error_code, error_message, retryable = _classify_delivery_exception(
                    primary_channel, exc
                )
                last_code = error_code
                last_message = error_message
                if not retryable or attempt >= max_retries:
                    return {
                        "ok": False,
                        "error_code": last_code,
                        "error_message": last_message,
                        "retryable": retryable,
                        "retry_count": attempt,
                    }
                delay = self._retry_delays[attempt]
                logger.warning(
                    "Proactive delivery to %s/%s failed (attempt %d/%d, code=%s), retrying in %.1fs",
                    companion_id,
                    primary_channel,
                    attempt + 1,
                    max_retries + 1,
                    error_code,
                    delay,
                )
                await asyncio.sleep(delay)

        return {
            "ok": False,
            "error_code": last_code,
            "error_message": last_message,
            "retry_count": max_retries,
        }


_service = CompanionDeliveryService()


def get_companion_delivery_service() -> CompanionDeliveryService:
    return _service


async def deliver_proactive_message(
    companion_id: str,
    content: str,
    *,
    actor: CurrentUser | str | None = None,
    trigger_type: str = "reminder",
    scheduled_job_id: str | None = None,
    scheduled_description: str | None = None,
    timezone_name: str | None = None,
    media: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    message_id: str | None = None,
    already_persisted: bool = False,
    bypass_cap: bool = False,
    now: datetime | None = None,
) -> ProactiveDeliveryResult:
    return await _service.deliver_proactive_message(
        companion_id,
        content,
        actor=actor,
        trigger_type=trigger_type,
        scheduled_job_id=scheduled_job_id,
        scheduled_description=scheduled_description,
        timezone_name=timezone_name,
        media=media,
        metadata=metadata,
        message_id=message_id,
        already_persisted=already_persisted,
        bypass_cap=bypass_cap,
        now=now,
    )


async def send_via_primary_channel(
    companion_id: str,
    msg: str,
    *,
    actor: CurrentUser | str | None = None,
    trigger_type: str = "reminder",
    scheduled_job_id: str | None = None,
    timezone_name: str | None = None,
    message_id: str | None = None,
    already_persisted: bool = True,
) -> ProactiveDeliveryResult:
    """Compatibility wrapper matching TDD_A §7.3 and TDD_B §5 delivery contracts."""
    return await _service.deliver_proactive_message(
        companion_id,
        msg,
        actor=actor,
        trigger_type=trigger_type,
        scheduled_job_id=scheduled_job_id,
        timezone_name=timezone_name,
        message_id=message_id,
        already_persisted=already_persisted,
    )


def get_channel_binding_summary(
    partner_id: str, *, actor: CurrentUser | str | None = None
) -> dict[str, Any]:
    return _service.get_channel_binding_summary(partner_id, actor=actor)


def mark_companion_read(
    partner_id: str, actor_id: CurrentUser | str | None = None, *, source: str = "web"
) -> dict[str, Any]:
    return _service.mark_companion_read(partner_id, actor_id, source=source)


def on_user_reply(
    partner_id: str,
    actor_id: CurrentUser | str | None = None,
    *,
    source: str = "web",
    topic: str = COMPANION_SESSION_KEY,
) -> dict[str, Any]:
    return _service.on_user_reply(partner_id, actor_id, source=source, topic=topic)


def resolve_user_companion_id(*, actor: CurrentUser | None = None) -> str | None:
    """只返回当前账号已登记的私人学伴。"""
    from deeptutor.services.companion.identities import CompanionError, get_companion

    if actor is None:
        return None
    try:
        companion = get_companion(actor)
    except CompanionError:
        return None
    return companion.partner_id if companion else None


__all__ = [
    "COMPANION_SESSION_KEY",
    "DEFAULT_DISTURBANCE_CAP",
    "SUPPORTED_COMPANION_CHANNELS",
    "CompanionDeliveryService",
    "CompanionUnreadHub",
    "ProactiveDeliveryResult",
    "deliver_proactive_message",
    "get_channel_binding_summary",
    "get_companion_delivery_service",
    "get_companion_unread_hub",
    "mark_companion_read",
    "on_user_reply",
    "resolve_companion_actor_id",
    "resolve_user_companion_id",
    "send_via_primary_channel",
]

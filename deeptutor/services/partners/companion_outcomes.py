"""Factual outcome ledger for Companion proactive deliveries (Action -> Memory).

Records objective delivery and delayed response facts across an observation
window without hardcoding user-intent guesses or suppression rules. Downstream
Agent turns interpret these observations alongside live conversation context.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone, tzinfo
from html import escape
import json
import logging
from pathlib import Path
from statistics import median
import sys
from threading import Lock
from typing import Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from deeptutor.multi_user.models import CurrentUser
from deeptutor.partners.config.paths import get_partner_dir, get_partner_user_dir

logger = logging.getLogger(__name__)

ObservedOutcomeState = Literal[
    "replied",
    "skipped",
    "read_unreplied",
    "pending",
    "no_response",
]

_MAX_OUTCOME_RECORDS = 200
_DEFAULT_RESPONSE_WINDOW_HOURS = 24
_DEFAULT_SUMMARY_DAYS = 14
_TERMINAL_STATUSES = {"delivered", "web_only", "failed_fallback_web", "rate_limited"}
_ledger_thread_lock = Lock()


def _to_utc(value: datetime | str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    parsed = (
        datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if isinstance(value, str)
        else value
    )
    return (
        parsed.replace(tzinfo=timezone.utc)
        if parsed.tzinfo is None
        else parsed.astimezone(timezone.utc)
    )


def _resolve_zone(timezone_name: str | None) -> tuple[tzinfo, str]:
    name = str(timezone_name or "").strip()
    if name:
        try:
            return ZoneInfo(name), name
        except Exception:  # noqa: BLE001
            logger.debug("Unknown timezone %r; falling back to UTC", name)
    return timezone.utc, "UTC"


def _topic(value: str | None) -> str | None:
    """Keep the full routing key. None denotes an omitted filter, not a blank topic."""
    return None if value is None else " ".join(str(value).split())


def _clean_token(value: str | None, default: str = "") -> str:
    return " ".join(str(value or "").split())[:64] or default


def _opt_str(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _opt_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _memory_refs(values: Collection[str]) -> tuple[str, ...]:
    if isinstance(values, str):
        values = (values,)
    return tuple(r.strip() for r in values if isinstance(r, str) and r.strip())


# Each timestamp and its dependent fields form one observation, including in snapshots.
_FOLLOW_UP_FIELDS = {
    "read_at": {"read_source": _opt_str, "read_latency_s": _opt_int},
    "replied_at": {
        "reply_source": _opt_str,
        "reply_latency_s": _opt_int,
        "reply_local_hour": _opt_int,
    },
    "skipped_at": {"skip_reason": _opt_str},
    "station_activity_at": {"station_activity_kind": _opt_str},
}


@dataclass(frozen=True, slots=True)
class ProactiveOutcomeRecord:
    """Factual record of one proactive companion message and observed follow-up."""

    message_id: str
    sent_at: str
    event_id: str | None = None
    topic: str = "main"
    trigger_type: str = "custom"
    agreement_id: str | None = None
    grant_id: str | None = None
    memory_refs: tuple[str, ...] = ()
    channel: str = "web"
    im_delivered: bool = False
    delivery_status: str = "delivered"
    timezone: str = "UTC"
    sent_local_hour: int = 0
    sent_local_weekday: int = 0
    read_at: str | None = None
    read_source: str | None = None
    read_latency_s: int | None = None
    replied_at: str | None = None
    reply_source: str | None = None
    reply_latency_s: int | None = None
    reply_local_hour: int | None = None
    skipped_at: str | None = None
    skip_reason: str | None = None
    station_activity_at: str | None = None
    station_activity_kind: str | None = None

    def _as_of(self, now: datetime) -> ProactiveOutcomeRecord:
        """Hide future facts and their associated metadata in a historical snapshot."""
        hidden = {}
        for key, fields in _FOLLOW_UP_FIELDS.items():
            stamp = getattr(self, key)
            if stamp and _to_utc(stamp) > now:
                hidden.update(dict.fromkeys((key, *fields)))
        return replace(self, **hidden) if hidden else self

    def observed_state(
        self,
        *,
        now: datetime | str | None = None,
        response_window_hours: int = _DEFAULT_RESPONSE_WINDOW_HOURS,
    ) -> ObservedOutcomeState:
        """Compute current factual outcome state relative to *now*."""
        now_dt = _to_utc(now)
        if self.replied_at and _to_utc(self.replied_at) <= now_dt:
            return "replied"
        if self.skipped_at and _to_utc(self.skipped_at) <= now_dt:
            return "skipped"
        if self.read_at and _to_utc(self.read_at) <= now_dt:
            return "read_unreplied"
        elapsed = (now_dt - _to_utc(self.sent_at)).total_seconds()
        return "no_response" if elapsed >= max(1, int(response_window_hours)) * 3600 else "pending"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["memory_refs"] = list(self.memory_refs)
        return payload

    @classmethod
    def from_dict(cls, raw: Any) -> ProactiveOutcomeRecord | None:
        if not isinstance(raw, dict):
            return None
        message_id, sent_at = _opt_str(raw.get("message_id")), _opt_str(raw.get("sent_at"))
        refs = raw.get("memory_refs", ())
        if not message_id or not sent_at or not isinstance(refs, (list, tuple)):
            return None
        facts: dict[str, Any] = {}
        try:
            sent_dt = _to_utc(sent_at)
            for key, fields in _FOLLOW_UP_FIELDS.items():
                if stamp := _opt_str(raw.get(key)):
                    dt = _to_utc(stamp)
                    if dt < sent_dt:
                        return None
                    facts[key] = dt.isoformat()
                    for field, parse in fields.items():
                        facts[field] = parse(raw.get(field))
        except (ValueError, OverflowError):
            return None
        return cls(
            message_id=message_id,
            sent_at=sent_dt.isoformat(),
            event_id=_opt_str(raw.get("event_id")),
            agreement_id=_opt_str(raw.get("agreement_id")),
            grant_id=_opt_str(raw.get("grant_id")),
            topic=_topic(raw.get("topic")) or "main",
            trigger_type=_clean_token(raw.get("trigger_type"), "custom"),
            memory_refs=_memory_refs(refs),
            channel=_clean_token(raw.get("channel"), "web"),
            im_delivered=raw.get("im_delivered") is True,
            delivery_status=_clean_token(raw.get("delivery_status"), "delivered"),
            timezone=_clean_token(raw.get("timezone"), "UTC"),
            sent_local_hour=max(0, min(23, _opt_int(raw.get("sent_local_hour")) or 0)),
            sent_local_weekday=max(0, min(6, _opt_int(raw.get("sent_local_weekday")) or 0)),
            **facts,
        )


@dataclass(frozen=True, slots=True)
class OutcomeObservationSummary:
    """Objective summary counts and distributions over a recent window."""

    as_of: datetime
    window_days: int
    response_window_hours: int
    total_sent: int
    replied_count: int
    replied_within_window_count: int
    read_unreplied_count: int
    skipped_count: int
    no_response_count: int
    pending_count: int
    station_activity_count: int
    consecutive_unreplied: int
    median_reply_latency_s: int | None
    reply_hours_histogram: dict[int, int]
    reply_sources: dict[str, int]
    recent_items: tuple[ProactiveOutcomeRecord, ...]


@contextmanager
def _ledger_lock(path: Path) -> Iterator[None]:
    """Serialize read-modify-write across threads and worker processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _ledger_thread_lock:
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


def _ledger_path(partner_id: str, actor: CurrentUser | str | None, config: Any | None) -> Path:
    from deeptutor.services.partners.companion_delivery import resolve_companion_actor_id

    actor_id = resolve_companion_actor_id(partner_id, actor, config=config)
    return (
        get_partner_user_dir(partner_id, actor_id) / "companion_outcomes.json"
        if actor_id
        else get_partner_dir(partner_id) / "companion_outcomes.json"
    )


def _read_records(path: Path) -> list[ProactiveOutcomeRecord]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("Corrupt companion outcomes at %s; resetting", path)
        return []
    items = raw.get("records") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        logger.warning("Invalid companion outcomes schema at %s; resetting", path)
        return []
    records: list[ProactiveOutcomeRecord] = []
    seen: set[str] = set()
    for item in items:
        rec = ProactiveOutcomeRecord.from_dict(item)
        if rec is not None and rec.message_id not in seen:
            seen.add(rec.message_id)
            records.append(rec)
    # Stable sorting preserves publication order for equal timestamps.
    records.sort(key=lambda r: r.sent_at)
    return records


def _write_records(path: Path, records: list[ProactiveOutcomeRecord], max_records: int) -> None:
    ordered = sorted(records, key=lambda r: r.sent_at)[-max_records:]
    payload = {"version": 1, "records": [r.to_dict() for r in ordered]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class CompanionOutcomeLedger:
    """Synchronous ledger. Async callers should offload I/O outside delivery locks."""

    def __init__(self, *, max_records: int = _MAX_OUTCOME_RECORDS) -> None:
        self._max_records = max(1, int(max_records))

    def _mutate(
        self, partner_id: str, actor: CurrentUser | str | None, config: Any | None, updater: Any
    ) -> Any:
        path = _ledger_path(partner_id, actor, config)
        with _ledger_lock(path):
            records = _read_records(path)
            updated, result = updater(records)
            if updated:
                _write_records(path, records, self._max_records)
            return result

    def _apply_updates(
        self,
        partner_id: str,
        actor: CurrentUser | str | None,
        config: Any | None,
        transform: Callable[[ProactiveOutcomeRecord], ProactiveOutcomeRecord | None],
        *,
        latest_only: bool = False,
    ) -> int:
        def _apply(records: list[ProactiveOutcomeRecord]) -> tuple[bool, int]:
            count = 0
            for idx in range(len(records) - 1, -1, -1):
                rec = records[idx]
                updated = transform(rec)
                if updated is not None and updated != rec:
                    records[idx] = updated
                    count += 1
                # An unchanged match still stops latest-only attribution.
                if latest_only and updated is not None:
                    break
            return count > 0, count

        return self._mutate(partner_id, actor, config, _apply)

    def record_sent(
        self,
        partner_id: str,
        message_id: str,
        *,
        actor: CurrentUser | str | None = None,
        event_id: str | None = None,
        topic: str | None = None,
        trigger_type: str | None = None,
        agreement_id: str | None = None,
        grant_id: str | None = None,
        memory_refs: Collection[str] = (),
        channel: str | None = None,
        im_delivered: bool | None = None,
        delivery_status: str | None = None,
        sent_at: datetime | str | None = None,
        timezone_name: str | None = None,
        config: Any | None = None,
    ) -> ProactiveOutcomeRecord:
        mid = str(message_id or "").strip()
        if not mid:
            raise ValueError("message_id is required")
        sent_dt = _to_utc(sent_at)

        def _apply(records: list[ProactiveOutcomeRecord]) -> tuple[bool, ProactiveOutcomeRecord]:
            idx = next((i for i, r in enumerate(records) if r.message_id == mid), None)
            if idx is None:
                tz, tz_name = _resolve_zone(timezone_name)
                local_sent = sent_dt.astimezone(tz)
                base = ProactiveOutcomeRecord(
                    message_id=mid,
                    sent_at=sent_dt.isoformat(),
                    timezone=tz_name,
                    sent_local_hour=local_sent.hour,
                    sent_local_weekday=local_sent.weekday(),
                )
            else:
                base = records[idx]

            status = _clean_token(delivery_status, base.delivery_status)
            target = _clean_token(channel, base.channel)
            if idx is not None and (
                (base.delivery_status in _TERMINAL_STATUSES and status not in _TERMINAL_STATUSES)
                or (
                    base.im_delivered
                    and base.delivery_status == "delivered"
                    and status != "delivered"
                )
            ):
                # A stale receipt cannot change the channel of a completed delivery either.
                status, target = base.delivery_status, base.channel
            merged = replace(
                base,
                event_id=base.event_id or _opt_str(event_id),
                topic=_topic(topic) or base.topic,
                trigger_type=_clean_token(trigger_type, base.trigger_type),
                agreement_id=base.agreement_id or _opt_str(agreement_id),
                grant_id=base.grant_id or _opt_str(grant_id),
                memory_refs=base.memory_refs or _memory_refs(memory_refs),
                channel=target,
                im_delivered=base.im_delivered or bool(im_delivered),
                delivery_status=status,
            )
            if idx is None:
                records.append(merged)
            else:
                records[idx] = merged
            return idx is None or merged != base, merged

        return self._mutate(partner_id, actor, config, _apply)

    def record_read(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
        message_ids: Collection[str] | None = None,
        topic: str | None = None,
        source: str = "web",
        read_at: datetime | str | None = None,
        config: Any | None = None,
    ) -> int:
        wanted = (
            {str(x).strip() for x in message_ids if str(x or "").strip()}
            if message_ids is not None
            else None
        )
        if wanted is not None and not wanted:
            return 0
        topic = _topic(topic)
        read_dt, src = _to_utc(read_at), _clean_token(source, "web")

        def _transform(rec: ProactiveOutcomeRecord) -> ProactiveOutcomeRecord | None:
            if rec.read_at is not None:
                return None
            if wanted is not None and rec.message_id not in wanted:
                return None
            if wanted is None and topic is not None and rec.topic != topic:
                return None
            delta_s = (read_dt - _to_utc(rec.sent_at)).total_seconds()
            if delta_s < 0:
                return None
            return replace(
                rec, read_at=read_dt.isoformat(), read_source=src, read_latency_s=int(delta_s)
            )

        return self._apply_updates(partner_id, actor, config, _transform)

    def record_reply(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
        message_id: str | None = None,
        topic: str | None = None,
        source: str = "web",
        replied_at: datetime | str | None = None,
        timezone_name: str | None = None,
        response_window_hours: int = _DEFAULT_RESPONSE_WINDOW_HOURS,
        config: Any | None = None,
    ) -> int:
        """Attribute a reply to an explicit ID or the latest eligible topic message.

        An already-replied topic message blocks attribution to older messages.
        """
        mid, topic = _opt_str(message_id), _topic(topic)
        if (message_id is not None and not mid) or (mid is None and not topic):
            return 0
        reply_dt, src = _to_utc(replied_at), _clean_token(source, "web")
        window_s = max(1, int(response_window_hours)) * 3600

        def _transform(rec: ProactiveOutcomeRecord) -> ProactiveOutcomeRecord | None:
            delta_s = (reply_dt - _to_utc(rec.sent_at)).total_seconds()
            if delta_s < 0:
                return None
            if mid is not None:
                if rec.message_id != mid:
                    return None
            elif rec.skipped_at is not None or rec.topic != topic or delta_s > window_s:
                return None
            if rec.replied_at is not None:
                return rec
            tz, _ = _resolve_zone(timezone_name or rec.timezone)
            return replace(
                rec,
                replied_at=reply_dt.isoformat(),
                reply_source=src,
                reply_latency_s=int(delta_s),
                reply_local_hour=reply_dt.astimezone(tz).hour,
            )

        return self._apply_updates(partner_id, actor, config, _transform, latest_only=True)

    def record_skipped(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
        message_id: str | None = None,
        event_id: str | None = None,
        agreement_id: str | None = None,
        skipped_at: datetime | str | None = None,
        skip_reason: str = "skip_once",
        config: Any | None = None,
    ) -> int:
        mid, eid, aid = _opt_str(message_id), _opt_str(event_id), _opt_str(agreement_id)
        if not (mid or eid):
            return 0
        skip_dt, reason = _to_utc(skipped_at), _clean_token(skip_reason, "skip_once")

        def _transform(rec: ProactiveOutcomeRecord) -> ProactiveOutcomeRecord | None:
            if (mid and rec.message_id != mid) or (eid and rec.event_id != eid):
                return None
            if aid and rec.agreement_id != aid:
                return None
            if rec.skipped_at or _to_utc(rec.sent_at) > skip_dt:
                return None
            return replace(rec, skipped_at=skip_dt.isoformat(), skip_reason=reason)

        return self._apply_updates(partner_id, actor, config, _transform)

    def record_station_activity(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
        activity_kind: str = "practice",
        topic: str | None = None,
        activity_at: datetime | str | None = None,
        window_hours: int = _DEFAULT_RESPONSE_WINDOW_HOURS,
        config: Any | None = None,
    ) -> int:
        topic = _topic(topic)
        act_dt, kind = _to_utc(activity_at), _clean_token(activity_kind, "practice")
        window_s = max(1, int(window_hours)) * 3600

        def _transform(rec: ProactiveOutcomeRecord) -> ProactiveOutcomeRecord | None:
            if rec.station_activity_at is not None or (topic is not None and rec.topic != topic):
                return None
            delta_s = (act_dt - _to_utc(rec.sent_at)).total_seconds()
            if delta_s < 0 or delta_s > window_s:
                return None
            return replace(rec, station_activity_at=act_dt.isoformat(), station_activity_kind=kind)

        return self._apply_updates(partner_id, actor, config, _transform)

    def list_records(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
        topic: str | None = None,
        agreement_id: str | None = None,
        grant_id: str | None = None,
        since: datetime | str | None = None,
        limit: int = 50,
        config: Any | None = None,
    ) -> list[ProactiveOutcomeRecord]:
        path = _ledger_path(partner_id, actor, config)
        with _ledger_lock(path):
            records = _read_records(path)
        topic = _topic(topic)
        since_dt = _to_utc(since) if since is not None else None
        filtered = [
            r
            for r in records
            if (topic is None or r.topic == topic)
            and (agreement_id is None or r.agreement_id == agreement_id)
            and (grant_id is None or r.grant_id == grant_id)
            and (since_dt is None or _to_utc(r.sent_at) >= since_dt)
        ]
        return filtered[-limit:] if limit > 0 else filtered

    def summarize(
        self,
        partner_id: str,
        *,
        actor: CurrentUser | str | None = None,
        topic: str | None = None,
        window_days: int = _DEFAULT_SUMMARY_DAYS,
        response_window_hours: int = _DEFAULT_RESPONSE_WINDOW_HOURS,
        recent_limit: int = 5,
        now: datetime | str | None = None,
        config: Any | None = None,
    ) -> OutcomeObservationSummary:
        now_dt, days, win_h = (
            _to_utc(now),
            max(1, int(window_days)),
            max(1, int(response_window_hours)),
        )
        cutoff = now_dt - timedelta(days=days)
        scoped = [
            r._as_of(now_dt)
            for r in self.list_records(partner_id, actor=actor, topic=topic, limit=0, config=config)
            if cutoff <= _to_utc(r.sent_at) <= now_dt
        ]
        counts: Counter[str] = Counter()
        activities = set()
        within_win, consecutive = 0, 0
        latencies = []
        hours: Counter[int] = Counter()
        sources: Counter[str] = Counter()
        for rec in scoped:
            state = rec.observed_state(now=now_dt, response_window_hours=win_h)
            counts[state] += 1
            if rec.station_activity_at:
                activities.add((rec.station_activity_at, rec.station_activity_kind))
            if rec.replied_at:
                consecutive = 0
                delta_s = (_to_utc(rec.replied_at) - _to_utc(rec.sent_at)).total_seconds()
                within_win += int(0 <= delta_s <= win_h * 3600)
                latencies.append(int(delta_s))
                if rec.reply_local_hour is not None:
                    hours[rec.reply_local_hour] += 1
                if rec.reply_source:
                    sources[rec.reply_source] += 1
            elif state != "pending":
                consecutive += 1

        recent = tuple(reversed(scoped[-recent_limit:])) if recent_limit > 0 else ()
        return OutcomeObservationSummary(
            as_of=now_dt,
            window_days=days,
            response_window_hours=win_h,
            total_sent=len(scoped),
            replied_count=counts["replied"],
            replied_within_window_count=within_win,
            read_unreplied_count=counts["read_unreplied"],
            skipped_count=counts["skipped"],
            no_response_count=counts["no_response"],
            pending_count=counts["pending"],
            station_activity_count=len(activities),
            consecutive_unreplied=consecutive,
            median_reply_latency_s=int(round(median(latencies))) if latencies else None,
            reply_hours_histogram={h: hours[h] for h in sorted(hours)},
            reply_sources={k: sources[k] for k in sorted(sources)},
            recent_items=recent,
        )


_COPY = {
    "zh": {
        "intro": "近期主动触达的送达与回应记录。连续未回复未必代表用户拒绝。",
        "totals": "- 近{days}天共发送 {total} 次：已回复 {rep}（{win}h内 {rep_w}）、已读未回 {read}、明确跳过 {skip}、超{win}h未回 {no_res}、观察中 {pend}、期间观察到的站内学习活动去重后共 {act} 次。",
        "streak": "- 最近连续未回复条数（不含观察中）：{streak}。",
        "latency": "- 历史回复中位延迟：约 {mins} 分钟。",
        "hours": "- 历史回复本地时段：{hours}（来源：{sources}）。",
    },
    "en": {
        "intro": "Delivery and follow-up observations only. Consecutive unreplied messages do not necessarily indicate rejection.",
        "totals": "- Last {days}d sent {total}: replied {rep} ({rep_w} within {win}h), read_unreplied {read}, skipped {skip}, no_response after {win}h {no_res}, pending {pend}, distinct in-app learning activities observed {act}.",
        "streak": "- Latest consecutive settled unreplied count: {streak}.",
        "latency": "- Median reply latency: ~{mins} min.",
        "hours": "- Local reply hours: {hours} (sources: {sources}).",
    },
}


def _prompt_text(value: str | None) -> str:
    """Escape untrusted fields and keep each observation on a single line."""
    printable = "".join(c if c.isprintable() else " " for c in (value or ""))
    return escape(" ".join(printable.split()), quote=False)


def format_outcome_observations(
    summary: OutcomeObservationSummary, *, language: str = "zh", now: datetime | str | None = None
) -> str:
    """Format an objective, non-prescriptive ``<proactive_outcomes>`` block."""
    if summary.total_sent == 0:
        return ""
    now_dt = summary.as_of if now is None else _to_utc(now)
    copy = _COPY["zh" if str(language or "").lower().startswith("zh") else "en"]
    hours_text = ", ".join(f"{h:02d}:00({n})" for h, n in summary.reply_hours_histogram.items())
    sources_text = (
        ", ".join(f"{_prompt_text(k)}:{v}" for k, v in summary.reply_sources.items()) or "-"
    )
    lines = [
        "<proactive_outcomes>",
        copy["intro"],
        copy["totals"].format(
            days=summary.window_days,
            total=summary.total_sent,
            rep=summary.replied_count,
            rep_w=summary.replied_within_window_count,
            win=summary.response_window_hours,
            read=summary.read_unreplied_count,
            skip=summary.skipped_count,
            no_res=summary.no_response_count,
            pend=summary.pending_count,
            act=summary.station_activity_count,
        ),
        copy["streak"].format(streak=summary.consecutive_unreplied),
    ]
    if summary.median_reply_latency_s is not None:
        lines.append(copy["latency"].format(mins=max(1, summary.median_reply_latency_s // 60)))
    if hours_text:
        lines.append(copy["hours"].format(hours=hours_text, sources=sources_text))
    for item in summary.recent_items:
        rec = item._as_of(now_dt)
        tz, _ = _resolve_zone(rec.timezone)
        stamp = _to_utc(rec.sent_at).astimezone(tz).strftime("%m-%d %H:%M")
        detail = rec.observed_state(now=now_dt, response_window_hours=summary.response_window_hours)
        if rec.reply_latency_s is not None:
            detail += f" ({max(1, rec.reply_latency_s // 60)}m/{_prompt_text(rec.reply_source)})"
        elif rec.skip_reason:
            detail += f" ({_prompt_text(rec.skip_reason)})"
        if rec.station_activity_kind:
            detail += f" +activity:{_prompt_text(rec.station_activity_kind)}"
        route = _prompt_text(rec.channel)
        if rec.channel != "web" and not rec.im_delivered:
            status = (
                "im_delivered=false" if rec.delivery_status == "delivered" else rec.delivery_status
            )
            route += f" ({_prompt_text(status)})"
        lines.append(
            f"  - [{stamp} {_prompt_text(rec.topic)}/{_prompt_text(rec.trigger_type)} via {route}] -> {detail}"
        )
    lines.append("</proactive_outcomes>")
    return "\n".join(lines)


_default_ledger: CompanionOutcomeLedger | None = None


def get_companion_outcome_ledger() -> CompanionOutcomeLedger:
    global _default_ledger
    if _default_ledger is None:
        _default_ledger = CompanionOutcomeLedger()
    return _default_ledger


__all__ = [
    "CompanionOutcomeLedger",
    "ObservedOutcomeState",
    "OutcomeObservationSummary",
    "ProactiveOutcomeRecord",
    "format_outcome_observations",
    "get_companion_outcome_ledger",
]

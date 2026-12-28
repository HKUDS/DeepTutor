"""Parse RFC 5545 iCalendar (.ics) text into DeepTutor calendar events.

Supports single and recurring ``VEVENT``s, ``EXDATE`` lists, ``RECURRENCE-ID``
overrides (in any order, plus cancelled or standalone instances), ``VALARM``
display/relative reminders, ``VTIMEZONE`` offset fallbacks, and common Windows
time-zone names emitted by Outlook and Exchange.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import re
from zoneinfo import ZoneInfo

from .models import MAX_REMINDER, MAX_REMINDERS, MIN_REMINDER
from .recurrence import (
    Timing,
    format_instant,
    from_wall,
    normalize_rule,
    parse_rule,
    zone,
)

MAX_ICS_BYTES = 5 * 1024 * 1024
DEFAULT_POINT_DURATION = timedelta(minutes=30)

_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_DATETIME_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)$")
_DURATION_RE = re.compile(
    r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$"
)
_OFFSET_RE = re.compile(r"^([+-])(\d{2})(\d{2})(?:(\d{2}))?$")

# Common non-IANA TZIDs seen in Outlook, Exchange, and legacy iCalendar feeds.
_WINDOWS_TZIDS: dict[str, str] = {
    "AUS Eastern Standard Time": "Australia/Sydney",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "Central Standard Time": "America/Chicago",
    "China Standard Time": "Asia/Shanghai",
    "E. Australia Standard Time": "Australia/Brisbane",
    "E. Europe Standard Time": "Europe/Chisinau",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Eastern Standard Time": "America/New_York",
    "Etc/GMT": "UTC",
    "Etc/UTC": "UTC",
    "FLE Standard Time": "Europe/Kyiv",
    "GMT": "UTC",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "GTB Standard Time": "Europe/Bucharest",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "India Standard Time": "Asia/Kolkata",
    "Israel Standard Time": "Asia/Jerusalem",
    "Korea Standard Time": "Asia/Seoul",
    "Mountain Standard Time": "America/Denver",
    "New Zealand Standard Time": "Pacific/Auckland",
    "Pacific Standard Time": "America/Los_Angeles",
    "Romance Standard Time": "Europe/Paris",
    "Russian Standard Time": "Europe/Moscow",
    "SE Asia Standard Time": "Asia/Bangkok",
    "Singapore Standard Time": "Asia/Singapore",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Turkey Standard Time": "Europe/Istanbul",
    "US Eastern Standard Time": "America/Indiana/Indianapolis",
    "US Mountain Standard Time": "America/Phoenix",
    "UTC": "UTC",
    "W. Europe Standard Time": "Europe/Berlin",
}


@dataclass
class ParsedEvent:
    """One normalised master or override event extracted from a VCALENDAR."""

    uid: str
    title: str
    notes: str
    location: str
    all_day: bool
    start: str
    end: str
    tzid: str
    rrule: str | None = None
    exdates: list[str] = field(default_factory=list)
    reminders: list[int] = field(default_factory=list)
    recurrence_id: str | None = None
    cancelled: bool = False


@dataclass
class ParsedCalendar:
    """Normalised VCALENDAR contents grouped into series masters and overrides."""

    name: str | None
    masters: list[ParsedEvent]
    overrides: dict[str, list[ParsedEvent]]
    skipped: int = 0


@dataclass
class _Prop:
    name: str
    params: dict[str, str]
    value: str


def parse_calendar(text: str, *, default_tzid: str = "UTC") -> ParsedCalendar:
    """Parse RFC 5545 ``text`` into normalised masters and per-UID overrides.

    Args:
        text: Raw ``.ics`` document text.
        default_tzid: Fallback IANA zone for floating timestamps when the
            calendar does not declare ``X-WR-TIMEZONE``.

    Raises:
        ValueError: When ``text`` exceeds :data:`MAX_ICS_BYTES`, ``default_tzid``
            is invalid, or no complete ``VCALENDAR`` block is present.
    """
    zone(default_tzid)
    if len(text.encode("utf-8")) > MAX_ICS_BYTES:
        raise ValueError("iCalendar content exceeds the 5 MB limit.")

    lines = _unfold(text)
    if not _has_vcalendar(lines):
        raise ValueError("Invalid iCalendar file.")

    vtz_offsets = _extract_vtimezone_offsets(lines)
    cal_name: str | None = None
    cal_tzid = default_tzid
    raw_vevents: list[tuple[list[_Prop], list[list[_Prop]]]] = []

    stack: list[str] = []
    vevent_props: list[_Prop] = []
    valarms: list[list[_Prop]] = []
    current_alarm: list[_Prop] = []

    for line in lines:
        prop = _parse_line(line)
        if prop is None:
            continue
        if prop.name == "BEGIN":
            comp = prop.value.strip().upper()
            stack.append(comp)
            if comp == "VEVENT":
                vevent_props = []
                valarms = []
            elif comp == "VALARM" and "VEVENT" in stack:
                current_alarm = []
            continue
        if prop.name == "END":
            comp = prop.value.strip().upper()
            if stack and stack[-1] == comp:
                stack.pop()
            elif comp in stack:
                while stack and stack.pop() != comp:
                    pass
            if comp == "VALARM" and "VEVENT" in stack:
                valarms.append(current_alarm)
                current_alarm = []
            elif comp == "VEVENT":
                raw_vevents.append((vevent_props, valarms))
                vevent_props = []
                valarms = []
            continue

        top = stack[-1] if stack else ""
        if top == "VCALENDAR":
            if prop.name in ("X-WR-CALNAME", "NAME") and not cal_name:
                cleaned = _unescape(prop.value).strip()[:80]
                if cleaned:
                    cal_name = cleaned
            elif prop.name == "X-WR-TIMEZONE":
                resolved, _ = _resolve_tzid(
                    _unescape(prop.value).strip(), vtz_offsets, default_tzid
                )
                if resolved:
                    cal_tzid = resolved
        elif top == "VEVENT":
            vevent_props.append(prop)
        elif top == "VALARM" and "VEVENT" in stack:
            current_alarm.append(prop)

    masters_by_uid: dict[str, ParsedEvent] = {}
    master_order: list[str] = []
    raw_overrides: list[tuple[str, _Prop, list[_Prop], list[list[_Prop]]]] = []
    skipped = 0

    # Pass 1: parse master VEVENTs (those without RECURRENCE-ID).
    for props, alarms in raw_vevents:
        rec_prop = next((p for p in props if p.name == "RECURRENCE-ID"), None)
        if rec_prop is not None:
            uid_prop = next((p for p in props if p.name == "UID"), None)
            uid = _unescape(uid_prop.value).strip() if uid_prop else ""
            raw_overrides.append((uid, rec_prop, props, alarms))
            continue
        try:
            parsed = _build_event(
                props,
                alarms,
                cal_tzid=cal_tzid,
                vtz_offsets=vtz_offsets,
                is_override=False,
            )
        except ValueError:
            skipped += 1
            continue
        if parsed.cancelled:
            continue
        if parsed.uid not in masters_by_uid:
            master_order.append(parsed.uid)
        masters_by_uid[parsed.uid] = parsed

    # Pass 2: attach RECURRENCE-ID overrides (or promote orphans).
    overrides: dict[str, list[ParsedEvent]] = {}
    for uid, rec_prop, props, alarms in raw_overrides:
        master = masters_by_uid.get(uid) if uid else None
        if master is not None:
            try:
                rec_key = _parse_occurrence_key(
                    rec_prop.value,
                    rec_prop.params,
                    target_all_day=master.all_day,
                    fallback_tzid=master.tzid,
                    vtz_offsets=vtz_offsets,
                )
            except ValueError:
                skipped += 1
                continue
            status = next((p.value.strip().upper() for p in props if p.name == "STATUS"), "")
            if status == "CANCELLED":
                if rec_key not in master.exdates:
                    master.exdates = sorted({*master.exdates, rec_key})
                continue
            try:
                parsed = _build_event(
                    props,
                    alarms,
                    cal_tzid=master.tzid,
                    vtz_offsets=vtz_offsets,
                    is_override=True,
                )
            except ValueError:
                skipped += 1
                continue
            parsed.recurrence_id = rec_key
            parsed.rrule = None
            existing = overrides.setdefault(master.uid, [])
            existing[:] = [item for item in existing if item.recurrence_id != rec_key]
            existing.append(parsed)
        else:
            # Partial-window feed: import orphan override as a standalone event.
            try:
                parsed = _build_event(
                    props,
                    alarms,
                    cal_tzid=cal_tzid,
                    vtz_offsets=vtz_offsets,
                    is_override=True,
                )
            except ValueError:
                skipped += 1
                continue
            if parsed.cancelled:
                continue
            rec_raw = rec_prop.value.strip()
            orphan_uid = f"{parsed.uid}#recurrence:{rec_raw}"
            parsed.uid = orphan_uid
            parsed.rrule = None
            if orphan_uid not in masters_by_uid:
                master_order.append(orphan_uid)
            masters_by_uid[orphan_uid] = parsed

    masters = [masters_by_uid[uid] for uid in master_order if uid in masters_by_uid]
    return ParsedCalendar(name=cal_name, masters=masters, overrides=overrides, skipped=skipped)


def _unfold(text: str) -> list[str]:
    cleaned = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for raw in cleaned.split("\n"):
        if raw.startswith((" ", "\t")) and out:
            out[-1] += raw[1:]
        elif raw:
            out.append(raw)
    return out


def _has_vcalendar(lines: list[str]) -> bool:
    begun = False
    for line in lines:
        upper = line.strip().upper()
        if upper == "BEGIN:VCALENDAR":
            begun = True
        elif upper == "END:VCALENDAR" and begun:
            return True
    return False


def _parse_line(line: str) -> _Prop | None:
    in_quotes = False
    colon = -1
    for idx, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == ":" and not in_quotes:
            colon = idx
            break
    if colon <= 0:
        return None
    head = line[:colon]
    value = line[colon + 1 :]
    parts = _split_unquoted(head, ";")
    name = parts[0].strip().upper()
    if not name:
        return None
    params: dict[str, str] = {}
    for part in parts[1:]:
        key, sep, pval = part.partition("=")
        if not sep:
            continue
        pval = pval.strip()
        if len(pval) >= 2 and pval[0] == '"' and pval[-1] == '"':
            pval = pval[1:-1]
        params[key.strip().upper()] = pval
    return _Prop(name=name, params=params, value=value)


def _split_unquoted(text: str, sep: str) -> list[str]:
    items: list[str] = []
    start = 0
    in_quotes = False
    for idx, ch in enumerate(text):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == sep and not in_quotes:
            items.append(text[start:idx])
            start = idx + 1
    items.append(text[start:])
    return items


def _unescape(value: str) -> str:
    out: list[str] = []
    idx = 0
    length = len(value)
    while idx < length:
        ch = value[idx]
        if ch == "\\" and idx + 1 < length:
            nxt = value[idx + 1]
            if nxt in ("n", "N"):
                out.append("\n")
            elif nxt in ("\\", ";", ","):
                out.append(nxt)
            else:
                out.append(nxt)
            idx += 2
        else:
            out.append(ch)
            idx += 1
    return "".join(out)


def _extract_vtimezone_offsets(lines: list[str]) -> dict[str, timedelta]:
    offsets: dict[str, timedelta] = {}
    in_vtz = False
    current_tzid = ""
    sub_kind = ""
    std_offset: timedelta | None = None
    day_offset: timedelta | None = None

    for line in lines:
        prop = _parse_line(line)
        if prop is None:
            continue
        if prop.name == "BEGIN":
            comp = prop.value.strip().upper()
            if comp == "VTIMEZONE":
                in_vtz = True
                current_tzid = ""
                std_offset = None
                day_offset = None
            elif in_vtz and comp in ("STANDARD", "DAYLIGHT"):
                sub_kind = comp
        elif prop.name == "END":
            comp = prop.value.strip().upper()
            if comp == "VTIMEZONE" and in_vtz:
                chosen = std_offset if std_offset is not None else day_offset
                if current_tzid and chosen is not None:
                    offsets[current_tzid] = chosen
                in_vtz = False
                sub_kind = ""
            elif in_vtz and comp in ("STANDARD", "DAYLIGHT"):
                sub_kind = ""
        elif in_vtz:
            if prop.name == "TZID" and not sub_kind:
                current_tzid = prop.value.strip().strip('"')
            elif prop.name == "TZOFFSETTO" and sub_kind:
                parsed = _parse_utc_offset(prop.value.strip())
                if parsed is not None:
                    if sub_kind == "STANDARD" and std_offset is None:
                        std_offset = parsed
                    elif sub_kind == "DAYLIGHT" and day_offset is None:
                        day_offset = parsed
    return offsets


def _parse_utc_offset(raw: str) -> timedelta | None:
    match = _OFFSET_RE.match(raw)
    if not match:
        return None
    sign = -1 if match.group(1) == "-" else 1
    hours = int(match.group(2))
    minutes = int(match.group(3))
    seconds = int(match.group(4) or 0)
    return sign * timedelta(hours=hours, minutes=minutes, seconds=seconds)


def _resolve_tzid(
    raw: str | None,
    vtz_offsets: dict[str, timedelta],
    fallback_tzid: str,
) -> tuple[str, timedelta | None]:
    """Resolve an ICS TZID to ``(iana_tzid, fixed_offset_if_non_iana)``."""
    if not raw:
        return fallback_tzid, None
    cleaned = raw.strip().strip('"')
    candidates = [cleaned]
    if cleaned.startswith("/"):
        candidates.append(cleaned.lstrip("/"))
    mapped = _WINDOWS_TZIDS.get(cleaned)
    if mapped:
        candidates.insert(0, mapped)
    for candidate in candidates:
        try:
            zone(candidate)
            return candidate, None
        except ValueError:
            continue
    if cleaned in vtz_offsets:
        return "UTC", vtz_offsets[cleaned]
    return fallback_tzid, None


def _build_event(
    props: list[_Prop],
    alarms: list[list[_Prop]],
    *,
    cal_tzid: str,
    vtz_offsets: dict[str, timedelta],
    is_override: bool,
) -> ParsedEvent:
    by_name: dict[str, _Prop] = {}
    exdate_props: list[_Prop] = []
    for prop in props:
        if prop.name == "EXDATE":
            exdate_props.append(prop)
        elif prop.name not in by_name:
            by_name[prop.name] = prop

    status = by_name["STATUS"].value.strip().upper() if "STATUS" in by_name else ""
    cancelled = status == "CANCELLED"

    dtstart_prop = by_name.get("DTSTART")
    if dtstart_prop is None:
        raise ValueError("VEVENT is missing DTSTART.")

    all_day, start_str, start_dt, event_tzid = _parse_dt(
        dtstart_prop.value,
        dtstart_prop.params,
        cal_tzid=cal_tzid,
        vtz_offsets=vtz_offsets,
    )

    dtend_prop = by_name.get("DTEND")
    duration_prop = by_name.get("DURATION")
    if all_day:
        start_date = date.fromisoformat(start_str)
        end_date: date | None = None
        if dtend_prop is not None:
            end_all_day, end_raw, end_dt, _ = _parse_dt(
                dtend_prop.value,
                dtend_prop.params,
                cal_tzid=event_tzid,
                vtz_offsets=vtz_offsets,
            )
            end_date = (
                date.fromisoformat(end_raw)
                if end_all_day
                else end_dt.astimezone(zone(event_tzid)).date()
            )
        elif duration_prop is not None:
            dur = _parse_duration(duration_prop.value.strip())
            if dur is not None and dur > timedelta(0):
                days = max(1, int(dur.total_seconds() // 86400))
                end_date = start_date + timedelta(days=days)
        if end_date is None or end_date <= start_date:
            end_date = start_date + timedelta(days=1)
        end_str = end_date.isoformat()
    else:
        end_dt_val: datetime | None = None
        if dtend_prop is not None:
            end_all_day, end_raw, parsed_end_dt, _ = _parse_dt(
                dtend_prop.value,
                dtend_prop.params,
                cal_tzid=event_tzid,
                vtz_offsets=vtz_offsets,
            )
            if end_all_day:
                end_dt_val = datetime.combine(
                    date.fromisoformat(end_raw), time(), ZoneInfo(event_tzid)
                ).astimezone(timezone.utc)
            else:
                end_dt_val = parsed_end_dt
        elif duration_prop is not None:
            dur = _parse_duration(duration_prop.value.strip())
            if dur is not None and dur > timedelta(0):
                end_dt_val = start_dt + dur
        if end_dt_val is None or end_dt_val <= start_dt:
            end_dt_val = start_dt + DEFAULT_POINT_DURATION
        end_str = format_instant(end_dt_val)

    title = _unescape(by_name["SUMMARY"].value).strip()[:200] if "SUMMARY" in by_name else ""
    notes = _unescape(by_name["DESCRIPTION"].value)[:5000] if "DESCRIPTION" in by_name else ""
    location = _unescape(by_name["LOCATION"].value).strip()[:300] if "LOCATION" in by_name else ""

    uid = _unescape(by_name["UID"].value).strip()[:200] if "UID" in by_name else ""
    if not uid:
        digest = hashlib.sha256(f"{start_str}|{end_str}|{title}|{location}".encode()).hexdigest()
        uid = f"anon-{digest[:24]}"

    rrule: str | None = None
    if not is_override and "RRULE" in by_name:
        cleaned_rule = _clean_rrule(by_name["RRULE"].value)
        if cleaned_rule:
            validated_rule = _validate_event_rrule(
                cleaned_rule,
                all_day=all_day,
                start=start_str,
                end=end_str,
                tzid=event_tzid,
            )
            rrule = validated_rule

    exdates: list[str] = []
    if rrule:
        seen_ex: set[str] = set()
        for ex_prop in exdate_props:
            for token in ex_prop.value.split(","):
                token = token.strip()
                if not token:
                    continue
                try:
                    key = _parse_occurrence_key(
                        token,
                        ex_prop.params,
                        target_all_day=all_day,
                        fallback_tzid=event_tzid,
                        vtz_offsets=vtz_offsets,
                    )
                except ValueError:
                    continue
                if key not in seen_ex:
                    seen_ex.add(key)
                    exdates.append(key)
        exdates.sort()

    reminders = _parse_alarms(alarms, all_day=all_day)

    return ParsedEvent(
        uid=uid,
        title=title,
        notes=notes,
        location=location,
        all_day=all_day,
        start=start_str,
        end=end_str,
        tzid=event_tzid,
        rrule=rrule,
        exdates=exdates,
        reminders=reminders,
        cancelled=cancelled,
    )


def _parse_dt(
    raw_value: str,
    params: dict[str, str],
    *,
    cal_tzid: str,
    vtz_offsets: dict[str, timedelta],
) -> tuple[bool, str, datetime, str]:
    value = raw_value.strip()
    kind = params.get("VALUE", "").upper()
    if kind == "DATE" or _DATE_RE.match(value):
        m = _DATE_RE.match(value[:8])
        if not m:
            raise ValueError(f"Invalid DATE value {raw_value!r}.")
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        dt = datetime.combine(d, time(), timezone.utc)
        return True, d.isoformat(), dt, cal_tzid

    m = _DATETIME_RE.match(value)
    if not m:
        raise ValueError(f"Invalid DATE-TIME value {raw_value!r}.")
    wall_dt = datetime(
        int(m.group(1)),
        int(m.group(2)),
        int(m.group(3)),
        int(m.group(4)),
        int(m.group(5)),
        int(m.group(6)),
    )
    is_utc = m.group(7) == "Z"
    raw_tzid = params.get("TZID")
    if is_utc:
        instant = wall_dt.replace(tzinfo=timezone.utc)
        resolved_tzid, _ = _resolve_tzid(raw_tzid, vtz_offsets, "UTC")
        return False, format_instant(instant), instant, resolved_tzid

    resolved_tzid, fixed_offset = _resolve_tzid(raw_tzid, vtz_offsets, cal_tzid)
    if fixed_offset is not None:
        instant = (wall_dt - fixed_offset).replace(tzinfo=timezone.utc)
        return False, format_instant(instant), instant, "UTC"

    instant = from_wall(wall_dt.strftime("%Y-%m-%dT%H:%M:%S"), resolved_tzid)
    return False, format_instant(instant), instant, resolved_tzid


def _parse_occurrence_key(
    raw_value: str,
    params: dict[str, str],
    *,
    target_all_day: bool,
    fallback_tzid: str,
    vtz_offsets: dict[str, timedelta],
) -> str:
    is_date, start_str, instant, _ = _parse_dt(
        raw_value,
        params,
        cal_tzid=fallback_tzid,
        vtz_offsets=vtz_offsets,
    )
    if target_all_day:
        if is_date:
            return start_str
        return instant.astimezone(zone(fallback_tzid)).date().isoformat()
    if is_date:
        d = date.fromisoformat(start_str)
        zoned = datetime.combine(d, time(), zone(fallback_tzid)).astimezone(timezone.utc)
        return format_instant(zoned)
    return start_str


def _parse_duration(raw: str) -> timedelta | None:
    match = _DURATION_RE.match(raw)
    if not match or raw in ("P", "+P", "-P", "PT", "+PT", "-PT"):
        return None
    sign = -1 if match.group(1) == "-" else 1
    weeks = int(match.group(2) or 0)
    days = int(match.group(3) or 0)
    hours = int(match.group(4) or 0)
    minutes = int(match.group(5) or 0)
    seconds = int(match.group(6) or 0)
    return sign * timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


def _clean_rrule(raw: str) -> str:
    text = raw.strip()
    if text.upper().startswith("RRULE:"):
        text = text[6:]
    kept: list[str] = []
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        key, sep, _ = part.partition("=")
        if not sep or key.strip().upper().startswith("X-"):
            continue
        kept.append(part)
    return ";".join(kept)


def _validate_event_rrule(
    rule_text: str,
    *,
    all_day: bool,
    start: str,
    end: str,
    tzid: str,
) -> str | None:
    try:
        formatted = ";".join(f"{k}={v}" for k, v in parse_rule(rule_text).items())
        return normalize_rule(
            formatted,
            Timing.from_api(all_day=all_day, start=start, end=end, tzid=tzid, rrule=formatted),
        )
    except ValueError:
        return None


def _parse_alarms(alarms: list[list[_Prop]], *, all_day: bool) -> list[int]:
    minutes_set: set[int] = set()
    for props in alarms:
        action = next((p.value.strip().upper() for p in props if p.name == "ACTION"), "DISPLAY")
        if action not in ("DISPLAY", "AUDIO"):
            continue
        trig = next((p for p in props if p.name == "TRIGGER"), None)
        if trig is None or trig.params.get("VALUE", "DURATION").upper() == "DATE-TIME":
            continue
        related = trig.params.get("RELATED", "START").upper()
        if related != "START":
            continue
        delta = _parse_duration(trig.value.strip())
        if delta is None:
            continue
        # DeepTutor stores minutes *before* start: TRIGGER:-PT30M -> +30;
        # all-day TRIGGER:PT9H (09:00 on the day) -> -540.
        before = int(round(-delta.total_seconds() / 60))
        if before < MIN_REMINDER or before > MAX_REMINDER:
            continue
        if not all_day and before < 0:
            continue
        minutes_set.add(before)
    return sorted(minutes_set)[:MAX_REMINDERS]

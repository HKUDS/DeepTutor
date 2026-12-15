"""Companion learning-agreement tools (A5).

A Level-1 surface that lets the companion manage learning agreements *in-chat*.
Each tool is a plain :class:`BaseTool` whose only job is to hand a structured
request to **module B's public** agreement API
(:func:`deeptutor.services.companion.module_service.get_scheduler` →
``.agreements``). They never touch the agreement table themselves.

* :class:`AgreementCreateTool` (``agreement_create``) — create a new agreement
  via ``agreements.create``. Idempotent: B returns ``exists`` when the same
  content at the same time is already active/paused.
* :class:`AgreementUpdateTool` (``agreement_update``) — modify an existing
  agreement by id via ``agreements.update`` (the LLM re-supplies the full spec,
  which is what B's API requires).
* :class:`AgreementListTool` (``agreement_list``) — list the user's current
  agreements so the companion (or the user) can pick one to modify.

Availability is a *mount* decision (module C owns the partner/companion tool
permissions — ``tool_composition`` + the partner runtime). These classes are
mounted on companion turns only; in product chat they are simply absent. Every
tool:

* resolves the **current** user (``get_current_user_or_none``) and their
  companion (``get_companion``), never trusting a user id from the prompt;
* validates the schedule via B's ``validate_schedule`` (indirectly, through
  ``create`` / ``update``) and reports the result back to the LLM.

``source="chat"`` marks the origin (D9), distinct from proactive ``companion``
agreements.
"""

from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any

from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from deeptutor.multi_user.context import get_current_user_or_none
from deeptutor.multi_user.models import CurrentUser
from deeptutor.services.companion.agreements import MAX_CONTENT_CHARS
from deeptutor.services.companion.contracts import Agreement, AgreementSchedule, AgreementSpec
from deeptutor.services.companion.identities import CompanionError, CompanionIdentity, get_companion
from deeptutor.services.companion.module_service import get_scheduler

_KINDS = ("reminder", "daily_question", "summary")
_SCHEDULE_KINDS = ("once", "daily", "weekly")
_DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _make_result(content: str, agreement_id: str | None = None) -> ToolResult:
    """Wrap a message (and an optional agreement id) in a :class:`ToolResult`."""
    metadata: dict[str, Any] = {}
    if agreement_id:
        metadata["agreement_id"] = agreement_id
    return ToolResult(content=content, metadata=metadata)


def _parse_local_time(value: str) -> str:
    """Coerce an "HH:MM" string to 24-hour form, or raise."""
    parts = str(value).strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"'{value}' is not HH:MM")
    hh = int(parts[0])
    mm = int(parts[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"invalid time {hh:02d}:{mm:02d}")
    return f"{hh:02d}:{mm:02d}"


def _parse_weekdays(value: Any) -> tuple[int, ...]:
    """Coerce a weekday list (0=Mon..6=Sun) to a 0-indexed tuple."""
    if value is None:
        return ()
    if isinstance(value, (list, tuple, set)):
        raw = value
    elif isinstance(value, str):
        try:
            raw = [int(x.strip()) for x in value.split(",")] if value.strip() else []
        except ValueError as exc:
            raise ValueError(f"could not parse weekdays from {value!r}") from exc
    else:
        raise ValueError(f"weekdays must be a list of ints 0..6, got {type(value).__name__}")
    out: list[int] = []
    for item in raw:
        try:
            n = int(item)
        except (TypeError, ValueError):
            raise ValueError(f"weekday {item!r} is not an int")
        if not (0 <= n <= 6):
            raise ValueError(f"weekday {n} out of range 0..6")
        out.append(n)
    return tuple(sorted(set(out)))


def _schedule_params(kwargs: dict[str, Any]):
    """Extract the schedule fields shared by create and update."""
    return {
        "at_ms": kwargs.get("at_ms"),
        "local_time": kwargs.get("local_time"),
        "weekdays": kwargs.get("weekdays"),
    }


def _build_schedule(
    schedule_kind: str,
    tz: str,
    at_ms: int | None,
    local_time: str | None,
    weekdays: Any,
) -> AgreementSchedule:
    """Build (and validate) an :class:`AgreementSchedule`. Raises ``ValueError``."""
    if schedule_kind == "once":
        if at_ms is None:
            raise ValueError("a 'once' agreement needs at_ms (unix timestamp ms)")
        if not isinstance(at_ms, (int, float)):
            raise ValueError("at_ms must be a number of milliseconds")
        now_ms = int(time.time() * 1000)
        if at_ms <= now_ms:
            raise ValueError("a 'once' agreement must be in the future")
        return AgreementSchedule(kind="once", tz=tz, at_ms=int(at_ms))
    if schedule_kind in ("daily", "weekly"):
        if not local_time:
            raise ValueError("a daily/weekly agreement needs local_time 'HH:MM'")
        return AgreementSchedule(
            kind=schedule_kind,
            tz=tz,
            local_time=_parse_local_time(local_time),
            weekdays=_parse_weekdays(weekdays),
        )
    raise ValueError(f"unknown schedule_kind {schedule_kind!r}")


def _validate_args(content: str, kind: str, schedule_kind: str, tz: str) -> str:
    """Return an empty string when the args are fine, else a human message."""
    if not content:
        return "content is required"
    if len(content) > MAX_CONTENT_CHARS:
        return f"content is too long (>{MAX_CONTENT_CHARS} characters)"
    if kind not in _KINDS:
        return f"unknown kind {kind!r}; use one of {_KINDS}"
    if schedule_kind not in _SCHEDULE_KINDS:
        return f"unknown schedule_kind {schedule_kind!r}; use one of {_SCHEDULE_KINDS}"
    if not tz:
        return "timezone is required (e.g. 'Asia/Shanghai')"
    return ""


def _parse_common(kwargs: dict[str, Any]) -> tuple[str, str, str, str]:
    """Extract content/kind/schedule_kind/timezone (strings) from kwargs."""
    return (
        str(kwargs.get("content", "")).strip(),
        str(kwargs.get("kind", "reminder")).strip() or "reminder",
        str(kwargs.get("schedule_kind", "")).strip(),
        str(kwargs.get("timezone", "")).strip(),
    )


def _resolve_actor() -> tuple["CurrentUser | None", CompanionIdentity | None]:
    """Return (current user, their companion), or ``None`` where absent."""
    user = get_current_user_or_none()
    if user is None:
        return None, None
    try:
        companion: CompanionIdentity | None = get_companion(user)
    except CompanionError:
        companion = None
    return user, companion


def _describe_schedule(s: AgreementSchedule) -> str:
    """A human line for a schedule in the list output."""
    if s.kind == "once" and s.at_ms is not None:
        when = datetime.fromtimestamp(s.at_ms / 1000, tz=timezone.utc)
        return f"once, on {when.strftime('%Y-%m-%d %H:%M UTC')}"
    if s.kind == "daily":
        return f"daily at {s.local_time} ({s.tz})"
    days = ", ".join(_DAY_NAMES[i] for i in s.weekdays)
    return f"weekly on {days or '(default days)'} at {s.local_time} ({s.tz})"


def _describe_agreement(a: Agreement) -> str:
    """One line summarising an agreement for the LLM."""
    return (
        f"- id={a.agreement_id} | {a.spec.kind} | {a.status} | "
        f'{_describe_schedule(a.spec.schedule)} | "{a.spec.content}"'
    )


class AgreementCreateTool(BaseTool):
    """Create a companion learning agreement (reminder / daily question / weekly
    summary) via B's public API. Companion-turn only."""

    name = "agreement_create"

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="agreement_create",
            description=(
                "Create a standing agreement that your companion will bring to the "
                "user's attention. Use it when the user asks to be reminded of "
                "something, wants a daily question, or a weekly summary. It must be "
                "concrete: name *what* to review, *when* (a time in the user's "
                "timezone, or a specific instant), and the kind (reminder, daily "
                "question, or weekly summary). If the user's request is vague, ask "
                "for the when first rather than guessing. Creating the same content "
                "at the same time again is a harmless no-op (reported as already "
                "set, not an error)."
            ),
            parameters=[
                ToolParameter(
                    name="content",
                    type="string",
                    description=(
                        f"What to remind the user about or ask them, in one or two "
                        f"sentences. Required, up to {MAX_CONTENT_CHARS} characters. "
                        f'Example: "review chapter 3 of linear algebra".',
                    ),
                    required=True,
                ),
                ToolParameter(
                    name="kind",
                    type="string",
                    description=(
                        "The kind of agreement: 'reminder' (a timed nudge), "
                        "'daily_question' (a question the companion asks daily), or "
                        "'summary' (a weekly recap). Defaults to 'reminder'."
                    ),
                    enum=_KINDS,
                    required=False,
                    default="reminder",
                ),
                ToolParameter(
                    name="schedule_kind",
                    type="string",
                    description=(
                        "How often: 'once' (a single instant), 'daily' (same time "
                        "every day), or 'weekly' (same time on chosen weekdays)."
                    ),
                    enum=_SCHEDULE_KINDS,
                    required=True,
                ),
                ToolParameter(
                    name="timezone",
                    type="string",
                    description=(
                        "The user's IANA timezone, e.g. 'Asia/Shanghai', "
                        "'Europe/Berlin'. Required. When unknown, ask rather than "
                        "guess."
                    ),
                    required=True,
                ),
                ToolParameter(
                    name="at_ms",
                    type="integer",
                    description=(
                        "For schedule_kind='once' only: the instant to fire, as a "
                        "unix timestamp in milliseconds since the epoch (e.g. 1735689600000). "
                        "Must be in the future."
                    ),
                    required=False,
                    nullable=True,
                ),
                ToolParameter(
                    name="local_time",
                    type="string",
                    description=(
                        "For schedule_kind='daily' or 'weekly': the wall-clock "
                        "time in the user's timezone as 'HH:MM' (24-hour), e.g. "
                        "'08:30' or '21:00'."
                    ),
                    required=False,
                    nullable=True,
                ),
                ToolParameter(
                    name="weekdays",
                    type="array",
                    items={"type": "integer"},
                    description=(
                        "For schedule_kind='weekly' only: which weekdays to fire on, "
                        "0 = Monday .. 6 = Sunday. May be omitted for a default "
                        "schedule, or given as a comma-separated list."
                    ),
                    required=False,
                    nullable=True,
                    min_items=0,
                    max_items=7,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            content, kind, schedule_kind, tz = _parse_common(kwargs)
            if err := _validate_args(content, kind, schedule_kind, tz):
                return _make_result(err)
            schedule = _build_schedule(schedule_kind, tz, **_schedule_params(kwargs))

            user, companion = _resolve_actor()
            if user is None:
                return _make_result("no signed-in user in this context")
            if companion is None:
                return _make_result("no companion is available for this user")

            spec = AgreementSpec(content=content, schedule=schedule, kind=kind)
            try:
                result = get_scheduler().agreements.create(
                    user_id=user.id,
                    spec=spec,
                    source="chat",
                    companion_id=companion.companion_id,
                    origin_ref="agreement_create",
                )
            except Exception as exc:  # noqa: BLE001
                return _make_result(f"could not create the agreement: {exc}")

            if result.status == "created":
                return _make_result(
                    f"Agreement set: {result.agreement.spec.content} "
                    f"({result.agreement.spec.kind}, {schedule_kind}, {tz}). "
                    "It will fire when scheduled.",
                    agreement_id=result.agreement.agreement_id,
                )
            if result.status == "exists":
                return _make_result("That agreement is already set up — nothing to change.")
            return _make_result(result.error or "the agreement was rejected")

        except ValueError as exc:
            return _make_result(f"invalid schedule: {exc}")


class AgreementUpdateTool(BaseTool):
    """Modify an existing companion agreement by id via B's public
    ``agreements.update``. The LLM re-supplies the full new spec (content +
    schedule + kind), which is what the B API accepts. Companion-turn only."""

    name = "agreement_update"

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="agreement_update",
            description=(
                "Modify the content or schedule of an agreement the user already "
                "has. You need its ``agreement_id`` (see ``agreement_list`` to find "
                "them, or use the one returned when the agreement was created). "
                "Provide the complete new agreement: what to remind them about and "
                "the new schedule. If you are not sure which agreement to change, "
                "call ``agreement_list`` first."
            ),
            parameters=[
                ToolParameter(
                    name="agreement_id",
                    type="string",
                    description="The id of the agreement to modify (e.g. 'agg-…').",
                    required=True,
                ),
                ToolParameter(
                    name="content",
                    type="string",
                    description=(
                        f"The new reminder/question text. Required, up to "
                        f"{MAX_CONTENT_CHARS} characters.",
                    ),
                    required=True,
                ),
                ToolParameter(
                    name="kind",
                    type="string",
                    description=(
                        "The (new) kind: 'reminder', 'daily_question', or "
                        "'summary'. Defaults to 'reminder'.",
                    ),
                    enum=_KINDS,
                    required=False,
                    default="reminder",
                ),
                ToolParameter(
                    name="schedule_kind",
                    type="string",
                    description=("The (new) frequency: 'once', 'daily', or 'weekly'.",),
                    enum=_SCHEDULE_KINDS,
                    required=True,
                ),
                ToolParameter(
                    name="timezone",
                    type="string",
                    description="The user's IANA timezone, e.g. 'Asia/Shanghai'.",
                    required=True,
                ),
                ToolParameter(
                    name="at_ms",
                    type="integer",
                    description=(
                        "For schedule_kind='once' only: the new instant, as a unix "
                        "timestamp in milliseconds since the epoch. Must be in the "
                        "future.",
                    ),
                    required=False,
                    nullable=True,
                ),
                ToolParameter(
                    name="local_time",
                    type="string",
                    description=(
                        "For schedule_kind='daily' or 'weekly': the new wall-clock "
                        "time in the user's timezone as 'HH:MM' (24-hour).",
                    ),
                    required=False,
                    nullable=True,
                ),
                ToolParameter(
                    name="weekdays",
                    type="array",
                    items={"type": "integer"},
                    description=(
                        "For schedule_kind='weekly' only: the new weekdays to "
                        "fire on, 0 = Monday .. 6 = Sunday.",
                    ),
                    required=False,
                    nullable=True,
                    min_items=0,
                    max_items=7,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        try:
            content, kind, schedule_kind, tz = _parse_common(kwargs)
            if err := _validate_args(content, kind, schedule_kind, tz):
                return _make_result(err)
            agreement_id = str(kwargs.get("agreement_id", "")).strip()
            if not agreement_id:
                return _make_result("agreement_id is required (see agreement_list)")
            schedule = _build_schedule(schedule_kind, tz, **_schedule_params(kwargs))

            user, _companion = _resolve_actor()
            if user is None:
                return _make_result("no signed-in user in this context")

            spec = AgreementSpec(content=content, schedule=schedule, kind=kind)
            try:
                updated = get_scheduler().agreements.update(
                    user_id=user.id, agreement_id=agreement_id, spec=spec
                )
            except Exception as exc:  # noqa: BLE001
                return _make_result(f"could not update the agreement: {exc}")

            return _make_result(
                f"Agreement {agreement_id} updated: {updated.spec.content} "
                f"({updated.spec.kind}, {_describe_schedule(updated.spec.schedule)}).",
                agreement_id=updated.agreement_id,
            )

        except ValueError as exc:
            return _make_result(f"invalid schedule: {exc}")


class AgreementListTool(BaseTool):
    """List the current user's active (and, optionally, completed) agreements so
    the companion can name one and pick an ``agreement_id`` to modify.
    Companion-turn only."""

    name = "agreement_list"

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="agreement_list",
            description=(
                "List the user's current learning agreements. Call it when the "
                "user asks 'what am I reminded of' or 'when does my summary run', "
                "or when you need an ``agreement_id`` to modify an existing one "
                "via agreement_update. Shows each agreement's id, kind, status, "
                "schedule and text."
            ),
            parameters=[
                ToolParameter(
                    name="include_done",
                    type="boolean",
                    description=(
                        "If true, also show completed agreements. Defaults to "
                        "false (active and paused only).",
                    ),
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        user, _companion = _resolve_actor()
        if user is None:
            return _make_result("no signed-in user in this context")
        include_done = bool(kwargs.get("include_done", False))
        try:
            agreements = get_scheduler().agreements.list_for_user(
                user.id, include_done=include_done
            )
        except Exception as exc:  # noqa: BLE001
            return _make_result(f"could not list agreements: {exc}")
        if not agreements:
            return _make_result(
                "You have no agreements set up yet. I can create one (agreement_create) "
                "if you'd like."
            )
        lines = [_describe_agreement(a) for a in agreements]
        return _make_result(f"You have {len(agreements)} agreement(s) active:\n" + "\n".join(lines))


__all__ = ["AgreementCreateTool", "AgreementUpdateTool", "AgreementListTool"]

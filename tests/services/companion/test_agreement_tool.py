"""Execute tests for the companion agreement tool (A5).

The tool is a Level-1 ``BaseTool`` that delegates to module B's public
agreement API. These tests monkeypatch the identity + scheduler lookups so the
tool's logic (context resolution, schedule construction, result reporting) is
exercised in isolation — no real store or LLM involved.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from deeptutor.multi_user.context import CurrentUser
from deeptutor.multi_user.models import UserScope
from deeptutor.services.companion.agreements import MAX_CONTENT_CHARS
from deeptutor.services.companion.contracts import (
    Agreement,
    AgreementSchedule,
    AgreementSpec,
    CreateAgreementResult,
)
from deeptutor.services.companion.identities import CompanionIdentity
import deeptutor.tools.agreement_tool as agreement_tool_mod
from deeptutor.tools.agreement_tool import (
    AgreementCreateTool,
    AgreementListTool,
    AgreementUpdateTool,
)


def _run(coro):
    return asyncio.run(coro)


def _user(user_id="u-1", username="alice") -> CurrentUser:
    return CurrentUser(
        id=user_id,
        username=username,
        role="user",
        scope=UserScope(kind="user", user_id=user_id, root=Path("/tmp/u-1")),
    )


def _companion(companion_id="comp-u-1") -> SimpleNamespace:
    return SimpleNamespace(companion_id=companion_id, config=None)


def _agreement(
    agreement_id="agg-1", user_id="u-1", companion_id="comp-u-1", content="x", kind="reminder"
) -> Agreement:
    return Agreement(
        agreement_id=agreement_id,
        user_id=user_id,
        companion_id=companion_id,
        spec=AgreementSpec(content=content, schedule=None, kind=kind),
        status="active",
        source="chat",
    )


def _patch_env(monkeypatch, *, user, companion, create_result, capture=None):
    """Wire up the tool's three lookups. ``capture`` (optional) records every
    (user_id, spec, source, kwargs) tuple handed to ``agreements.create``."""
    import deeptutor.tools.agreement_tool as _mod

    def _create(user_id, spec, source, **kw):
        if capture is not None:
            capture.append((user_id, spec, source, kw))
        return create_result

    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: user)
    monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda actor=None: companion)
    monkeypatch.setattr(
        agreement_tool_mod,
        "get_scheduler",
        lambda: SimpleNamespace(agreements=SimpleNamespace(create=_create)),
    )
    return AgreementCreateTool()


def test_agreement_tool_created(monkeypatch) -> None:
    calls = []
    comp = _companion("comp-u-1")
    res = CreateAgreementResult(
        status="created", agreement=_agreement(companion_id=comp.companion_id)
    )
    tool = _patch_env(monkeypatch, user=_user(), companion=comp, create_result=res, capture=calls)
    out = _run(
        tool.execute(
            content="review chapter 3 of linear algebra",
            kind="reminder",
            schedule_kind="daily",
            timezone="Asia/Shanghai",
            local_time="08:30",
        )
    )
    assert out.content.startswith("Agreement set")
    assert out.metadata.get("agreement_id") == "agg-1"
    user_id, spec, source, kw = calls[0]
    assert user_id == "u-1"
    assert source == "chat"
    assert kw["companion_id"] == comp.companion_id
    assert kw["origin_ref"] == "agreement_create"
    assert spec.content == "review chapter 3 of linear algebra"
    assert spec.kind == "reminder"
    assert spec.schedule.kind == "daily"
    assert spec.schedule.tz == "Asia/Shanghai"
    assert spec.schedule.local_time == "08:30"


def test_agreement_tool_exists_is_noop(monkeypatch) -> None:
    tool = _patch_env(
        monkeypatch,
        user=_user(),
        companion=_companion(),
        create_result=SimpleNamespace(status="exists"),
    )
    out = _run(
        tool.execute(
            content="x", schedule_kind="daily", timezone="Asia/Shanghai", local_time="09:00"
        )
    )
    assert "already set" in out.content.lower()


def test_agreement_tool_rejected_reports_error(monkeypatch) -> None:
    tool = _patch_env(
        monkeypatch,
        user=_user(),
        companion=_companion(),
        create_result=SimpleNamespace(status="rejected", error="the time has already passed"),
    )
    out = _run(
        tool.execute(
            content="x", schedule_kind="once", timezone="Asia/Shanghai", at_ms=9999999999999999
        )
    )
    assert "the time has already passed" in out.content


def test_agreement_tool_no_user(monkeypatch) -> None:
    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: None)
    monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda a=None: None)
    monkeypatch.setattr(
        agreement_tool_mod,
        "get_scheduler",
        lambda: SimpleNamespace(agreements=SimpleNamespace(create=lambda *a, **k: None)),
    )
    out = _run(
        AgreementCreateTool().execute(
            content="x", schedule_kind="daily", timezone="Asia/Shanghai", local_time="09:00"
        )
    )
    assert "no signed-in" in out.content.lower()


def test_agreement_tool_no_companion(monkeypatch) -> None:
    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: _user())
    monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda a=None: None)
    monkeypatch.setattr(
        agreement_tool_mod,
        "get_scheduler",
        lambda: SimpleNamespace(agreements=SimpleNamespace(create=lambda *a, **k: None)),
    )
    out = _run(
        AgreementCreateTool().execute(
            content="x", schedule_kind="daily", timezone="Asia/Shanghai", local_time="09:00"
        )
    )
    assert "no companion" in out.content.lower()


@pytest.mark.parametrize(
    "schedule_kind, extra",
    [
        ("daily", dict(local_time="08:30")),
        ("weekly", dict(local_time="21:00", weekdays=[0, 2, 4])),
        ("weekly", dict(local_time="21:00", weekdays="0,2,4")),
        ("weekly", dict(local_time="21:00")),  # omitted weekdays -> default
        ("once", dict(at_ms=9_999_999_999_999_999)),
    ],
)
def test_agreement_tool_builds_schedule(schedule_kind, extra, monkeypatch) -> None:
    calls = []
    comp = _companion("comp-u-1")
    tool = _patch_env(
        monkeypatch,
        user=_user(),
        companion=comp,
        capture=calls,
        create_result=SimpleNamespace(status="created", agreement=_agreement(content="x")),
    )
    out = _run(
        tool.execute(
            content="x",
            kind="reminder",
            schedule_kind=schedule_kind,
            timezone="Asia/Shanghai",
            **extra,
        )
    )
    assert len(calls) == 1
    s = calls[0][1].schedule
    assert s.kind == schedule_kind
    assert s.tz == "Asia/Shanghai"
    if schedule_kind == "daily":
        assert s.local_time == "08:30"
    elif schedule_kind == "weekly":
        assert s.local_time == "21:00"
        if extra.get("weekdays"):
            assert s.weekdays == (0, 2, 4)
        else:
            assert s.weekdays == ()
    elif schedule_kind == "once":
        assert s.at_ms == 9_999_999_999_999_999


@pytest.mark.parametrize(
    "args, expected",
    [
        (
            dict(content="", schedule_kind="daily", timezone="Asia/Shanghai", local_time="08:30"),
            "content is required",
        ),
        (
            dict(
                content="x" * (MAX_CONTENT_CHARS + 1),
                schedule_kind="daily",
                timezone="Asia/Shanghai",
                local_time="08:30",
            ),
            "too long",
        ),
        (
            dict(
                content="x",
                kind="bogus",
                schedule_kind="daily",
                timezone="Asia/Shanghai",
                local_time="08:30",
            ),
            "unknown kind",
        ),
        (dict(content="x", schedule_kind="daily", timezone="Asia/Shanghai"), "needs local_time"),
        (dict(content="x", schedule_kind="once", timezone="Asia/Shanghai"), "needs at_ms"),
        (
            dict(content="x", schedule_kind="once", timezone="Asia/Shanghai", at_ms=0),
            "must be in the future",
        ),
        (
            dict(content="x", schedule_kind="weekly", timezone="Asia/Shanghai", local_time="24:99"),
            "invalid time",
        ),
        (
            dict(
                content="x",
                schedule_kind="weekly",
                timezone="Asia/Shanghai",
                local_time="21:00",
                weekdays=[7],
            ),
            "out of range",
        ),
        (dict(content="x", schedule_kind="daily", timezone=""), "timezone is required"),
    ],
)
def test_agreement_tool_validation(args, expected, monkeypatch) -> None:
    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: _user())
    monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda a=None: _companion())
    monkeypatch.setattr(
        agreement_tool_mod,
        "get_scheduler",
        lambda: SimpleNamespace(agreements=SimpleNamespace(create=lambda *a, **k: None)),
    )
    out = _run(AgreementCreateTool().execute(**args))
    assert expected.lower() in out.content.lower()


# ── update ────────────────────────────────────────────────────────────


def test_agreement_update_success(monkeypatch) -> None:
    calls: list[tuple] = []

    def _update(user_id, agreement_id, spec):
        calls.append((user_id, agreement_id, spec))
        return _scheduled_agreement("agg-9", "new reminder", "daily_question", local_time="09:00")

    def _patch():
        monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: _user())
        monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda a=None: None)
        monkeypatch.setattr(
            agreement_tool_mod,
            "get_scheduler",
            lambda: SimpleNamespace(agreements=SimpleNamespace(update=_update)),
        )

    _patch()
    out = _run(
        AgreementUpdateTool().execute(
            agreement_id="agg-9",
            content="new reminder",
            kind="daily_question",
            schedule_kind="daily",
            timezone="Asia/Shanghai",
            local_time="09:00",
        )
    )
    assert "updated" in out.content.lower()
    user_id, agreement_id, spec = calls[0]
    assert user_id == "u-1"
    assert agreement_id == "agg-9"
    assert spec.content == "new reminder"
    assert spec.kind == "daily_question"
    assert spec.schedule.kind == "daily"
    assert spec.schedule.local_time == "09:00"


def test_agreement_update_missing_id(monkeypatch) -> None:
    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: _user())
    monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda a=None: None)
    out = _run(
        AgreementUpdateTool().execute(
            content="x", schedule_kind="daily", timezone="Asia/Shanghai", local_time="09:00"
        )
    )
    assert "agreement_id is required" in out.content.lower()


# ── list ──────────────────────────────────────────────────────────────


def _scheduled_agreement(
    agreement_id="a1",
    content="review",
    kind="reminder",
    schedule_kind="daily",
    local_time=None,
    weekdays=(),
    once=False,
) -> Agreement:
    if once:
        schedule = AgreementSchedule(kind="once", tz="Asia/Shanghai", at_ms=1_700_000_000_000)
    else:
        schedule = AgreementSchedule(
            kind=schedule_kind, tz="Asia/Shanghai", local_time=local_time, weekdays=weekdays
        )
    return Agreement(
        agreement_id=agreement_id,
        user_id="u-1",
        companion_id="comp-u-1",
        spec=AgreementSpec(content=content, schedule=schedule, kind=kind),
        status="active",
        source="chat",
    )


def test_agreement_list_nonempty(monkeypatch) -> None:
    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: _user())
    monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda a=None: None)
    monkeypatch.setattr(
        agreement_tool_mod,
        "get_scheduler",
        lambda: SimpleNamespace(
            agreements=SimpleNamespace(
                list_for_user=lambda user_id, **kw: [
                    _scheduled_agreement("a1", "review", "reminder", local_time="08:30"),
                    _scheduled_agreement("a2", "quiz", "daily_question", local_time="20:00"),
                    _scheduled_agreement(
                        "a3",
                        "weekly recap",
                        "summary",
                        schedule_kind="weekly",
                        local_time="19:00",
                        weekdays=(0, 4),
                    ),
                ]
            )
        ),
    )
    out = _run(AgreementListTool().execute())
    assert "3 agreement" in out.content.lower()
    assert "a1" in out.content
    assert "a2" in out.content
    assert "a3" in out.content


def test_agreement_list_empty(monkeypatch) -> None:
    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: _user())
    monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda a=None: None)
    monkeypatch.setattr(
        agreement_tool_mod,
        "get_scheduler",
        lambda: SimpleNamespace(agreements=SimpleNamespace(list_for_user=lambda user_id, **kw: [])),
    )
    out = _run(AgreementListTool().execute())
    assert "no agreements" in out.content.lower()


def test_agreement_list_no_user(monkeypatch) -> None:
    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: None)
    out = _run(AgreementListTool().execute())
    assert "no signed-in" in out.content.lower()


# ── end-to-end in-chat flow: create → list → update → list ─────────────


class _FakeAgreements:
    """A minimal in-memory stand-in for B's AgreementService, mimicking B's
    real semantics: create is idempotent (same content at same time returns
    'exists'), update rewrites an agreement, list returns the user's live
    agreements. All rows are real ``Agreement`` objects so the tools exercise
    the same attribute surface B returns."""

    def __init__(self) -> None:
        self._rows: dict[str, Agreement] = {}

    def _same(self, s1: AgreementSpec, s2: AgreementSpec) -> bool:
        return (
            s1.content.strip().lower() == s2.content.strip().lower()
            and s1.kind == s2.kind
            and (s1.schedule.kind, s1.schedule.tz) == (s2.schedule.kind, s2.schedule.tz)
            and (s1.schedule.local_time or "") == (s2.schedule.local_time or "")
            and (s1.schedule.at_ms or 0) == (s2.schedule.at_ms or 0)
            and tuple(s1.schedule.weekdays) == tuple(s2.schedule.weekdays)
        )

    def _agreement(
        self,
        aid: str,
        user_id: str,
        companion_id: str,
        spec: AgreementSpec,
        status: str = "active",
        source: str = "chat",
    ) -> Agreement:
        return Agreement(
            agreement_id=aid,
            user_id=user_id,
            companion_id=companion_id,
            spec=spec,
            status=status,
            source=source,
            next_run_at_ms=0,
            last_fired_at_ms=0,
            created_at_ms=0,
        )

    def create(
        self,
        user_id: str,
        spec: AgreementSpec,
        source: str,
        *,
        companion_id: str | None = None,
        origin_ref: str = "",
    ) -> CreateAgreementResult:
        for ag in self._rows.values():
            if (
                ag.user_id == user_id
                and ag.status in ("active", "paused")
                and self._same(ag.spec, spec)
            ):
                return CreateAgreementResult(status="exists", agreement=ag)
        aid = f"agg-{abs(hash(spec.content.strip())) % 10000 + 1:04d}"
        ag = self._agreement(aid, user_id, companion_id or "comp-u-1", spec, source=source)
        self._rows[aid] = ag
        return CreateAgreementResult(status="created", agreement=ag)

    def update(self, user_id: str, agreement_id: str, spec: AgreementSpec) -> Agreement:
        ag = self._rows.get(agreement_id)
        if ag is None or ag.user_id != user_id or ag.status == "deleted":
            raise Exception("agreement not found")
        ag = self._agreement(
            agreement_id, ag.user_id, ag.companion_id, spec, status=ag.status, source=ag.source
        )
        self._rows[agreement_id] = ag
        return ag

    def list_for_user(self, user_id: str, *, include_done: bool = False) -> list[Agreement]:
        statuses = ("active", "paused", "done") if include_done else ("active", "paused")
        return [a for a in self._rows.values() if a.user_id == user_id and a.status in statuses]


def _wire(
    user: CurrentUser,
    agreements: _FakeAgreements,
    monkeypatch,
    *,
    companion: CompanionIdentity | None = None,
) -> None:
    monkeypatch.setattr(agreement_tool_mod, "get_current_user_or_none", lambda: user)
    monkeypatch.setattr(agreement_tool_mod, "get_companion", lambda a=None: companion)
    monkeypatch.setattr(
        agreement_tool_mod, "get_scheduler", lambda: SimpleNamespace(agreements=agreements)
    )


def test_agreement_inchat_flow_create_list_update_list(monkeypatch) -> None:
    """The LLM-facing in-chat flow: create a reminder, see it in the list,
    modify it, and see the change — all via the three tools, delegating to B."""
    user = _user()
    comp = _companion("comp-u-1")
    fake = _FakeAgreements()
    _wire(user, fake, monkeypatch, companion=comp)

    create = AgreementCreateTool()
    lst = AgreementListTool()
    upd = AgreementUpdateTool()

    # 1) create
    r = _run(
        create.execute(
            content="review chapter 3 of linear algebra",
            kind="reminder",
            schedule_kind="daily",
            timezone="Asia/Shanghai",
            local_time="08:30",
        )
    )
    assert "Agreement set" in r.content
    ag_id = r.metadata["agreement_id"]

    # 2) list -> it appears
    out = _run(lst.execute())
    assert ag_id in out.content
    assert "review chapter 3" in out.content.lower()

    # 3) idempotent re-create (same content/schedule) -> no-op, no duplicate
    r2 = _run(
        create.execute(
            content="  Review Chapter 3 of Linear Algebra  ",
            kind="reminder",
            schedule_kind="daily",
            timezone="Asia/Shanghai",
            local_time="08:30",
        )
    )
    assert "already set" in r2.content.lower()
    assert len([k for k in fake._rows]) == 1

    # 4) update -> change content + time
    r3 = _run(
        upd.execute(
            agreement_id=ag_id,
            content="work through chapter 4",
            kind="reminder",
            schedule_kind="daily",
            timezone="Asia/Shanghai",
            local_time="09:00",
        )
    )
    assert "updated" in r3.content

    # 5) list -> reflects the new content & time, old is gone
    out2 = _run(lst.execute())
    assert "work through chapter 4" in out2.content
    assert "09:00" in out2.content
    assert "chapter 3" not in out2.content
    assert "review chapter 3" not in out2.content

    # 6) list only (non-done) still shows the single live agreement
    rows = fake.list_for_user(user.id)
    assert len(rows) == 1
    assert rows[0].spec.content == "work through chapter 4"
    assert rows[0].spec.schedule.local_time == "09:00"


def test_agreement_create_exists_noop(monkeypatch) -> None:
    """Creating an identical agreement is a no-op (B's idempotency)."""
    fake = _FakeAgreements()
    user = _user()
    _wire(user, fake, monkeypatch, companion=_companion())
    create = AgreementCreateTool()
    r = _run(
        create.execute(
            content="daily quiz",
            kind="daily_question",
            schedule_kind="daily",
            timezone="Europe/Berlin",
            local_time="20:00",
        )
    )
    assert "Agreement set" in r.content
    ag_id = r.metadata["agreement_id"]
    r2 = _run(
        create.execute(
            content="daily quiz",
            kind="daily_question",
            schedule_kind="daily",
            timezone="Europe/Berlin",
            local_time="20:00",
        )
    )
    assert "already set" in r2.content.lower()
    assert len(fake._rows) == 1

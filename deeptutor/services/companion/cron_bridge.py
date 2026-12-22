"""Compatibility and explicit migration for legacy companion cron jobs."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import re
from typing import TYPE_CHECKING

from deeptutor.services.companion.companions import CompanionInfo, server_timezone
from deeptutor.services.companion.contracts import AgreementSpec
from deeptutor.services.companion.schedule import Schedule, validate_schedule, zone
from deeptutor.services.cron.service import CronJob, CronSchedule, CronService

if TYPE_CHECKING:
    from deeptutor.services.companion.runtime import CompanionRuntime

_DAYS = {
    name: index for index, name in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))
}


def _timezone(schedule: CronSchedule, fallback: str | None) -> str:
    if schedule.tz or fallback:
        name = schedule.tz or fallback
        assert name is not None
        zone(name)
        return name
    name = server_timezone()
    # The helper falls back to UTC on hosts without an IANA zone name. Do not
    # silently reinterpret a local cron schedule on such a non-UTC host.
    tz = zone(name)
    year = datetime.now().year
    for month in (1, 4, 7, 10):
        sample = datetime(year, month, 15, 12)
        if sample.astimezone().utcoffset() != sample.replace(tzinfo=tz).utcoffset():
            raise ValueError("server timezone is ambiguous; supply --timezone with its IANA name")
    return name


def _day(value: str) -> int:
    if value.lower() in _DAYS:
        return _DAYS[value.lower()]
    if not re.fullmatch(r"[0-7]", value):
        raise ValueError("unsupported day of week")
    return int(value)


def _weekdays(value: str) -> tuple[int, ...]:
    if value == "*":
        return tuple(range(7))
    days: set[int] = set()
    for part in value.split(","):
        bounds = part.split("-")
        if len(bounds) == 1:
            selected = [_day(bounds[0])]
        elif len(bounds) == 2:
            start, end = map(_day, bounds)
            if start > end:
                raise ValueError("descending weekday ranges need manual migration")
            selected = range(start, end + 1)
        else:
            raise ValueError("unsupported weekday range")
        days.update((day - 1) % 7 for day in selected)
    return tuple(sorted(days))


def cron_schedule_to_agreement(schedule: CronSchedule, *, timezone: str | None = None) -> Schedule:
    """Convert only schedules expressible without changing their semantics."""
    tz = _timezone(schedule, timezone)
    if schedule.kind == "at":
        result = Schedule("once", tz, at_ms=schedule.at_ms)
    elif schedule.kind == "cron":
        parts = (schedule.expr or "").split()
        if len(parts) != 5:
            raise ValueError("only five-field cron schedules can be migrated")
        minute, hour, dom, month, dow = parts
        if not re.fullmatch(r"[0-9]{1,2}", minute) or not re.fullmatch(r"[0-9]{1,2}", hour):
            raise ValueError("minute and hour must each be a single number")
        if not (0 <= int(minute) < 60 and 0 <= int(hour) < 24) or (dom, month) != ("*", "*"):
            raise ValueError("only daily or weekly fixed local times can be migrated")
        weekdays = _weekdays(dow)
        daily = len(weekdays) == 7
        result = Schedule(
            "daily" if daily else "weekly",
            tz,
            local_time=f"{int(hour):02d}:{int(minute):02d}",
            weekdays=() if daily else weekdays,
        )
    else:
        raise ValueError("interval schedules need manual migration")
    validate_schedule(result)
    return result


def _companion(job: CronJob, scheduler: CompanionRuntime) -> CompanionInfo:
    owner = job.owner
    if owner.kind in ("partner", "companion"):
        info = scheduler.directory.get(owner.partner_id)
    elif owner.kind == "chat" and owner.user_id:
        found = scheduler.directory.for_user(owner.user_id)
        info = scheduler.directory.get(found.companion_id) if found else None
    else:
        info = None
    if info is None or not info.user_id:
        raise ValueError("no owned companion found")
    if owner.user_id and info.user_id != owner.user_id:
        raise ValueError("cron owner does not match companion owner")
    return info


async def route_companion_cron_job(
    job: CronJob, *, scheduler: CompanionRuntime | None = None
) -> tuple[str, str | None]:
    """Turn a legacy firing into an idempotent, gated agreement occurrence."""
    if job.owner.kind != "companion":
        return "skipped", "not a companion cron job"
    if not job.enabled:
        return "skipped", "cron job disabled"
    if scheduler is None:
        from deeptutor.services.companion.module_service import get_scheduler

        scheduler = get_scheduler()
    try:
        info = _companion(job, scheduler)
        due = job.state.next_run_at_ms
        if due is None or due <= 0 or due > scheduler.now_ms():
            raise ValueError("cron firing needs its original due time")
        result = scheduler.agreements.create(
            info.user_id,
            AgreementSpec(job.message, Schedule("once", _timezone(job.schedule, None), at_ms=due)),
            "migrated",
            companion_id=info.companion_id,
            origin_ref=f"cron-fire:{job.id}:{due}",
            created_at_ms=due - 1,
        )
        if result.status == "rejected":
            return "error", result.error
        if result.agreement is None or result.agreement.companion_id != info.companion_id:
            return "error", "agreement companion mismatch"
        scheduler.agreements.fire_due()
        scheduler.wake_worker()
        return "ok", None
    except ValueError as exc:
        return "error", str(exc)


@dataclass
class MigrationReport:
    applied: bool
    migrated: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    manual: dict[str, str] = field(default_factory=dict)


def migrate_legacy_cron_jobs(
    cron: CronService,
    scheduler: CompanionRuntime,
    *,
    apply: bool = False,
    timezone: str | None = None,
) -> MigrationReport:
    """Preview by default. Apply only with background schedulers stopped.

    The agreement is persisted before removing the cron row. Its origin key
    makes retry safe after a failure between the two database commits.
    """
    report = MigrationReport(applied=apply)
    for job in cron.list_jobs():
        if not job.enabled or job.owner.kind not in ("chat", "partner", "companion"):
            continue
        try:
            info = _companion(job, scheduler)
            schedule = cron_schedule_to_agreement(job.schedule, timezone=timezone)
            if job.delete_after_run and schedule.kind != "once":
                raise ValueError("delete-after-run recurring jobs need manual migration")
            content = " ".join(job.message.split())
            if not content or len(content) > 500:
                raise ValueError("agreement content must contain 1..500 characters")
            origin = f"cron:{job.id}"
            existing = scheduler.agreements.find_by_origin(
                info.user_id, origin, include_deleted=True
            )
            if existing and existing.companion_id != info.companion_id:
                raise ValueError("agreement companion mismatch")
            if (
                existing is None
                and schedule.kind == "once"
                and (schedule.at_ms or 0) <= scheduler.now_ms()
            ):
                raise ValueError("expired one-shot jobs need manual migration")
            status = "exists" if existing else "created"
            if apply:

                def accept(current: CronJob) -> None:
                    nonlocal status
                    # Recheck directory ownership under the cron write lock.
                    if _companion(current, scheduler) != info:
                        raise ValueError("companion changed; preview the migration again")
                    due = current.state.next_run_at_ms
                    result = scheduler.agreements.create(
                        info.user_id,
                        AgreementSpec(content, schedule),
                        "migrated",
                        companion_id=info.companion_id,
                        origin_ref=origin,
                        created_at_ms=min(scheduler.now_ms(), due - 1) if due else None,
                    )
                    if result.status == "rejected":
                        raise ValueError(result.error or "agreement rejected")
                    if (
                        result.agreement is None
                        or result.agreement.companion_id != info.companion_id
                    ):
                        raise ValueError("agreement companion mismatch")
                    status = result.status

                cron.handoff_job(job, accept)
            (report.already if status == "exists" else report.migrated).append(job.id)
        except (ValueError, KeyError) as exc:
            report.manual[job.id] = str(exc)
    if apply:
        scheduler.wake()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="apply with background schedulers stopped"
    )
    parser.add_argument("--timezone", help="IANA server timezone for jobs without an explicit zone")
    args = parser.parse_args()
    from deeptutor.services.companion.module_service import get_scheduler
    from deeptutor.services.cron.service import get_cron_service

    report = migrate_legacy_cron_jobs(
        get_cron_service(), get_scheduler(), apply=args.apply, timezone=args.timezone
    )
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

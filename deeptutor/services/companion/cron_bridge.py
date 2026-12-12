"""Legacy cron ↔ module B (决议 D1).

* :func:`route_companion_cron_job` — the compatibility entry. A cron job whose
  ``owner.kind`` is ``"companion"`` is never run by the cron executor; its
  firing becomes one event in B's queue, so it goes through the same gate,
  single-flight drain and delivery as an agreement.
* :func:`migrate_cron_jobs` — turns reminders that users set up through the
  old chat/partner cron tool into companion agreements (``source="migrated"``),
  then cancels the original job. Dry run by default; re-running is safe
  because migrated agreements remember their cron job id.

Run the migration with ``python -m deeptutor.services.companion.cron_bridge``
(add ``--apply`` to write).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import time
from typing import Any

from deeptutor.services.companion.companions import CompanionInfo, server_timezone
from deeptutor.services.companion.contracts import AgreementSchedule, AgreementSpec

logger = logging.getLogger(__name__)

_DOW_NAMES = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}


def _now_ms() -> int:
    return int(time.time() * 1000)


def route_companion_cron_job(job: Any, scheduler: Any = None) -> tuple[str, str | None]:
    """Enqueue one firing of a ``companion``-owned cron job in B's queue."""
    if scheduler is None:
        from deeptutor.services.companion.module_service import get_scheduler

        scheduler = get_scheduler()
    companion_id = str(job.owner.partner_id or "")
    if not companion_id:
        return "error", "companion cron job has no partner_id"
    info = scheduler.directory.get(companion_id)
    if info is None:
        return "skipped", "companion not found"
    scheduled = int(job.state.next_run_at_ms or _now_ms())
    scheduler.queue.enqueue(
        event_id=f"cron:{job.id}:{scheduled}",
        companion_id=companion_id,
        user_id=info.user_id or str(job.owner.user_id or ""),
        prompt=str(job.message or job.name or ""),
        trigger_type="reminder",
        scheduled_at_ms=scheduled,
    )
    scheduler.wake()
    return "ok", None


# ── migration ───────────────────────────────────────────────────────


def _expand_dow(field_text: str) -> tuple[int, ...] | None:
    """Cron day-of-week (0/7 = Sunday) → Python weekdays (0 = Monday)."""
    if field_text in ("*", "?"):
        return None
    days: set[int] = set()
    for part in field_text.lower().split(","):
        if "/" in part:
            raise ValueError("stepped day-of-week")
        bounds = part.split("-")
        values = [_DOW_NAMES.get(b, None) if not b.isdigit() else int(b) for b in bounds]
        if any(v is None or v > 7 for v in values):
            raise ValueError(f"bad day-of-week {part!r}")
        start, end = (values[0], values[-1])
        for day in range(start, end + 1):
            days.add((day % 7 - 1) % 7)
    return tuple(sorted(days))


def cron_schedule_to_agreement(schedule: Any, default_tz: str) -> AgreementSchedule:
    """Map a cron job schedule to an agreement schedule or raise ``ValueError``."""
    tz = str(getattr(schedule, "tz", None) or default_tz)
    if schedule.kind == "at":
        if not schedule.at_ms:
            raise ValueError("one-shot job without a time")
        return AgreementSchedule(kind="once", tz=tz, at_ms=int(schedule.at_ms))
    if schedule.kind == "cron" and schedule.expr:
        fields = schedule.expr.split()
        if len(fields) != 5:
            raise ValueError(f"unsupported cron expression {schedule.expr!r}")
        minute, hour, dom, month, dow = fields
        if not (minute.isdigit() and hour.isdigit()) or dom != "*" or month != "*":
            raise ValueError(f"only fixed daily/weekly times migrate: {schedule.expr!r}")
        local_time = f"{int(hour):02d}:{int(minute):02d}"
        weekdays = _expand_dow(dow)
        if weekdays is None or len(weekdays) == 7:
            return AgreementSchedule(kind="daily", tz=tz, local_time=local_time)
        return AgreementSchedule(kind="weekly", tz=tz, local_time=local_time, weekdays=weekdays)
    raise ValueError(f"'{schedule.kind}' schedules have no agreement equivalent")


@dataclass
class MigrationReport:
    applied: bool
    migrated: list[dict[str, str]] = field(default_factory=list)
    already: list[dict[str, str]] = field(default_factory=list)
    manual: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "migrated": self.migrated,
            "already": self.already,
            "manual": self.manual,
        }


def _companion_for_job(job: Any, directory: Any) -> CompanionInfo | None:
    """The companion that takes over a legacy job, or ``None`` to leave it."""
    owner = job.owner
    if owner.kind == "partner":
        # ``directory.get`` only knows partners marked ``is_companion``.
        return directory.get(str(owner.partner_id or ""))
    if owner.kind == "chat":
        info = directory.for_user(str(owner.user_id or ""))
        if info is None and owner.is_admin:
            info = directory.for_user("")  # single-user installs leave owner_id empty
        return info
    return None


def migrate_cron_jobs(
    *, apply: bool = False, scheduler: Any = None, cron_service: Any = None
) -> MigrationReport:
    """Move chat/partner cron reminders of users with a companion into B."""
    if scheduler is None:
        from deeptutor.services.companion.module_service import get_scheduler

        scheduler = get_scheduler()
    if cron_service is None:
        from deeptutor.services.cron import get_cron_service

        cron_service = get_cron_service()
    report = MigrationReport(applied=apply)
    default_tz = server_timezone()
    for job in cron_service.list_jobs():
        if job.owner.kind not in ("chat", "partner") or not job.enabled:
            continue
        info = _companion_for_job(job, scheduler.directory)
        if info is None:
            continue
        row = {"job_id": job.id, "name": job.name, "companion_id": info.companion_id}
        origin = f"cron:{job.id}"
        if scheduler.agreements.find_by_origin(origin) is not None:
            report.already.append(row)
            if apply:
                cron_service.cancel_job(job.id)
            continue
        try:
            schedule = cron_schedule_to_agreement(job.schedule, default_tz)
        except ValueError as exc:
            report.manual.append({**row, "reason": str(exc)})
            continue
        spec = AgreementSpec(content=job.message or job.name, schedule=schedule)
        if not apply:
            report.migrated.append({**row, "schedule": schedule.kind})
            continue
        result = scheduler.agreements.create(
            info.user_id, spec, "migrated", companion_id=info.companion_id, origin_ref=origin
        )
        if result.status in ("created", "exists"):
            cron_service.cancel_job(job.id)
            report.migrated.append({**row, "agreement_id": result.agreement.agreement_id})
        else:
            report.manual.append({**row, "reason": result.error})
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Migrate cron reminders to companion agreements")
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    args = parser.parse_args(argv)
    report = migrate_cron_jobs(apply=args.apply)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "MigrationReport",
    "cron_schedule_to_agreement",
    "migrate_cron_jobs",
    "route_companion_cron_job",
]

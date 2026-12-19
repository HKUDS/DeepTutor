from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from deeptutor.services.companion.companions import CompanionInfo, StaticCompanionDirectory
from deeptutor.services.companion.mocks import MockCandidate, MockDelivery
from deeptutor.services.companion.runtime import CompanionScheduler
from deeptutor.services.companion.store import CompanionStore

TZ = "Asia/Shanghai"


def local_ms(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(TZ)).timestamp() * 1000)


@dataclass
class Clock:
    now: int

    def __call__(self) -> int:
        return self.now

    def advance(self, *, minutes: float = 0, hours: float = 0) -> None:
        self.now += int((minutes * 60 + hours * 3600) * 1000)


@dataclass
class Harness:
    clock: Clock
    candidate: MockCandidate
    delivery: MockDelivery
    scheduler: CompanionScheduler


@pytest.fixture
def clock() -> Clock:
    # Monday 2026-12-07 10:00 Shanghai: outside the default 23:00–08:00 quiet hours.
    return Clock(local_ms(2026, 12, 7, 10))


@pytest.fixture
def harness(tmp_path, clock: Clock) -> Harness:
    candidate = MockCandidate()
    delivery = MockDelivery(cap=5)
    scheduler = CompanionScheduler(
        CompanionStore(tmp_path / "companion.sqlite3"),
        StaticCompanionDirectory([CompanionInfo("c1", "u1", daily_cap=5)]),
        candidate=candidate,
        delivery=lambda: delivery,
        now_ms=clock,
        default_timezone=lambda: TZ,
    )
    return Harness(clock, candidate, delivery, scheduler)

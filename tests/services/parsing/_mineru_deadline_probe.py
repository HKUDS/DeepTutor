"""Drive the local MinerU deadline loop without starting a subprocess."""

from collections.abc import Callable
from contextlib import contextmanager
import math
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from deeptutor.services.parsing import progress
from deeptutor.services.parsing.engines.mineru import local

# Real wall-clock ceiling for one probe run. Healthy runs finish in ~3s, so
# this only fires when production stopped calling the harness clock; without
# it such a loop would spin until the CI job's own limit. The probe module's
# ``time`` is the real one: only ``local.time`` is monkeypatched.
_REAL_BACKSTOP_SECONDS = 120.0


class FakeClock:
    # A nonzero origin exercises elapsed-time calculation. Summing the sleeps
    # without cumulative drift allows a poll to land exactly on a 2s deadline.
    _START = 8.0

    def __init__(self) -> None:
        self._sleeps: list[float] = []
        self._now = self._START
        self.elapsed_before_last_sleep = 0.0

    @property
    def elapsed(self) -> float:
        return self._now - self._START

    def monotonic(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self.elapsed_before_last_sleep = self.elapsed
        self._sleeps.append(seconds)
        self._now = self._START + math.fsum(self._sleeps)


def run_deadline_probe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    configured_timeout: float,
    exit_after: float | None = None,
    on_output: Callable[[str], None] | None = None,
) -> tuple[local.LocalParseResult, FakeClock]:
    clock = FakeClock()
    source = tmp_path / "lesson.pdf"
    source.write_bytes(b"controlled fixture")

    @contextmanager
    def fake_cli_process(cmd, log_path, env):
        log_path.touch()
        polls = 0
        _real_backstop = time.monotonic() + _REAL_BACKSTOP_SECONDS

        def poll() -> int | None:
            nonlocal polls
            polls += 1
            # Bound on virtual time so the cap does not couple to the
            # production poll interval. A real-time ceiling stays alongside it
            # because the virtual clock only advances inside a monkeypatched
            # ``sleep``: if production stops calling it the virtual deadline
            # never arrives and this loop would spin forever.
            if clock.elapsed > 4 * configured_timeout:
                raise AssertionError(
                    f"harness bound exceeded after {polls} polls "
                    f"({clock.elapsed:.1f}s virtual, deadline {configured_timeout:g}s)"
                )
            if time.monotonic() > _real_backstop:
                raise AssertionError(
                    f"probe exceeded its {_REAL_BACKSTOP_SECONDS:g}s wall-clock ceiling "
                    f"after {polls} polls ({clock.elapsed:.1f}s virtual); the loop is no "
                    "longer calling the harness clock"
                )
            if on_output is not None:
                # The loop reads this line on its next pass.
                with log_path.open("a", encoding="utf-8") as output:
                    output.write("still running\n")
            if exit_after is not None and clock.elapsed >= exit_after:
                return 0
            return None

        yield SimpleNamespace(poll=poll)

    monkeypatch.setattr(local, "cli_process", fake_cli_process)
    monkeypatch.setattr(local, "time", clock)
    monkeypatch.setattr(progress, "current_run", lambda: None)
    monkeypatch.setenv("MINERU_TASK_RESULT_TIMEOUT_SECONDS", "5")

    result = local.parse_document_with_mineru_result(
        source,
        tmp_path / "out",
        cli_command="fixture-mineru",
        extra_env={"MINERU_TASK_RESULT_TIMEOUT_SECONDS": f"{configured_timeout:g}"},
        on_output=on_output,
    )
    return result, clock

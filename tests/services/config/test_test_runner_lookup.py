"""``ConfigTestRunner`` lookups must not raise for an unknown run id.

Runs live in memory only. A restart, or a Settings page that reconnects with an
id from an earlier process, asks for a run the runner no longer has; that is a
normal outcome, not a crash.
"""

from __future__ import annotations

import contextvars

import pytest

from deeptutor.services.config import test_runner as test_runner_module
from deeptutor.services.config.test_runner import ConfigTestRunner


class _NoThread:
    """Keep ``start`` from launching the real probing thread."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def start(self) -> None:
        pass


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> ConfigTestRunner:
    monkeypatch.setattr(test_runner_module.threading, "Thread", _NoThread)
    return ConfigTestRunner()


def test_get_unknown_run_returns_none(runner: ConfigTestRunner) -> None:
    assert runner.get("llm-never-started") is None


def test_get_started_run_returns_it(runner: ConfigTestRunner) -> None:
    run = runner.start("llm", catalog={})

    assert runner.get(run.id) is run


def test_cancel_unknown_run_reports_false(runner: ConfigTestRunner) -> None:
    assert runner.cancel("llm-never-started") is False


def test_cancel_known_run_sets_flag_and_reports_true(runner: ConfigTestRunner) -> None:
    run = runner.start("llm", catalog={})

    assert runner.cancel(run.id) is True
    assert run.cancelled


class _RecordingThread:
    """Capture the worker target instead of running it."""

    instances: list["_RecordingThread"] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.target = kwargs.get("target")
        self.args = kwargs.get("args", ())
        _RecordingThread.instances.append(self)

    def start(self) -> None:
        pass


def test_start_propagates_caller_context_to_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Owner-scoped lookups in the worker must see the triggering user.

    ``start`` spawns a thread, which does not inherit ``ContextVar`` values
    on its own; without propagation the worker resolves credentials for the
    local-admin fallback instead of the authenticated caller (issue #4133).
    """
    _RecordingThread.instances = []
    monkeypatch.setattr(test_runner_module.threading, "Thread", _RecordingThread)
    runner = ConfigTestRunner()
    seen: list[str | None] = []
    monkeypatch.setattr(runner, "_run_sync", lambda run, catalog: seen.append(_OWNER.get()))

    for owner in ("u_admin", "u_guest"):
        token = _OWNER.set(owner)
        try:
            runner.start("llm", catalog={"owner": owner})
        finally:
            _OWNER.reset(token)

    for thread in reversed(_RecordingThread.instances):
        thread.target(*thread.args)
        assert _OWNER.get() is None
    assert seen == ["u_guest", "u_admin"]


_OWNER: contextvars.ContextVar[str | None] = contextvars.ContextVar("test_owner", default=None)

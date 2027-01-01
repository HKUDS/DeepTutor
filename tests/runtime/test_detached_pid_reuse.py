"""Detached launcher state must not trust a PID that the OS has recycled."""

from __future__ import annotations

from pathlib import Path
import time
from types import SimpleNamespace

import psutil
import pytest

from deeptutor.runtime import launcher


def _use_create_time(monkeypatch: pytest.MonkeyPatch, factory) -> None:
    class _Process:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def create_time(self) -> float:
            result = factory(self.pid)
            if isinstance(result, BaseException):
                raise result
            return float(result)

    monkeypatch.setattr(psutil, "Process", _Process)


def _patch_common(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    is_alive=lambda _pid: True,
    spawned_pid: int = 5555,
):
    popen_calls: list[tuple[tuple, dict]] = []
    logs: list[str] = []

    def fake_popen(*args, **kwargs):
        popen_calls.append((args, kwargs))
        return SimpleNamespace(pid=spawned_pid)

    monkeypatch.setattr(launcher, "_is_pid_alive", is_alive)
    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(launcher, "_log", logs.append)
    monkeypatch.setattr(launcher, "get_runtime_home", lambda _home=None: tmp_path)
    monkeypatch.setattr(launcher, "validate_runtime_home", lambda _home: None)
    monkeypatch.setattr(launcher, "resolve_language", lambda: "en")
    return popen_calls, logs


def _write_state(tmp_path: Path, **extra) -> None:
    paths = launcher._detached_launcher_paths(tmp_path)
    payload = {
        "version": 1,
        "token": "old-token",
        "pid": 4242,
        "status": "ready",
        "started_at": 1_000.0,
    }
    payload.update(extra)
    launcher._write_detached_state(paths, payload)


def test_launch_detached_starts_when_recorded_pid_was_recycled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    popen_calls, logs = _patch_common(monkeypatch, tmp_path)
    _use_create_time(monkeypatch, lambda _pid: 4_000.0)  # Process born after started_at.
    _write_state(tmp_path)

    launcher._launch_detached(tmp_path, dev=False, open_browser=False)

    assert len(popen_calls) == 1
    state = launcher._read_detached_state(launcher._detached_launcher_paths(tmp_path))
    assert state is not None
    assert state["pid"] == 5555
    assert state["token"] != "old-token"
    assert not any("already running" in line for line in logs)


@pytest.mark.parametrize("create_time", [999.0, 1_000.0, 1_000.9])
def test_launch_detached_still_recognizes_matching_live_launcher(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    create_time: float,
) -> None:
    popen_calls, logs = _patch_common(monkeypatch, tmp_path)
    _use_create_time(monkeypatch, lambda _pid, value=create_time: value)
    _write_state(tmp_path)

    launcher._launch_detached(tmp_path, dev=False, open_browser=False)

    assert popen_calls == []
    assert any("already running" in line for line in logs)
    state = launcher._read_detached_state(launcher._detached_launcher_paths(tmp_path))
    assert state is not None and state["token"] == "old-token"


def test_stop_cleans_recycled_pid_state_without_waiting_for_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _patch_common(monkeypatch, tmp_path, is_alive=lambda _pid: True)
    _use_create_time(monkeypatch, lambda _pid: 4_000.0)
    _write_state(tmp_path)
    paths = launcher._detached_launcher_paths(tmp_path)

    started = time.monotonic()
    result = launcher.stop(tmp_path, timeout=0.3)
    elapsed = time.monotonic() - started

    assert result is False
    assert elapsed < 0.25
    assert not paths.state.exists()
    assert not paths.stop.exists()


def test_stop_finishes_if_recorded_pid_is_reused_during_shutdown(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = launcher._detached_launcher_paths(tmp_path)
    _patch_common(monkeypatch, tmp_path, is_alive=lambda _pid: True)
    # The real launcher exits on request, and its PID is immediately reused by
    # an unrelated process that stays alive; _is_pid_alive therefore stays True.
    _use_create_time(
        monkeypatch,
        lambda _pid: 999.8 if not paths.stop.exists() else 4_000.0,
    )
    _write_state(tmp_path, token="live-token")

    assert launcher.stop(tmp_path, timeout=0.3) is True
    assert not paths.state.exists()
    assert not paths.stop.exists()


def test_stop_still_stops_matching_live_launcher(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = launcher._detached_launcher_paths(tmp_path)
    _patch_common(
        monkeypatch,
        tmp_path,
        is_alive=lambda _pid: not paths.stop.exists(),
    )
    _use_create_time(monkeypatch, lambda _pid: 999.8)
    _write_state(tmp_path, token="live-token")

    assert launcher.stop(tmp_path, timeout=1.0) is True
    assert not paths.state.exists()
    assert not paths.stop.exists()


@pytest.mark.parametrize(
    "overrides",
    [
        {},  # Legacy state file without started_at at all.
        {"started_at": None},
        {"started_at": 0},
        {"started_at": True},
        {"started_at": "unknown"},
    ],
)
@pytest.mark.parametrize("alive", [True, False])
def test_legacy_or_missing_start_time_keeps_pid_only_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    overrides: dict[str, object],
    alive: bool,
) -> None:
    popen_calls, _logs = _patch_common(
        monkeypatch, tmp_path, is_alive=lambda _pid, value=alive: value
    )
    _use_create_time(monkeypatch, lambda _pid: 4_000.0)
    paths = launcher._detached_launcher_paths(tmp_path)
    state: dict[str, object] = {
        "version": 1,
        "token": "old-token",
        "pid": 4242,
        "status": "ready",
    }
    state.update(overrides)
    launcher._write_detached_state(paths, state)

    launcher._launch_detached(tmp_path, dev=False, open_browser=False)

    assert (len(popen_calls) == 1) is (not alive)


@pytest.mark.parametrize(
    "exc,expected_alive",
    [
        (psutil.AccessDenied(4242), True),
        (psutil.NoSuchProcess(4242), False),
    ],
)
def test_psutil_inspection_errors_are_handled_conservatively(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    exc: Exception,
    expected_alive: bool,
) -> None:
    popen_calls, _logs = _patch_common(monkeypatch, tmp_path, is_alive=lambda _pid: True)
    _use_create_time(monkeypatch, lambda _pid, error=exc: error)
    _write_state(tmp_path)

    state = launcher._read_detached_state(launcher._detached_launcher_paths(tmp_path))
    assert launcher._detached_process_alive(state) is expected_alive

    launcher._launch_detached(tmp_path, dev=False, open_browser=False)
    assert (len(popen_calls) == 1) is (not expected_alive)


def test_empty_or_unusable_state_is_not_alive() -> None:
    for state in (None, {}, {"pid": "abc"}, {"pid": 0}, {"pid": True}):
        assert launcher._detached_process_alive(state) is False

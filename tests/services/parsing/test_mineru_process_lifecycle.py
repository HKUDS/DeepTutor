"""MinerU CLI lifecycle regression checks without MinerU/model downloads."""

from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil
import pytest

from deeptutor.services.parsing import progress
from deeptutor.services.parsing.engines.mineru import local

from ._mineru_deadline_probe import run_deadline_probe

CLEANUP_OBSERVATION_SECONDS = 20.0
# Once child.pid appears, the parent only has to notice the configured 1.2s
# deadline and settle a fixture that polls its own stop file. Measured on this
# machine: a healthy run costs ~1.2s here and ~3s for the whole test, injected
# mid-loop stalls of 7.0s still pass while 7.8s fail, and 8s before the
# decision fails. The budget is therefore a real ceiling on cleanup latency,
# not generous headroom: adding 4s to each of production's own 5s allowances
# fails it. It is a stopgap, not a wall-clock guarantee -- see the discussion
# on #3126 about an external per-test timeout.
POST_MARKER_BUDGET_SECONDS = 8.0
CHILD_LIFETIME_SECONDS = 4 * CLEANUP_OBSERVATION_SECONDS


def _await_settled(pid: int, timeout: float = 0.25) -> bool:
    """Wait for signal delivery. An exited process can still await reaping."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            status = psutil.Process(pid).status()
        except psutil.NoSuchProcess:
            return True
        except psutil.AccessDenied:
            pass
        else:
            if status in {psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD}:
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


def _await_marker(path: Path, *, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists():
        if time.monotonic() >= deadline:
            raise AssertionError(f"the fixture did not publish {path} within {timeout:g}s")
        time.sleep(0.02)


@pytest.fixture
def owned_child(tmp_path):
    """Publish readiness atomically and let teardown stop even an unrecorded child."""
    pid_file = tmp_path / "child.pid"
    stop_file = tmp_path / "stop-child"
    child_code = (
        "import pathlib,time\n"
        f"stop = pathlib.Path({str(stop_file)!r})\n"
        f"deadline = time.monotonic() + {CHILD_LIFETIME_SECONDS}\n"
        "while not stop.exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.05)\n"
    )
    spawn_code = (
        f"c=subprocess.Popen([sys.executable,'-c',{child_code!r}], "
        "stdout=sys.stdout, stderr=sys.stderr); "
        f"marker=pathlib.Path({str(pid_file)!r}); "
        "tmp=marker.with_suffix('.tmp'); tmp.write_text(str(c.pid),encoding='utf-8'); "
        "tmp.rename(marker); "
    )

    try:
        yield spawn_code, pid_file
    finally:
        stop_file.touch()
        if pid_file.exists():
            pid = int(pid_file.read_text(encoding="utf-8"))
            assert _await_settled(pid, timeout=5), (
                "Fixture child did not exit after the stop signal"
            )


def run_fixture(tmp_path, monkeypatch, code, run=None, idle=0.05, timeout=30, extra_env=None):
    source = tmp_path / "lesson.pdf"
    source.write_bytes(b"controlled fixture")
    popen = subprocess.Popen

    def spawn(cmd, **kwargs):
        if cmd[0] != sys.executable:
            return popen(cmd, **kwargs)
        output = cmd[cmd.index("-o") + 1]
        return popen([sys.executable, "-c", code, output], **kwargs)

    monkeypatch.setattr(local.subprocess, "Popen", spawn)
    monkeypatch.setattr(progress, "current_run", lambda: run or SimpleNamespace(check=lambda: None))
    monkeypatch.setattr(local, "_LOCAL_PARSE_IDLE_TIMEOUT_SECONDS", idle)
    monkeypatch.setattr(local, "_LOCAL_PARSE_TIMEOUT_SECONDS", timeout)
    monkeypatch.delenv("MINERU_TASK_RESULT_TIMEOUT_SECONDS", raising=False)
    started = time.monotonic()
    result = local.parse_document_with_mineru_result(
        source,
        tmp_path / "out",
        cli_command=sys.executable,
        extra_env=extra_env,
    )
    return result, time.monotonic() - started


def test_quiet_inference_is_not_killed_for_log_silence(tmp_path, monkeypatch):
    """A child that writes nothing for a while is not a stall.

    The assertion is about the *idle* threshold (0.05s here), not about wall
    clock: the child sleeps 0.7s and then publishes. Bound generously, because a
    contended runner can take several seconds to start an interpreter — the old
    ``elapsed < 2`` left roughly 2x headroom over the local 0.9s and failed on CI.
    """
    code = (
        "import sys,time,pathlib; time.sleep(0.7); "
        "p=pathlib.Path(sys.argv[1]); (p/'lesson.md').write_text('# parsed',encoding='utf-8')"
    )
    result, elapsed = run_fixture(tmp_path, monkeypatch, code)
    assert result.ok, result
    assert elapsed < 15, f"parse took {elapsed:.1f}s; expected near-immediate success"


@pytest.mark.parametrize("configured", [1.2, 1.25, 2.0])
def test_explicit_client_timeout_also_bounds_parent_runtime(tmp_path, monkeypatch, configured):
    """Stop at the first poll at or beyond the configured deadline."""
    result, clock = run_deadline_probe(monkeypatch, tmp_path, configured_timeout=configured)

    assert result.reason is local.LocalParseReason.TIMEOUT, result.detail
    assert f"{configured:g} seconds" in result.detail
    assert clock.elapsed_before_last_sleep < configured <= clock.elapsed


def test_deadline_measures_from_the_loop_start_not_the_last_output(tmp_path, monkeypatch):
    configured = 2.0
    output: list[str] = []
    result, clock = run_deadline_probe(
        monkeypatch, tmp_path, configured_timeout=configured, on_output=output.append
    )

    assert output
    assert result.reason is local.LocalParseReason.TIMEOUT, result.detail
    assert clock.elapsed_before_last_sleep < configured <= clock.elapsed


def test_cli_can_exit_before_the_configured_deadline(tmp_path, monkeypatch):
    configured = 1.2
    exit_after = 0.8
    result, clock = run_deadline_probe(
        monkeypatch, tmp_path, configured_timeout=configured, exit_after=exit_after
    )

    # The fixture exits normally and produces no artifacts.
    assert result.reason is local.LocalParseReason.NO_ARTIFACTS, result.detail
    assert exit_after <= clock.elapsed < configured


def test_parent_exit_does_not_wait_for_descendant_stdout(tmp_path, monkeypatch, owned_child):
    spawn_child, pid_file = owned_child
    code = (
        "import sys,subprocess,pathlib; p=pathlib.Path(sys.argv[1]); "
        + spawn_child
        + "(p/'lesson.md').write_text('# parsed',encoding='utf-8')"
    )
    unrelated = subprocess.Popen(
        [sys.executable, "-c", f"import time; time.sleep({2 * CHILD_LIFETIME_SECONDS})"]
    )
    try:
        result, elapsed = run_fixture(tmp_path, monkeypatch, code, idle=10)

        assert result.ok, result
        # The descendant holds the inherited streams open beyond this budget.
        assert elapsed < CLEANUP_OBSERVATION_SECONDS, (
            f"parse took {elapsed:.1f}s while the descendant could hold stdout open "
            f"for {CHILD_LIFETIME_SECONDS:g}s"
        )
        child = int(pid_file.read_text(encoding="utf-8"))
        assert _await_settled(child), "Owned child survived cleanup"
        assert unrelated.poll() is None, "Cleanup touched an unrelated process"
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)


@pytest.mark.parametrize("cancelled", [False, True])
def test_deadline_and_cancellation_settle_the_owned_tree(
    tmp_path, monkeypatch, owned_child, cancelled
):
    """Exercise real tree cleanup after either kind of interruption."""
    spawn_child, pid_file = owned_child
    deadline_file = tmp_path / "deadline.txt"
    timeout = "1.2"
    code = (
        "import os,sys,subprocess,pathlib,time; "
        f"pathlib.Path({str(deadline_file)!r}).write_text("
        "os.environ['MINERU_TASK_RESULT_TIMEOUT_SECONDS'],encoding='utf-8'); "
        + spawn_child
        + f"time.sleep({CHILD_LIFETIME_SECONDS})"
    )

    first_marker_seen: list[float] = []

    def check():
        # Let the descendant start before interrupting the CLI. The fake-clock
        # cases cover deadline precision independently of this startup wait.
        _await_marker(pid_file, timeout=CLEANUP_OBSERVATION_SECONDS)
        if not first_marker_seen:
            first_marker_seen.append(time.monotonic())
        if cancelled:
            raise progress.IndexingCancelled("controlled cancellation")

    result, elapsed = run_fixture(
        tmp_path,
        monkeypatch,
        code,
        run=SimpleNamespace(check=check),
        extra_env={"MINERU_TASK_RESULT_TIMEOUT_SECONDS": timeout},
    )

    assert result.reason is (
        local.LocalParseReason.CANCELLED if cancelled else local.LocalParseReason.TIMEOUT
    ), result.detail
    assert elapsed < CLEANUP_OBSERVATION_SECONDS, f"parse took {elapsed:.1f}s"
    # The whole-run bound above is loose enough to hide a multi-second stall
    # around the deadline, which is the case this test exists for. Once the
    # fixture has published its pid, the parent only has to notice the
    # configured timeout and settle the tree.
    assert first_marker_seen, "the fixture never published child.pid"
    after_marker = time.monotonic() - first_marker_seen[0]
    assert after_marker < POST_MARKER_BUDGET_SECONDS, (
        f"parent took {after_marker:.1f}s after child.pid first appeared"
    )
    assert deadline_file.read_text(encoding="utf-8") == timeout
    child = int(pid_file.read_text(encoding="utf-8"))
    assert _await_settled(child), "Owned child survived cleanup"


def test_settled_rejects_a_running_child() -> None:
    """Both answers, with real processes: a live pid is not settled.

    The cleanup assertions above only ever see the settled answer, so without
    this they would keep passing if the helper lost its running/zombie
    distinction and the original flake came back.
    """
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        assert _await_settled(child.pid, timeout=0.05) is False
        child.kill()
        # Not reaped here: an unreaped kill is the zombie the flake was about.
        assert _await_settled(child.pid) is True
    finally:
        child.kill()
        child.wait(timeout=5)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_group_probe_distinguishes_live_and_unreaped_members():
    from deeptutor.services.parsing.engines.mineru._process import _process_group_alive

    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True
    )
    try:
        assert _process_group_alive(process.pid)
        process.kill()
        deadline = time.monotonic() + 2
        while psutil.Process(process.pid).status() != psutil.STATUS_ZOMBIE:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert not _process_group_alive(process.pid)
    finally:
        process.kill()
        process.wait(timeout=5)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_permission_error_never_confirms_group_cleanup(monkeypatch):
    from deeptutor.services.parsing.engines.mineru import _process

    def denied(*_args):
        raise PermissionError

    monkeypatch.setattr(_process.os, "killpg", denied)
    assert _process._process_group_alive(12345)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
@pytest.mark.parametrize("backend", ["darwin", "linux"])
@pytest.mark.parametrize("reaped", [True, False])
def test_empty_member_snapshot_rechecks_group_existence(monkeypatch, backend, reaped):
    """Distinguish a group reaped during enumeration from one hidden by it."""
    from deeptutor.services.parsing.engines.mineru import _process

    monkeypatch.setattr(_process, "sys", SimpleNamespace(platform=backend))
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True
    )
    snapshots = []

    def before_snapshot():
        snapshots.append(process.pid)
        if reaped:
            process.kill()
            process.wait(timeout=5)

    if backend == "darwin":
        original = subprocess.check_output

        def snapshot(*args, **kwargs):
            before_snapshot()
            return original(*args, **kwargs) if reaped else ""

        monkeypatch.setattr(_process.subprocess, "check_output", snapshot)
    else:
        original = psutil.process_iter

        def snapshot(*args, **kwargs):
            before_snapshot()
            return original(*args, **kwargs) if reaped else iter(())

        monkeypatch.setattr(psutil, "process_iter", snapshot)

    try:
        assert _process._process_group_alive(process.pid) is not reaped
        assert snapshots == [process.pid], "must exercise the signal/enumeration race"
    finally:
        process.kill()
        process.wait(timeout=5)


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin reports EPERM for zombie groups")
def test_cleanup_accepts_zombie_group_reaped_during_snapshot(tmp_path, monkeypatch):
    """Exercise real EPERM recovery without inventing a permission error."""
    from deeptutor.services.parsing.engines.mineru import _process

    snapshots = []
    original = subprocess.check_output
    process = None

    def snapshot(*args, **kwargs):
        snapshots.append(process.pid)
        # Reap the zombie only after the group's signal-0 probe. The real ps
        # snapshot then contains no members, and signal 0 will report ESRCH.
        process.wait(timeout=5)
        return original(*args, **kwargs)

    try:
        with _process.cli_process(
            [sys.executable, "-c", "import time; time.sleep(30)"], tmp_path / "child.log", {}
        ) as process:
            process.kill()
            assert _await_settled(process.pid, timeout=2)
            monkeypatch.setattr(_process.subprocess, "check_output", snapshot)
        assert snapshots == [process.pid]
    finally:
        if process is not None:
            process.kill()
            process.wait(timeout=5)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_unsettled_tree_is_reported_as_cleanup_failed(tmp_path, monkeypatch):
    """A tree that never settles gets its own reason and is not published (#2426).

    The probe is patched rather than the exception: ``_process_group_alive``
    answering "still alive" is exactly what a wedged tree looks like, so this
    runs the real settle loop, its real deadline and the real handler in
    ``local.py``. Injecting ``ProcessTreeNotSettled`` from the context manager,
    as an earlier attempt did, would skip all three.

    Driving it with a real unkillable child is not practical: ``SIGKILL`` cannot
    be blocked, so a genuine process would settle in practice. The loop is
    therefore exercised here, and the "can a tree really hang" question stays
    open — stated in the PR rather than implied by a green test.
    """
    from deeptutor.services.parsing.engines.mineru import _process

    monkeypatch.setattr(_process, "_PROCESS_SETTLE_SECONDS", 0.2)
    monkeypatch.setattr(_process, "_process_group_alive", lambda _pgid: True)

    result, elapsed = run_fixture(
        tmp_path,
        monkeypatch,
        "import pathlib,sys; p=pathlib.Path(sys.argv[1]); "
        "(p/'lesson.md').write_text('# parsed',encoding='utf-8')",
        idle=10,
    )

    assert not result.ok
    assert result.reason is local.LocalParseReason.CLEANUP_FAILED, result.reason
    assert "ProcessTreeNotSettled" in result.detail
    # A deliberately short deadline, so the poll ends instead of waiting 5s.
    assert elapsed < 3
    # Publication is withheld: the attempt was never renamed into the visible
    # location, so a late write cannot land in a result a caller already has.
    assert not (tmp_path / "out" / "lesson").exists()
    (state_file,) = (tmp_path / "out").glob(".mineru-attempt-*/state.json")
    assert '"cleanup_failed"' in state_file.read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_other_failures_keep_reporting_exception(tmp_path, monkeypatch):
    """The new reason is narrow: an unrelated failure is still ``EXCEPTION``."""

    def boom(*_args, **_kwargs):
        raise ValueError("something else broke")

    # ``local`` binds ``cli_process`` at import, so patch it there rather than
    # in ``_process``.
    monkeypatch.setattr(local, "cli_process", boom)

    result, _ = run_fixture(tmp_path, monkeypatch, "import time; time.sleep(0.1)")

    assert not result.ok
    assert result.reason is local.LocalParseReason.EXCEPTION, result.reason


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_settled_tree_still_publishes(tmp_path, monkeypatch):
    """The normal path is untouched: a settling tree publishes and succeeds."""
    from deeptutor.services.parsing.engines.mineru import _process

    calls: list[int] = []

    def settles(pgid: int) -> bool:
        calls.append(pgid)
        return False  # First poll: already empty.

    monkeypatch.setattr(_process, "_process_group_alive", settles)

    result, elapsed = run_fixture(
        tmp_path,
        monkeypatch,
        "import pathlib,sys; p=pathlib.Path(sys.argv[1]); "
        "(p/'lesson.md').write_text('# parsed',encoding='utf-8')",
        idle=10,
    )

    assert result.ok, result
    assert calls, "the settle probe must be consulted even when it clears at once"
    assert (tmp_path / "out" / "lesson" / "lesson.md").read_text() == "# parsed"
    assert elapsed < 3

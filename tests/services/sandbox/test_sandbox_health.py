"""Regression tests for SandboxService health caching, self-healing, and concurrency."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest

import deeptutor.services.sandbox.backends as backends_module
from deeptutor.services.sandbox.backends import (
    BwrapBackend,
    RestrictedSubprocessBackend,
    RunnerSidecarBackend,
)
from deeptutor.services.sandbox.config import SandboxSettings
import deeptutor.services.sandbox.service as service_module
from deeptutor.services.sandbox.service import (
    SandboxService,
    exec_capability_available,
    get_sandbox_service,
    reset_sandbox_service,
)
from deeptutor.services.sandbox.spec import ExecRequest, ExecResult, IsolationLevel


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


class _StubRunner(RunnerSidecarBackend):
    """RunnerSidecarBackend subclass that overrides health() while keeping exec() intact."""

    def __init__(
        self,
        health_fn: Callable[[], Any],
        *,
        base_url: str = "http://sandbox-runner:8900",
    ) -> None:
        super().__init__(base_url)
        self._health_fn = health_fn
        self.health_calls = 0

    async def health(self) -> tuple[bool, str]:
        self.health_calls += 1
        result = self._health_fn()
        if asyncio.iscoroutine(result):
            return await result
        return result


def _patch_httpx_post(
    monkeypatch: pytest.MonkeyPatch,
    post_fn: Callable[..., Any],
) -> None:
    class _FakeAsyncClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def post(self, url: str, json: dict[str, Any]) -> Any:
            result = post_fn(url, json)
            if asyncio.iscoroutine(result):
                return await result
            return result

    monkeypatch.setattr(backends_module.httpx, "AsyncClient", _FakeAsyncClient)


def _http_response(status_code: int, payload: dict[str, Any] | None = None) -> httpx.Response:
    request = httpx.Request("POST", "http://sandbox-runner:8900/exec")
    if payload is None:
        return httpx.Response(status_code, request=request, text="error")
    return httpx.Response(status_code, request=request, json=payload)


# ── TTL boundaries, self-healing, slow probes, thundering herd ─────────────


@pytest.mark.asyncio
async def test_runner_negative_cache_self_heals_at_exact_ttl_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T1: unhealthy runner stays cached for < ttl and re-probes at elapsed == ttl."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    outcomes = iter([(False, "runner unreachable"), (True, "runner reachable")])
    runner = _StubRunner(lambda: next(outcomes))
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900"),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    assert await svc.isolation_level() is IsolationLevel.OFF
    assert runner.health_calls == 1

    clock.advance(4.999)
    assert await svc.isolation_level() is IsolationLevel.OFF
    assert runner.health_calls == 1

    # Exact boundary: elapsed == 5.0 expires negative cache and self-heals.
    clock.advance(0.001)
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 2


@pytest.mark.asyncio
async def test_runner_positive_cache_expires_at_exact_ttl_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T2: healthy runner stays cached for < ttl and re-probes at elapsed == ttl."""
    clock = _FakeClock(200.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    outcomes = iter([(True, "runner reachable"), (False, "runner unreachable")])
    runner = _StubRunner(lambda: next(outcomes))
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900"),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

    clock.advance(59.999)
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

    clock.advance(0.001)
    assert await svc.isolation_level() is IsolationLevel.OFF
    assert runner.health_calls == 2


@pytest.mark.asyncio
async def test_slow_unhealthy_probe_timestamps_at_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T3: probe taking longer than unhealthy_ttl_s must not expire immediately for waiters."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_health() -> tuple[bool, str]:
        entered.set()
        await asyncio.wait_for(release.wait(), timeout=2.0)
        clock.advance(8.0)  # probe duration > unhealthy_ttl_s (5.0)
        return False, "runner unreachable: ConnectTimeout"

    runner = _StubRunner(slow_health)
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900"),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    first = asyncio.create_task(svc.isolation_level())
    await asyncio.wait_for(entered.wait(), timeout=2.0)
    second = asyncio.create_task(svc.isolation_level())
    await asyncio.sleep(0)

    release.set()
    levels = await asyncio.wait_for(asyncio.gather(first, second), timeout=2.0)
    assert levels == [IsolationLevel.OFF, IsolationLevel.OFF]
    assert runner.health_calls == 1

    # Negative cache lasts 5s from completion (108 -> 113).
    clock.advance(4.5)
    assert await svc.isolation_level() is IsolationLevel.OFF
    assert runner.health_calls == 1


@pytest.mark.asyncio
async def test_concurrent_ttl_expiry_triggers_single_reprobe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Thundering herd prevention: concurrent callers after TTL expiry run one probe."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    gate = asyncio.Event()
    call_count = 0

    async def health() -> tuple[bool, str]:
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            await asyncio.wait_for(gate.wait(), timeout=2.0)
        return True, "runner reachable"

    runner = _StubRunner(health)
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900"),
        healthy_ttl_s=10.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

    clock.advance(10.0)
    tasks = [asyncio.create_task(svc.isolation_level()) for _ in range(8)]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.wait_for(asyncio.gather(*tasks), timeout=2.0)

    assert all(level is IsolationLevel.SYSTEM for level in results)
    assert runner.health_calls == 2


# ── Transport vs non-transport classification ──────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: httpx.ConnectError("connection refused"),
        lambda: httpx.ReadTimeout("read timed out"),
        lambda: httpx.HTTPStatusError(
            "server error",
            request=httpx.Request("POST", "http://sandbox-runner:8900/exec"),
            response=_http_response(503),
        ),
        lambda: httpx.HTTPStatusError(
            "internal error",
            request=httpx.Request("POST", "http://sandbox-runner:8900/exec"),
            response=_http_response(500),
        ),
    ],
)
async def test_runner_transport_and_5xx_errors_invalidate_positive_cache(
    monkeypatch: pytest.MonkeyPatch,
    exc_factory: Callable[[], Exception],
) -> None:
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    outcomes = iter([(True, "runner reachable"), (False, "runner unreachable")])
    runner = _StubRunner(lambda: next(outcomes))
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900"),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    def fail_post(_url: str, _json: dict[str, Any]) -> Any:
        raise exc_factory()

    _patch_httpx_post(monkeypatch, fail_post)

    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

    result = await svc.run(ExecRequest(command="echo hi"), user_id="u1")
    assert type(result) is ExecResult
    assert result.error.startswith("runner unavailable:")

    # Cache was invalidated immediately without waiting for healthy_ttl_s.
    assert await svc.isolation_level() is IsolationLevel.OFF
    assert runner.health_calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "post_behavior",
    [
        # Non-zero exit code
        lambda _u, _j: _http_response(200, {"stdout": "", "stderr": "boom", "exit_code": 2}),
        # Runner-reported command timeout
        lambda _u, _j: _http_response(200, {"exit_code": 124, "timed_out": True, "error": ""}),
        # T7: HTTP 200 validation error
        lambda _u, _j: _http_response(200, {"error": "workdir outside allowed roots"}),
        # T8: HTTP 200 error whose text mimics the transport prefix
        lambda _u, _j: _http_response(200, {"error": "runner unavailable: invalid request"}),
        # HTTP 400 and 413 client errors
        lambda _u, _j: _http_response(400),
        lambda _u, _j: _http_response(413),
        # T9: Non-transport HTTPX error (DecodingError)
        lambda _u, _j: (_ for _ in ()).throw(httpx.DecodingError("bad gzip")),
    ],
)
async def test_non_transport_outcomes_do_not_invalidate_health_cache(
    monkeypatch: pytest.MonkeyPatch,
    post_behavior: Callable[[str, dict[str, Any]], Any],
) -> None:
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    runner = _StubRunner(lambda: (True, "runner reachable"))
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900"),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner
    _patch_httpx_post(monkeypatch, post_behavior)

    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

    result = await svc.run(ExecRequest(command="echo hi"), user_id="u1")
    assert type(result) is ExecResult

    # Health cache remains fresh; no extra probe occurs.
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1


@pytest.mark.asyncio
async def test_runner_subclass_overriding_exec_uses_overridden_exec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Custom RunnerSidecarBackend subclasses overriding exec() keep working as before."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    class CustomRunner(RunnerSidecarBackend):
        def __init__(self) -> None:
            super().__init__("http://sandbox-runner:8900")
            self.exec_calls = 0
            self.health_calls = 0

        async def health(self) -> tuple[bool, str]:
            self.health_calls += 1
            return True, "ok"

        async def exec(self, request: ExecRequest) -> ExecResult:
            self.exec_calls += 1
            return ExecResult(stdout="custom-exec", exit_code=0)

    runner = CustomRunner()
    svc = SandboxService(SandboxSettings(runner_url="http://sandbox-runner:8900"))
    svc._backend = runner

    result = await svc.run(ExecRequest(command="echo hi"), user_id="u1")
    assert result.stdout == "custom-exec"
    assert runner.exec_calls == 1
    assert runner.health_calls == 1


# ── Generation races (T4, T5, T6) ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_stale_exec_failure_does_not_clobber_newer_successful_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T4: old exec failing after a newer probe completed must leave new healthy cache intact."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    exec_started = asyncio.Event()
    release_exec = asyncio.Event()

    async def slow_failing_post(_url: str, _json: dict[str, Any]) -> Any:
        exec_started.set()
        await asyncio.wait_for(release_exec.wait(), timeout=2.0)
        raise httpx.ConnectError("stale connection dropped")

    _patch_httpx_post(monkeypatch, slow_failing_post)

    runner = _StubRunner(lambda: (True, "runner reachable"))
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900"),
        healthy_ttl_s=10.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    # Establish healthy cache at generation G and start an execution.
    exec_task = asyncio.create_task(svc.run(ExecRequest(command="echo slow"), user_id="u1"))
    await asyncio.wait_for(exec_started.wait(), timeout=2.0)
    assert runner.health_calls == 1

    # Expire positive TTL and complete a newer healthy probe.
    clock.advance(10.0)
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 2

    # Now the older execution fails with a transport error.
    release_exec.set()
    result = await asyncio.wait_for(exec_task, timeout=2.0)
    assert result.error.startswith("runner unavailable:")

    # Newer healthy probe remains cached; no extra probe occurs.
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 2


@pytest.mark.asyncio
async def test_exec_failure_during_active_refresh_discards_stale_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T5: transport failure during an in-flight refresh probe must not be overwritten."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    exec_started = asyncio.Event()
    release_exec = asyncio.Event()
    refresh_started = asyncio.Event()
    release_refresh = asyncio.Event()

    async def failing_post(_url: str, _json: dict[str, Any]) -> Any:
        exec_started.set()
        await asyncio.wait_for(release_exec.wait(), timeout=2.0)
        raise httpx.ConnectError("runner died")

    _patch_httpx_post(monkeypatch, failing_post)

    probe_num = 0

    async def sequenced_health() -> tuple[bool, str]:
        nonlocal probe_num
        probe_num += 1
        if probe_num == 1:
            return True, "initial healthy"
        if probe_num == 2:
            refresh_started.set()
            await asyncio.wait_for(release_refresh.wait(), timeout=2.0)
            # Stale positive response obtained before the failure was observed.
            return True, "stale healthy"
        return False, "runner unreachable"

    runner = _StubRunner(sequenced_health)
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900"),
        healthy_ttl_s=10.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    # 1-2. Establish healthy runner and pause an in-flight execution.
    exec_task = asyncio.create_task(svc.run(ExecRequest(command="echo slow"), user_id="u1"))
    await asyncio.wait_for(exec_started.wait(), timeout=2.0)
    assert runner.health_calls == 1

    # 3-4. Expire TTL and start a refresh probe, pausing it mid-flight.
    clock.advance(10.0)
    refresh_task = asyncio.create_task(svc.isolation_level())
    await asyncio.wait_for(refresh_started.wait(), timeout=2.0)
    assert runner.health_calls == 2

    # 5-6. Execution fails with transport error -> invalidates & bumps generation.
    release_exec.set()
    result = await asyncio.wait_for(exec_task, timeout=2.0)
    assert result.error.startswith("runner unavailable:")
    assert svc._healthy is None

    # 7-10. Release stale refresh -> discarded, fresh post-failure probe runs and returns OFF.
    release_refresh.set()
    final_level = await asyncio.wait_for(refresh_task, timeout=2.0)
    assert final_level is IsolationLevel.OFF
    assert runner.health_calls == 3


@pytest.mark.asyncio
async def test_multiple_same_generation_exec_failures_cause_single_invalidation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T6: concurrent transport failures from the same generation trigger one recovery probe."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    both_started = asyncio.Event()
    release_both = asyncio.Event()
    started = 0

    async def failing_post(_url: str, _json: dict[str, Any]) -> Any:
        nonlocal started
        started += 1
        if started == 2:
            both_started.set()
        await asyncio.wait_for(release_both.wait(), timeout=2.0)
        raise httpx.ConnectError("runner down")

    _patch_httpx_post(monkeypatch, failing_post)

    outcomes = iter([(True, "healthy"), (False, "down")])
    runner = _StubRunner(lambda: next(outcomes))
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900", max_concurrent_per_user=4),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    t1 = asyncio.create_task(svc.run(ExecRequest(command="echo 1"), user_id="u1"))
    t2 = asyncio.create_task(svc.run(ExecRequest(command="echo 2"), user_id="u1"))
    await asyncio.wait_for(both_started.wait(), timeout=2.0)
    gen_before = svc._health_generation

    release_both.set()
    r1, r2 = await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2.0)
    assert r1.error.startswith("runner unavailable:")
    assert r2.error.startswith("runner unavailable:")
    assert svc._health_generation == gen_before + 1

    assert await svc.isolation_level() is IsolationLevel.OFF
    assert runner.health_calls == 2


# ── Fallback TOCTOU, static backend caching, cancellation ──────────────────


@pytest.mark.asyncio
async def test_concurrent_fallback_has_no_toctou_off_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Second caller entering _ensure_healthy during fallback probe must wait and see APPLICATION."""
    fallback_started = asyncio.Event()
    release_fallback = asyncio.Event()
    second_entered = asyncio.Event()

    class FailingBwrap(BwrapBackend):
        async def health(self) -> tuple[bool, str]:
            return False, "bwrap: RTM_NEWADDR denied"

    class SlowFallback(RestrictedSubprocessBackend):
        async def health(self) -> tuple[bool, str]:
            fallback_started.set()
            await asyncio.wait_for(release_fallback.wait(), timeout=2.0)
            return True, "ok"

    monkeypatch.setattr(service_module, "RestrictedSubprocessBackend", SlowFallback)

    svc = SandboxService(SandboxSettings(allow_subprocess=True))
    svc._backend = FailingBwrap()

    original_ensure = svc._ensure_healthy
    ensure_entries = 0

    async def tracked_ensure() -> bool:
        nonlocal ensure_entries
        ensure_entries += 1
        if ensure_entries == 2:
            second_entered.set()
        return await original_ensure()

    monkeypatch.setattr(svc, "_ensure_healthy", tracked_ensure)

    first = asyncio.create_task(svc.isolation_level())
    await asyncio.wait_for(fallback_started.wait(), timeout=2.0)

    # Launch second caller and prove it actually entered _ensure_healthy and blocked.
    second = asyncio.create_task(svc.isolation_level())
    await asyncio.wait_for(second_entered.wait(), timeout=2.0)
    await asyncio.sleep(0)
    assert not second.done(), "second caller observed intermediate False instead of waiting"

    release_fallback.set()
    levels = await asyncio.wait_for(asyncio.gather(first, second), timeout=2.0)
    assert levels == [IsolationLevel.APPLICATION, IsolationLevel.APPLICATION]
    assert isinstance(svc._backend, SlowFallback)


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback_raises", [False, True])
async def test_failed_fallback_retains_original_bwrap_error(
    monkeypatch: pytest.MonkeyPatch,
    fallback_raises: bool,
) -> None:
    """T17: fallback health failure or exception retains original bwrap error without partial state."""

    class FailingBwrap(BwrapBackend):
        async def health(self) -> tuple[bool, str]:
            return False, "bwrap: RTM_NEWADDR denied"

    class BrokenFallback(RestrictedSubprocessBackend):
        async def health(self) -> tuple[bool, str]:
            if fallback_raises:
                raise RuntimeError("fallback crashed")
            return False, "fallback broken"

    monkeypatch.setattr(service_module, "RestrictedSubprocessBackend", BrokenFallback)

    svc = SandboxService(SandboxSettings(allow_subprocess=True))
    bwrap = FailingBwrap()
    svc._backend = bwrap

    assert await svc.isolation_level() is IsolationLevel.OFF
    assert svc._backend is bwrap
    result = await svc.run(ExecRequest(command="echo hi"), user_id="u1")
    assert "RTM_NEWADDR" in result.error


@pytest.mark.asyncio
@pytest.mark.parametrize("healthy_result", [True, False])
async def test_bwrap_backend_never_reprobes_after_clock_advances(
    monkeypatch: pytest.MonkeyPatch,
    healthy_result: bool,
) -> None:
    """Static/local BwrapBackend must stay cached and never re-fork `bwrap true` on TTL."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    class CountingBwrap(BwrapBackend):
        def __init__(self) -> None:
            super().__init__()
            self.health_calls = 0

        async def health(self) -> tuple[bool, str]:
            self.health_calls += 1
            return healthy_result, "ok" if healthy_result else "no userns"

    bwrap = CountingBwrap()
    svc = SandboxService(
        SandboxSettings(allow_subprocess=False),
        healthy_ttl_s=1.0,
        unhealthy_ttl_s=1.0,
    )
    svc._backend = bwrap

    expected = IsolationLevel.SYSTEM if healthy_result else IsolationLevel.OFF
    assert await svc.isolation_level() is expected
    clock.advance(10_000.0)
    assert await svc.isolation_level() is expected
    assert bwrap.health_calls == 1


@pytest.mark.asyncio
async def test_unhealthy_runner_never_falls_back_after_ttl_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T13: even with allow_subprocess=True, an unhealthy runner never falls back locally."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    runner = _StubRunner(lambda: (False, "runner unreachable"))
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900", allow_subprocess=True),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    assert await svc.isolation_level() is IsolationLevel.OFF
    assert svc._backend is runner

    clock.advance(5.0)
    assert await svc.isolation_level() is IsolationLevel.OFF
    assert svc._backend is runner
    assert runner.health_calls == 2


@pytest.mark.asyncio
async def test_cancellation_during_exec_propagates_releases_quota_and_keeps_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T10: cancelling exec() must propagate, release quota, and not invalidate health."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    started = asyncio.Event()
    never = asyncio.Event()

    async def hanging_post(_url: str, _json: dict[str, Any]) -> Any:
        started.set()
        await never.wait()

    _patch_httpx_post(monkeypatch, hanging_post)

    runner = _StubRunner(lambda: (True, "runner reachable"))
    svc = SandboxService(
        SandboxSettings(runner_url="http://sandbox-runner:8900", max_concurrent_per_user=1),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner

    task = asyncio.create_task(svc.run(ExecRequest(command="sleep 60"), user_id="u1"))
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2.0)

    # Health stays cached (no re-probe) and quota slot was released.
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

    _patch_httpx_post(
        monkeypatch,
        lambda _u, _j: _http_response(200, {"stdout": "ok", "exit_code": 0}),
    )
    next_result = await svc.run(ExecRequest(command="echo ok"), user_id="u1")
    assert next_result.ok
    assert next_result.stdout == "ok"


@pytest.mark.asyncio
async def test_cancellation_during_health_probe_releases_lock_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T11: cancelling an in-flight health() probe releases lock without publishing state."""
    started = asyncio.Event()
    call_num = 0

    async def health() -> tuple[bool, str]:
        nonlocal call_num
        call_num += 1
        if call_num == 1:
            started.set()
            await asyncio.Event().wait()
        return True, "runner reachable"

    runner = _StubRunner(health)
    svc = SandboxService(SandboxSettings(runner_url="http://sandbox-runner:8900"))
    svc._backend = runner

    task = asyncio.create_task(svc.isolation_level())
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2.0)

    assert svc._healthy is None
    assert not svc._health_lock.locked()
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 2


@pytest.mark.asyncio
async def test_cancellation_during_fallback_leaves_no_intermediate_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T12: cancelling during fallback health probe must not publish intermediate False."""
    started = asyncio.Event()
    allow_complete = False

    class FailingBwrap(BwrapBackend):
        async def health(self) -> tuple[bool, str]:
            return False, "bwrap failed"

    class CancellableFallback(RestrictedSubprocessBackend):
        async def health(self) -> tuple[bool, str]:
            if not allow_complete:
                started.set()
                await asyncio.Event().wait()
            return True, "ok"

    monkeypatch.setattr(service_module, "RestrictedSubprocessBackend", CancellableFallback)

    svc = SandboxService(SandboxSettings(allow_subprocess=True))
    bwrap = FailingBwrap()
    svc._backend = bwrap

    task = asyncio.create_task(svc.isolation_level())
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2.0)

    assert svc._healthy is None
    assert svc._backend is bwrap
    assert not svc._health_lock.locked()

    allow_complete = True
    assert await svc.isolation_level() is IsolationLevel.APPLICATION


# ── Sync gate, reset isolation, validation, policy/quota non-invalidation ──


@pytest.mark.asyncio
async def test_exec_capability_available_reflects_cached_health_synchronously(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T14: sync gate reflects fresh negative cache and re-opens after negative TTL expiry."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)
    reset_sandbox_service()
    try:
        svc = SandboxService(
            SandboxSettings(runner_url="http://sandbox-runner:8900"),
            healthy_ttl_s=60.0,
            unhealthy_ttl_s=5.0,
        )
        runner = _StubRunner(lambda: (False, "runner unreachable"))
        svc._backend = runner
        monkeypatch.setattr(service_module, "_service", svc)

        assert exec_capability_available("unknown-kind") is False
        # Unprobed -> optimistic True without invoking health().
        assert exec_capability_available() is True
        assert runner.health_calls == 0

        # After unhealthy probe -> fresh negative cache reports False.
        assert await svc.isolation_level() is IsolationLevel.OFF
        assert runner.health_calls == 1
        assert exec_capability_available() is False
        assert runner.health_calls == 1

        # After negative TTL expires -> optimistic True so next async turn can self-heal.
        clock.advance(5.0)
        assert exec_capability_available() is True
        assert runner.health_calls == 1

        # Static backend permanently unhealthy -> stays False even after clock advances.
        class DeadBwrap(BwrapBackend):
            async def health(self) -> tuple[bool, str]:
                return False, "no userns"

        static_svc = SandboxService(SandboxSettings(allow_subprocess=False))
        static_svc._backend = DeadBwrap()
        monkeypatch.setattr(service_module, "_service", static_svc)
        assert await static_svc.isolation_level() is IsolationLevel.OFF
        clock.advance(10_000.0)
        assert exec_capability_available() is False
    finally:
        reset_sandbox_service()


@pytest.mark.asyncio
async def test_reset_sandbox_service_isolates_new_singleton_from_pending_probe() -> None:
    """T15: reset creates a distinct singleton and pending old probes cannot mutate it."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_health() -> tuple[bool, str]:
        started.set()
        await asyncio.wait_for(release.wait(), timeout=2.0)
        return False, "old runner down"

    reset_sandbox_service()
    try:
        old_service = get_sandbox_service()
        old_service._backend = _StubRunner(slow_health)

        old_probe = asyncio.create_task(old_service.isolation_level())
        await asyncio.wait_for(started.wait(), timeout=2.0)

        reset_sandbox_service()
        new_service = get_sandbox_service()

        assert new_service is not old_service
        assert new_service._health_lock is not old_service._health_lock
        assert new_service._quota is not old_service._quota
        assert new_service._healthy is None
        assert new_service._health_checked_at is None
        assert new_service._health_generation == 0

        release.set()
        assert await asyncio.wait_for(old_probe, timeout=2.0) is IsolationLevel.OFF
        assert new_service._healthy is None
        assert new_service._health_generation == 0
    finally:
        reset_sandbox_service()


@pytest.mark.parametrize("bad_ttl", [0, -1.0, float("nan"), float("inf"), float("-inf")])
def test_invalid_ttl_values_rejected(bad_ttl: float) -> None:
    """T16: non-positive or non-finite TTLs raise ValueError."""
    with pytest.raises(ValueError, match="healthy_ttl_s"):
        SandboxService(healthy_ttl_s=bad_ttl)
    with pytest.raises(ValueError, match="unhealthy_ttl_s"):
        SandboxService(unhealthy_ttl_s=bad_ttl)


@pytest.mark.asyncio
async def test_policy_denial_and_quota_rejection_do_not_invalidate_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T18: account policy denial and quota exhaustion must not invalidate runner health."""
    clock = _FakeClock(100.0)
    monkeypatch.setattr(service_module, "monotonic", clock)

    runner = _StubRunner(lambda: (True, "runner reachable"))
    svc = SandboxService(
        SandboxSettings(
            runner_url="http://sandbox-runner:8900",
            max_concurrent_per_user=1,
            max_runs_per_minute_per_user=1,
        ),
        healthy_ttl_s=60.0,
        unhealthy_ttl_s=5.0,
    )
    svc._backend = runner
    _patch_httpx_post(
        monkeypatch,
        lambda _u, _j: _http_response(200, {"stdout": "ok", "exit_code": 0}),
    )

    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

    # Policy denial path
    import deeptutor.multi_user.tool_access as tool_access_module

    monkeypatch.setattr(tool_access_module, "exec_override", lambda: False)
    denied = await svc.run(ExecRequest(command="echo hi"), user_id="u1")
    assert denied.error
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

    # Quota rejection path
    monkeypatch.setattr(tool_access_module, "exec_override", lambda: None)
    first = await svc.run(ExecRequest(command="echo 1"), user_id="u1")
    assert first.ok
    quota_err = await svc.run(ExecRequest(command="echo 2"), user_id="u1")
    assert "rate limit" in quota_err.error
    assert await svc.isolation_level() is IsolationLevel.SYSTEM
    assert runner.health_calls == 1

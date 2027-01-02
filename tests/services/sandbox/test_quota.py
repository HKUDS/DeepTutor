"""Deterministic unit tests for sandbox execution quotas."""

from __future__ import annotations

import asyncio

import pytest

from deeptutor.services.sandbox.backends import SandboxBackend
from deeptutor.services.sandbox.config import MAX_TOTAL_CONCURRENT_ENV, SandboxSettings
import deeptutor.services.sandbox.quota as quota_module
from deeptutor.services.sandbox.quota import QuotaExceeded, UserExecQuota
from deeptutor.services.sandbox.service import SandboxService
from deeptutor.services.sandbox.spec import ExecRequest, ExecResult, IsolationLevel


@pytest.mark.asyncio
async def test_per_user_concurrency_limit_and_isolation() -> None:
    quota = UserExecQuota(max_concurrent=2, max_per_minute=100)

    lease1 = await quota.acquire("u1", now=0.0)
    lease2 = await quota.acquire("u1", now=1.0)
    with pytest.raises(QuotaExceeded, match=r"too many concurrent executions \(max 2\)"):
        await quota.acquire("u1", now=2.0)

    # Another user is unaffected by u1's per-user limit.
    async with await quota.acquire("u2", now=2.0):
        pass

    await lease1.__aexit__(None, None, None)
    async with await quota.acquire("u1", now=3.0):
        pass
    await lease2.__aexit__(None, None, None)
    assert quota._active_by_user == {}
    assert quota._active_total == 0


@pytest.mark.asyncio
async def test_sliding_window_rate_limit_and_recovery() -> None:
    quota = UserExecQuota(max_concurrent=5, max_per_minute=2)

    async with await quota.acquire("u1", now=0.0):
        pass
    async with await quota.acquire("u1", now=30.0):
        pass

    with pytest.raises(QuotaExceeded, match=r"execution rate limit reached \(2/min\)"):
        await quota.acquire("u1", now=59.0)
    # Exact 60.0s boundary is still inside the window (< cutoff check).
    with pytest.raises(QuotaExceeded):
        await quota.acquire("u1", now=60.0)

    # Once >60s past the first call, one slot opens while the t=30s call remains.
    async with await quota.acquire("u1", now=60.1):
        pass
    with pytest.raises(QuotaExceeded):
        await quota.acquire("u1", now=61.0)

    # Another user has an independent window.
    async with await quota.acquire("u2", now=61.0):
        pass


@pytest.mark.asyncio
async def test_concurrency_rejection_does_not_deduct_rate_quota() -> None:
    # Per-user concurrency rejection must not consume rate-limit quota.
    quota = UserExecQuota(max_concurrent=1, max_per_minute=2)
    lease = await quota.acquire("u1", now=0.0)
    for step in range(5):
        with pytest.raises(QuotaExceeded):
            await quota.acquire("u1", now=1.0 + step)
    await lease.__aexit__(None, None, None)

    # Second rate-limit call still succeeds; only the third hits the 2/min cap.
    async with await quota.acquire("u1", now=10.0):
        pass
    with pytest.raises(QuotaExceeded, match="rate limit"):
        await quota.acquire("u1", now=11.0)

    # Global concurrency rejection must not consume the rejected user's rate quota either.
    global_quota = UserExecQuota(max_concurrent=2, max_per_minute=1, max_total_concurrent=1)
    u1_lease = await global_quota.acquire("u1", now=0.0)
    with pytest.raises(QuotaExceeded, match="globally"):
        await global_quota.acquire("u2", now=1.0)
    assert "u2" not in global_quota._recent
    await u1_lease.__aexit__(None, None, None)

    async with await global_quota.acquire("u2", now=2.0):
        pass


@pytest.mark.asyncio
async def test_rate_limit_rejection_does_not_leak_concurrency_slots() -> None:
    quota = UserExecQuota(max_concurrent=1, max_per_minute=1, max_total_concurrent=1)
    async with await quota.acquire("u1", now=0.0):
        pass

    with pytest.raises(QuotaExceeded, match="rate limit"):
        await quota.acquire("u1", now=1.0)

    assert quota._active_by_user == {}
    assert quota._active_total == 0

    # Global slot was not leaked, so u2 can acquire immediately.
    async with await quota.acquire("u2", now=2.0):
        pass
    # u1 can acquire again once its rate window slides past 60s.
    async with await quota.acquire("u1", now=61.0):
        pass


@pytest.mark.asyncio
async def test_lease_aexit_is_idempotent_and_cannot_steal_slots() -> None:
    quota = UserExecQuota(max_concurrent=2, max_per_minute=100, max_total_concurrent=2)

    lease1 = await quota.acquire("u1", now=0.0)
    lease2 = await quota.acquire("u1", now=1.0)
    assert quota._active_by_user == {"u1": 2}
    assert quota._active_total == 2

    # Repeated __aexit__ on lease1 must release only lease1's single slot.
    await lease1.__aexit__(None, None, None)
    await lease1.__aexit__(None, None, None)
    await lease1.__aexit__(None, None, None)
    assert quota._active_by_user == {"u1": 1}
    assert quota._active_total == 1

    # Re-entering an already-released lease fails fast instead of running unguarded.
    with pytest.raises(RuntimeError, match="already released"):
        async with lease1:
            pass

    # Acquire a second slot for u2; repeating lease1.__aexit__ must not affect u2 either.
    lease_u2 = await quota.acquire("u2", now=2.0)
    assert quota._active_total == 2
    await lease1.__aexit__(None, None, None)
    with pytest.raises(QuotaExceeded, match="globally"):
        await quota.acquire("u3", now=3.0)

    await lease2.__aexit__(None, None, None)
    await lease_u2.__aexit__(None, None, None)
    assert quota._active_by_user == {}
    assert quota._active_total == 0


@pytest.mark.asyncio
async def test_exception_and_cancellation_release_slots() -> None:
    quota = UserExecQuota(max_concurrent=1, max_per_minute=10, max_total_concurrent=1)

    with pytest.raises(ValueError, match="boom"):
        async with await quota.acquire("u1", now=0.0):
            raise ValueError("boom")

    assert quota._active_by_user == {}
    assert quota._active_total == 0

    entered = asyncio.Event()
    gate = asyncio.Event()

    async def _worker() -> None:
        async with await quota.acquire("u1", now=1.0):
            entered.set()
            await gate.wait()

    task = asyncio.create_task(_worker())
    await entered.wait()
    assert quota._active_by_user == {"u1": 1}
    assert quota._active_total == 1

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert quota._active_by_user == {}
    assert quota._active_total == 0
    async with await quota.acquire("u2", now=2.0):
        pass


@pytest.mark.asyncio
async def test_idle_user_entries_reclaimed_without_breaking_active_or_explicit_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Explicit `now` mode: expired ephemeral users are evicted on later acquire,
    #    and real time.monotonic() never corrupts explicit `now` entries during __aexit__.
    quota = UserExecQuota(max_concurrent=2, max_per_minute=2)
    lease_u1 = await quota.acquire("u1", now=0.0)
    lease_u1_b = await quota.acquire("u1", now=5.0)
    await lease_u1.__aexit__(None, None, None)
    # u1 still holds one active lease, so its concurrency entry remains.
    assert quota._active_by_user == {"u1": 1}
    await lease_u1_b.__aexit__(None, None, None)
    assert "u1" not in quota._active_by_user
    # Rate window for explicit now=0.0/5.0 was NOT wiped by real time.monotonic().
    with pytest.raises(QuotaExceeded, match="rate limit"):
        await quota.acquire("u1", now=10.0)

    # u2 acquires at t=40.0; at t=70.0, u1 (last=5.0 < 10.0) is evicted while u2 stays.
    async with await quota.acquire("u2", now=40.0):
        pass
    async with await quota.acquire("u3", now=70.0):
        pass
    assert "u1" not in quota._recent
    assert "u2" in quota._recent
    assert "u3" in quota._recent

    # 2. Default monotonic mode: a long-running execution (>60s) cleans up its expired
    #    rate-limit entry on release even without another acquire.
    now_box = [100.0]
    monkeypatch.setattr(quota_module.time, "monotonic", lambda: now_box[0])
    monotonic_quota = UserExecQuota(max_concurrent=1, max_per_minute=5)
    long_lease = await monotonic_quota.acquire("long-user")
    assert "long-user" in monotonic_quota._active_by_user
    assert "long-user" in monotonic_quota._recent

    now_box[0] = 165.0
    await long_lease.__aexit__(None, None, None)
    assert monotonic_quota._active_by_user == {}
    assert monotonic_quota._active_total == 0
    assert monotonic_quota._recent == {}


@pytest.mark.asyncio
async def test_global_concurrency_limit_and_default_disabled() -> None:
    # Default behavior: global cap is disabled (backward compatible).
    default_quota = UserExecQuota(max_concurrent=1, max_per_minute=10)
    leases = [await default_quota.acquire(f"u{i}", now=float(i)) for i in range(5)]
    assert default_quota._active_total == 5
    for lease in leases:
        await lease.__aexit__(None, None, None)
    assert default_quota._active_total == 0

    # With max_total_concurrent=2, aggregate in-flight executions across users are capped.
    capped = UserExecQuota(max_concurrent=2, max_per_minute=10, max_total_concurrent=2)
    lease_u1 = await capped.acquire("u1", now=0.0)
    lease_u2 = await capped.acquire("u2", now=1.0)
    with pytest.raises(QuotaExceeded, match=r"globally \(max 2\)"):
        await capped.acquire("u3", now=2.0)

    # Releasing u1 lets u3 proceed while u2's slot remains intact.
    await lease_u1.__aexit__(None, None, None)
    assert capped._active_by_user == {"u2": 1}
    assert capped._active_total == 1

    lease_u3 = await capped.acquire("u3", now=3.0)
    assert capped._active_by_user == {"u2": 1, "u3": 1}
    assert capped._active_total == 2

    await lease_u2.__aexit__(None, None, None)
    await lease_u3.__aexit__(None, None, None)
    assert capped._active_by_user == {}
    assert capped._active_total == 0


def test_sandbox_settings_from_env_max_total_concurrent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(MAX_TOTAL_CONCURRENT_ENV, raising=False)
    assert SandboxSettings.from_env().max_total_concurrent is None

    for raw in ("", "  ", "0", "-3", "not-a-number"):
        monkeypatch.setenv(MAX_TOTAL_CONCURRENT_ENV, raw)
        assert SandboxSettings.from_env().max_total_concurrent is None

    monkeypatch.setenv(MAX_TOTAL_CONCURRENT_ENV, "8")
    assert SandboxSettings.from_env().max_total_concurrent == 8


@pytest.mark.asyncio
async def test_sandbox_service_enforces_global_concurrency_limit() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    exec_calls: list[str] = []

    class _BlockingBackend(SandboxBackend):
        name = "stub"
        level = IsolationLevel.SYSTEM

        async def health(self) -> tuple[bool, str]:
            return True, "ok"

        async def exec(self, request: ExecRequest) -> ExecResult:
            exec_calls.append(request.command)
            started.set()
            await release.wait()
            return ExecResult(stdout=request.command, exit_code=0)

    svc = SandboxService(
        SandboxSettings(
            max_concurrent_per_user=2,
            max_runs_per_minute_per_user=10,
            max_total_concurrent=1,
        )
    )
    svc._backend = _BlockingBackend()

    task_u1 = asyncio.create_task(svc.run(ExecRequest(command="first"), user_id="u1"))
    await started.wait()

    # Second user is rejected by the in-process global concurrency cap before reaching backend.
    rejected = await svc.run(ExecRequest(command="second"), user_id="u2")
    assert not rejected.ok
    assert "globally" in rejected.error
    assert exec_calls == ["first"]

    release.set()
    res_u1 = await task_u1
    assert res_u1.ok
    assert res_u1.stdout == "first"

    # Once u1 finishes, u2 executes normally.
    res_u2 = await svc.run(ExecRequest(command="second"), user_id="u2")
    assert res_u2.ok
    assert res_u2.stdout == "second"
    assert exec_calls == ["first", "second"]

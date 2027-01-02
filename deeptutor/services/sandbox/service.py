"""
Sandbox service facade.

The single entry point the rest of the app uses. It owns the chosen backend,
caches its liveness probe, enforces per-user quotas, and answers the
capability questions the skill/exec layers ask:

* :func:`exec_capability_available` — does a usable sandbox of this kind
  exist at all? (drives skill ``requires.sandbox`` gating)
* :meth:`SandboxService.isolation_level` — how strong is it? (drives the
  exec policy gate: SYSTEM for everyone, APPLICATION for admins only)
* :meth:`SandboxService.run` — execute, subject to quota.
"""

from __future__ import annotations

import asyncio
import logging
import math
from time import monotonic

from deeptutor.services.i18n import t
from deeptutor.services.sandbox.backends import (
    BwrapBackend,
    RestrictedSubprocessBackend,
    RunnerSidecarBackend,
    SandboxBackend,
)
from deeptutor.services.sandbox.config import SandboxSettings, build_backend
from deeptutor.services.sandbox.quota import QuotaExceeded, UserExecQuota
from deeptutor.services.sandbox.spec import ExecRequest, ExecResult, IsolationLevel

logger = logging.getLogger(__name__)

# Health cache TTLs apply only to network-backed runners so transient outages
# self-heal without repeatedly forking local bwrap probes.
_DEFAULT_HEALTHY_TTL_S = 60.0
_DEFAULT_UNHEALTHY_TTL_S = 5.0


class SandboxService:
    def __init__(
        self,
        settings: SandboxSettings | None = None,
        *,
        healthy_ttl_s: float = _DEFAULT_HEALTHY_TTL_S,
        unhealthy_ttl_s: float = _DEFAULT_UNHEALTHY_TTL_S,
    ) -> None:
        if not math.isfinite(healthy_ttl_s) or healthy_ttl_s <= 0:
            raise ValueError("healthy_ttl_s must be a positive finite number")
        if not math.isfinite(unhealthy_ttl_s) or unhealthy_ttl_s <= 0:
            raise ValueError("unhealthy_ttl_s must be a positive finite number")
        self._settings = settings or SandboxSettings.from_env()
        self._backend: SandboxBackend | None = build_backend(self._settings)
        self._healthy: bool | None = None
        self._health_detail = ""
        self._health_checked_at: float | None = None
        self._health_generation: int = 0
        self._healthy_ttl_s = float(healthy_ttl_s)
        self._unhealthy_ttl_s = float(unhealthy_ttl_s)
        self._health_lock = asyncio.Lock()
        self._quota = UserExecQuota(
            max_concurrent=self._settings.max_concurrent_per_user,
            max_per_minute=self._settings.max_runs_per_minute_per_user,
            max_total_concurrent=self._settings.max_total_concurrent,
        )

    @property
    def settings(self) -> SandboxSettings:
        return self._settings

    @staticmethod
    def _uses_ttl_health(backend: SandboxBackend | None) -> bool:
        return isinstance(backend, RunnerSidecarBackend)

    def _is_health_cache_fresh(self, now: float) -> bool:
        if self._healthy is None:
            return False
        if not self._uses_ttl_health(self._backend):
            return True
        if self._health_checked_at is None:
            return False
        ttl = self._healthy_ttl_s if self._healthy else self._unhealthy_ttl_s
        return (now - self._health_checked_at) < ttl

    def _invalidate_health(self, backend: SandboxBackend, generation: int) -> None:
        if self._backend is not backend or self._health_generation != generation:
            return
        self._healthy = None
        self._health_checked_at = None
        self._health_detail = ""
        self._health_generation += 1

    async def _ensure_healthy(self) -> bool:
        if self._backend is None:
            return False
        if self._is_health_cache_fresh(monotonic()):
            return bool(self._healthy)
        async with self._health_lock:
            while True:
                backend = self._backend
                if backend is None:
                    return False
                if self._is_health_cache_fresh(monotonic()):
                    return bool(self._healthy)
                generation = self._health_generation
                try:
                    healthy, detail = await backend.health()
                except Exception as exc:
                    healthy = False
                    detail = f"health check failed: {exc}"
                final_backend = backend
                if not healthy:
                    logger.warning(
                        "sandbox backend %s unhealthy: %s",
                        type(backend).__name__,
                        detail,
                    )
                    fallback = await self._try_subprocess_fallback(backend, detail)
                    if fallback is not None:
                        final_backend, detail = fallback
                        healthy = True
                if self._backend is not backend or self._health_generation != generation:
                    # Superseded by a concurrent transport invalidation or backend
                    # replacement while probing; discard and re-probe under the lock.
                    continue
                # Publish the final state atomically (no await between writes) so
                # unlocked readers never observe an intermediate False during fallback.
                self._backend = final_backend
                self._health_detail = detail
                self._healthy = healthy
                self._health_checked_at = monotonic()
                self._health_generation += 1
                return healthy

    async def _try_subprocess_fallback(
        self,
        backend: SandboxBackend,
        detail: str,
    ) -> tuple[SandboxBackend, str] | None:
        """Fall back to restricted subprocess when bwrap cannot run.

        Honours ``sandbox_allow_subprocess``. A down runner sidecar is left
        failed — the main process must not start executing untrusted shell.
        """
        if not self._settings.allow_subprocess:
            return None
        if not isinstance(backend, BwrapBackend):
            return None
        fallback = RestrictedSubprocessBackend()
        try:
            healthy, fallback_detail = await fallback.health()
        except Exception as exc:
            logger.warning("subprocess fallback health check failed: %s", exc)
            return None
        if not healthy:
            logger.warning("subprocess fallback unhealthy: %s", fallback_detail)
            return None
        logger.info(
            "sandbox backend %s failed (%s); falling back to %s",
            type(backend).__name__,
            detail,
            type(fallback).__name__,
        )
        return fallback, "fallback subprocess functional"

    async def isolation_level(self) -> IsolationLevel:
        """Effective isolation level (OFF when no healthy backend)."""
        if not await self._ensure_healthy() or self._backend is None:
            return IsolationLevel.OFF
        return self._backend.level

    async def available(self) -> bool:
        return await self.isolation_level() is not IsolationLevel.OFF

    async def run(self, request: ExecRequest, *, user_id: str) -> ExecResult:
        """Run *request* for *user_id*, enforcing quota; never raises for
        command failure — only the sandbox/quota envelope is reported via
        :attr:`ExecResult.error`."""
        if not await self._ensure_healthy() or self._backend is None:
            return ExecResult(error=self._health_detail or t("sandbox.no_backend"))
        backend = self._backend
        probe_generation = self._health_generation
        # Backstop for the per-user exec grant: pipelines hide the exec tool
        # when the grant denies it, but any path that reaches the sandbox
        # directly still answers to the same policy.
        try:
            from deeptutor.multi_user.tool_access import exec_override

            if exec_override() is False:
                return ExecResult(error=t("sandbox.disabled_for_account"))
        except Exception:
            logger.warning("per-user exec policy check failed; continuing", exc_info=True)
        try:
            lease = await self._quota.acquire(user_id)
        except QuotaExceeded as exc:
            return ExecResult(error=str(exc))
        async with lease:
            # Use the typed health-aware path for standard RunnerSidecarBackend
            # instances; custom subclasses overriding exec() keep their override
            # (and therefore opt out of automatic transport invalidation).
            if (
                isinstance(backend, RunnerSidecarBackend)
                and type(backend).exec is RunnerSidecarBackend.exec
            ):
                result, transport_failed = await backend._exec_with_health(request)
            else:
                result = await backend.exec(request)
                transport_failed = False
        if transport_failed:
            self._invalidate_health(backend, probe_generation)
        return result


_service: SandboxService | None = None


def get_sandbox_service() -> SandboxService:
    global _service
    if _service is None:
        _service = SandboxService()
    return _service


def reset_sandbox_service() -> None:
    """Drop the cached service (tests / config reloads)."""
    global _service
    _service = None


def exec_capability_available(kind: str = "shell") -> bool:
    """Whether a usable sandbox exists — used by skill ``requires.sandbox``.

    Synchronous (skill summary rendering is sync). Returns ``False`` when no
    backend is configured or when a fresh cached probe reports unhealthy.
    Returns ``True`` optimistically when unprobed, invalidated, or after a
    runner's negative-cache TTL expires so the next async turn can re-probe
    and self-heal.
    """
    if kind not in ("", "shell"):
        return False
    svc = get_sandbox_service()
    if svc._backend is None:
        return False
    if svc._healthy is False and svc._is_health_cache_fresh(monotonic()):
        return False
    return True


__all__ = [
    "SandboxService",
    "exec_capability_available",
    "get_sandbox_service",
    "reset_sandbox_service",
]

"""Companion identity: exactly one per user, persistent across restarts.

The companion is a regular Partner underneath (voice in its SOUL.md, history
in the partner session tree). What makes it a *companion* instead of a regular
partner:

* Deterministic id ``companion-<user_id>``. Identity is derived from the
  authenticated actor (a :class:`CurrentUser` or its id) and never trusts a
  user_id that a request passed in — the HTTP layer is responsible for
  passing ``get_current_user()``.
* Never auto-starts. Creation passes ``auto_start=False`` explicitly: there is
  no per-user resident runner; whether and when it runs is decided by the
  scheduling layer.
* Persona is recorded in ``PartnerConfig.soul_origin``: it stays empty until
  the user confirms, and only ``{"type": "companion", "id": <preset>}`` is
  written after confirmation. The *effective* persona is always derived from
  soul_origin (empty -> the default preset), so a UI default is never treated
  as a confirmed choice.
* Workspace: bound to the user's active workspace (the currently selected
  active binding, falling back to the per-user general workspace). The id
  is never left empty and never falls back to admin data.
* A slot ``companion-<user>`` already owned by someone else, or occupied by a
  non-companion partner, is never overwritten.
* Telemetry: first creation (``companion.created``) and persona choice/switch
  (``companion.persona.selected``, from -> to) are recorded to
  ``telemetry/companion_events.jsonl`` under the partner dir and best-effort
  to the event bus.

The dedicated config flag identifies unconfirmed companions. An ordinary
partner with no persona provenance must never have its Soul rewritten.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
import sys
import time

from deeptutor.multi_user.context import get_current_user
from deeptutor.multi_user.models import CurrentUser
from deeptutor.partners.config.paths import get_partner_dir
from deeptutor.services.companion.personas import (
    SOUL_ORIGIN_TYPE,
    is_companion_config,
    persona_id_from_origin,
    render_soul,
    soul_origin_for,
)
from deeptutor.services.companion.telemetry import record
from deeptutor.services.partners.interaction import actor_for_account
from deeptutor.services.partners.manager import PartnerConfig, get_partner_manager
from deeptutor.services.partners.workspace import read_soul, write_soul
from deeptutor.services.workspace import WorkspaceError, get_content_workspace_service

__all__ = [
    "CompanionError",
    "CompanionIdentity",
    "get_companion",
    "get_or_create_companion",
    "require_companion_owner",
    "set_persona",
]


class CompanionError(ValueError):
    """Companion identity cannot be resolved (bad actor, cross-account,
    non-companion occupant, missing workspace).

    ``error_code`` is a machine-readable cause for the HTTP layer to map onto
    a status code; it is never user-facing text and is safe to log/return to
    clients.
    """

    def __init__(self, message: str, error_code: str = "unspecified"):
        self.error_code = error_code
        super().__init__(message)


_COMPANION_ID_PREFIX = "companion-"

_CREATE_LOCK_NAME = "_companion.create.lock"


@contextmanager
def _companion_lock(partner_dir: Path) -> None:
    """Serialise companion reads and writes across *processes*.

    The deterministic id ``companion-<user>`` means every first access for the
    same user collides on the same partner dir. A per-partner-dir filesystem
    lock (same pattern as ``services/partners/manager.py``'s web turn lock:
    ``msvcrt`` on Windows, ``fcntl.flock`` elsewhere) is what guarantees
    "one companion, always" when several backend workers serve that user
    simultaneously. The lock file is a 1-byte file, never cleaned up; closing
    the handle releases the lock. If a platform lacks both locking primitives,
    creation fails closed (ImportError) rather than risking a double write.
    """
    partner_dir.mkdir(parents=True, exist_ok=True)
    handle = (partner_dir / _CREATE_LOCK_NAME).open("a+b")
    try:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if sys.platform == "win32":  # pragma: no cover - Windows only
            import msvcrt

            # Poll the non-blocking exclusive constant; some Windows builds
            # (including this one) have no blocking-exclusive constant, so a
            # Python-side polling loop is the portable way to "wait for the
            # first visit to finish".
            deadline = time.monotonic() + 30.0
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise CompanionError(
                            "could not acquire companion create lock within 30s",
                            error_code="create_lock_timeout",
                        ) from None
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            # Never mask the primary error on unlock; closing the handle
            # releases the OS lock anyway.
            pass
        finally:
            handle.close()


@dataclass(frozen=True)
class CompanionIdentity:
    """The companion's identity plus a snapshot of its current config.

    ``partner_id`` is the on-disk Partner id (``companion-<user_id>``).
    ``config`` is the on-disk config, freshly loaded — not an in-memory object
    that could drift.
    """

    partner_id: str
    config: PartnerConfig

    @property
    def companion_id(self) -> str:
        """Alias for ``partner_id``."""
        return self.partner_id

    @property
    def persona_id(self) -> str:
        """Effective persona: soul_origin is authoritative, empty falls back
        to the default preset."""
        return persona_id_from_origin(self.config.soul_origin)


def _actor_user_id(actor: CurrentUser | str | None) -> str:
    """Validate the actor and return the user id that determines the companion.

    Whether the caller passes an authenticated user object or a user id, we
    re-look the account up through the identity store: disabled/deleted
    accounts are rejected outright and never fall into the shared pool.
    """
    if actor is None:
        raise CompanionError("actor is required", error_code="actor_missing")
    if isinstance(actor, CurrentUser):
        user_id = str(getattr(actor, "id") or "").strip()
    elif isinstance(actor, str):
        user_id = actor.strip()
    else:
        raise CompanionError("actor must be a CurrentUser or a user id", error_code="actor_invalid")
    if not user_id:
        raise CompanionError("actor id is empty", error_code="actor_empty")
    account = actor_for_account(user_id)
    if account is None:
        raise CompanionError(
            f"account {user_id} not found or disabled",
            error_code="account_unavailable",
        )
    if get_current_user().id != account.id:
        raise CompanionError(
            "companion actor does not match the current user", error_code="actor_mismatch"
        )
    return account.id


def _companion_id(user_id: str) -> str:
    return f"{_COMPANION_ID_PREFIX}{user_id}"


def _heal_soul(partner_id: str, config: PartnerConfig) -> None:
    """Make the Soul file match the authoritative soul_origin.

    Soul file and config are written separately, so a crash between the two can
    leave the Soul file empty (or stale). Regenerate from soul_origin to
    self-heal; no-op when they already agree.
    """
    expected = render_soul(persona_id_from_origin(config.soul_origin))
    if read_soul(partner_id).strip() != expected.strip():
        write_soul(partner_id, expected)


def _user_workspace_id(workspace_id: str | None = None) -> str:
    """Resolve the user's active workspace id.

    When an explicit ``workspace_id`` is supplied (a per-request choice) it is
    tried first, then the general fallback — so a bad explicit id still never
    yields an empty / admin workspace. Without it, prefer the currently
    selected active binding; otherwise fall back to the per-user general
    workspace. Never returns empty and never falls back to admin data: the
    general workspace's id is per-user (uuid5 of the owner id), so "alice's
    general" and "bob's general" are different things.
    """
    service = get_content_workspace_service()
    service.assert_available()
    candidates: list[str] = []
    if workspace_id:
        candidates.append(workspace_id.strip())
    active = str(getattr(service.current_binding(), "workspace_id") or "").strip()
    if active:
        candidates.append(active)
    candidates.append(service.general_binding().workspace_id)
    for candidate in candidates:
        try:
            service.validate_chat_binding(candidate)
            return candidate
        except WorkspaceError:
            # Unregistered / archived -> not usable, try the next candidate.
            continue
    raise CompanionError(
        "could not resolve a valid active workspace",
        error_code="workspace_unresolvable",
    )


def _load_companion(user_id: str, partner_id: str) -> CompanionIdentity | None:
    """Read and repair under the same lock used for creation and persona changes."""
    config = get_partner_manager().load_config(partner_id)
    if config is None:
        if (get_partner_dir(partner_id) / "config.yaml").exists():
            raise CompanionError("cannot read occupied partner slot", error_code="invalid_config")
        return None
    if config.owner_id != user_id:
        raise CompanionError(
            "companion slot belongs to another account", error_code="cross_account"
        )
    # Previously confirmed companions have explicit provenance. Never infer
    # ownership of an unmarked slot from its name or an empty soul_origin.
    if not is_companion_config(config):
        raise CompanionError("partner is not a companion", error_code="slot_not_companion")
    _heal_soul(partner_id, config)
    return CompanionIdentity(partner_id, config)


def get_companion(actor: CurrentUser | str) -> CompanionIdentity | None:
    """Look up an existing companion without creating a partner."""
    user_id = _actor_user_id(actor)
    partner_id = _companion_id(user_id)
    with _companion_lock(get_partner_dir(partner_id)):
        return _load_companion(user_id, partner_id)


def require_companion_owner(actor: CurrentUser, partner_id: str, config: PartnerConfig) -> None:
    """在当前用户上下文里核对运行实例与已登记的私人学伴。"""
    if actor.id != config.owner_id or not is_companion_config(config):
        raise CompanionError("not the companion owner", error_code="cross_account")
    identity = get_companion(actor)
    if identity is None or identity.partner_id != partner_id:
        raise CompanionError("companion not registered", error_code="companion_not_found")
    if not config.workspace_id or identity.config.workspace_id != config.workspace_id:
        raise CompanionError("companion workspace changed", error_code="workspace_unresolvable")


def get_or_create_companion(
    actor: CurrentUser | str, workspace_id: str | None = None
) -> CompanionIdentity:
    """Create once per account, binding the first valid workspace in that account."""
    user_id = _actor_user_id(actor)
    partner_id = _companion_id(user_id)
    with _companion_lock(get_partner_dir(partner_id)):
        existing = _load_companion(user_id, partner_id)
        if existing is not None:
            return existing

        config = PartnerConfig(
            name="Companion",
            owner_id=user_id,
            workspace_id=_user_workspace_id(workspace_id),
            is_companion=True,
        )
        get_partner_manager().save_config(partner_id, config, auto_start=False)
        _heal_soul(partner_id, config)
        record(
            "companion.created",
            partner_id,
            {"owner_id": user_id, "workspace_id": config.workspace_id, "persona": None},
        )
        return CompanionIdentity(partner_id, config)


def set_persona(actor: CurrentUser | str, persona_id: str) -> CompanionIdentity:
    """Serialize config and Soul writes. A repeated confirmation is a no-op."""
    user_id = _actor_user_id(actor)
    partner_id = _companion_id(user_id)
    with _companion_lock(get_partner_dir(partner_id)):
        companion = _load_companion(user_id, partner_id)
        if companion is None:
            raise CompanionError("companion does not exist yet", error_code="companion_not_found")
        new_origin = soul_origin_for(persona_id)
        origin = companion.config.soul_origin
        previous = origin.get("id") if origin.get("type") == SOUL_ORIGIN_TYPE else None
        if previous == persona_id:
            return companion
        config = replace(companion.config, soul_origin=new_origin, is_companion=True)
        get_partner_manager().save_config(partner_id, config, auto_start=False)
        _heal_soul(partner_id, config)
        record("companion.persona.selected", partner_id, {"from": previous, "to": persona_id})
        return CompanionIdentity(partner_id, config)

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

This module is pure service logic: no HTTP, frontend, scheduling or IM.

``PartnerConfig`` has no ``is_companion`` field yet, so ``_is_companion_config``
below decides from what this module itself writes (empty soul_origin =
unconfirmed companion, ``type == "companion"`` = confirmed, anything else = not
a companion). Replace it with a dedicated field once one exists.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
import sys
import time

from deeptutor.multi_user.models import CurrentUser
from deeptutor.partners.config.paths import get_partner_dir
from deeptutor.services.companion.personas import (
    SOUL_ORIGIN_TYPE,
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
def _companion_create_lock(partner_dir: Path) -> None:
    """Serialise the read-then-create path across *processes*.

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
    return account.id


def _companion_id(user_id: str) -> str:
    return f"{_COMPANION_ID_PREFIX}{user_id}"


def _is_companion_config(config: PartnerConfig) -> bool:
    """Is the partner occupying this slot the companion?

    A confirmed companion records ``{"type": "companion", ...}``; an unconfirmed
    one has an empty soul_origin (this module wrote it that way). Anything
    else (e.g. a normal partner born from the soul library) is not the
    companion.
    """
    origin_type = (config.soul_origin or {}).get("type", "")
    return origin_type in ("", SOUL_ORIGIN_TYPE)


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


def get_companion(actor: CurrentUser | str) -> CompanionIdentity | None:
    """Look up the user's companion without creating it (for read-only
    callers such as history paging).

    Returns ``None`` when the user has no companion yet. Raises
    :class:`CompanionError` when the actor is invalid, or when the slot
    ``companion-<user>`` is already occupied by another owner / a
    non-companion partner (cross-account access is refused, not silently
    served).
    """
    user_id = _actor_user_id(actor)
    partner_id = _companion_id(user_id)
    config = get_partner_manager().load_config(partner_id)
    if config is None:
        return None
    if config.owner_id != user_id:
        raise CompanionError(
            f"companion slot {partner_id} is already owned by "
            f"{config.owner_id or '<admin>'}; cross-account access refused",
            error_code="cross_account",
        )
    if not _is_companion_config(config):
        raise CompanionError(
            f"partner at {partner_id} is not a companion; its identity is refused for override",
            error_code="slot_not_companion",
        )
    _heal_soul(partner_id, config)
    return CompanionIdentity(partner_id, config)


def get_or_create_companion(
    actor: CurrentUser | str, workspace_id: str | None = None
) -> CompanionIdentity:
    """Get the user's companion, auto-creating it on first access.

    Creation writes:

    * ``auto_start=False`` — no resident runner per user;
    * an empty ``soul_origin`` — the persona is recorded only once the user
      confirms one; the Soul file is seeded with the default preset's voice
      so the companion has a voice before confirmation;
    * a non-empty ``workspace_id`` bound to the user's workspace. An explicit
      ``workspace_id`` wins; otherwise the active binding, then the per-user
      general workspace, is used.

    The explicit parameter lets the HTTP layer bind each user's companion to
    *that request's* workspace without depending on process-level "current"
    context — it falls back to the user's active/general workspace when no
    valid id is supplied, so it never leaves the slot empty or on admin data.

    Concurrent first-access (several threads, *processes*, or requests at once)
    always converges to exactly one companion; creation is serialised by
    ``_companion_create_lock`` around the partner dir.
    """
    user_id = _actor_user_id(actor)
    partner_id = _companion_id(user_id)
    with _companion_create_lock(get_partner_dir(partner_id)):
        manager = get_partner_manager()
        config = manager.load_config(partner_id)
        if config is not None:
            if config.owner_id != user_id:
                raise CompanionError(
                    f"companion slot {partner_id} is already owned by "
                    f"{config.owner_id or '<admin>'}; refusing to override",
                    error_code="cross_account",
                )
            if not _is_companion_config(config):
                raise CompanionError(
                    f"partner at {partner_id} is not a companion; refusing to override it",
                    error_code="slot_not_companion",
                )
            return CompanionIdentity(partner_id, config)

        config = PartnerConfig(
            name="Companion",
            owner_id=user_id,
            workspace_id=_user_workspace_id(workspace_id),
            # soul_origin is left empty on purpose: it is written only once
            # the user confirms a persona (set_persona).
        )
        manager.save_config(partner_id, config, auto_start=False)
        _heal_soul(partner_id, config)
        # First creation only: repeated idempotent init must not replay it,
        # and the read-only lookup never fires it either.
        record(
            "companion.created",
            partner_id,
            {"owner_id": user_id, "workspace_id": config.workspace_id, "persona": None},
        )
        return CompanionIdentity(partner_id, config)


def set_persona(actor: CurrentUser | str, persona_id: str) -> CompanionIdentity:
    """Record a confirmed persona: update ``soul_origin`` and rewrite the Soul.

    The effective persona after the switch is ``persona_id``; the companion id
    and its session history are unchanged. Re-confirming the *already-confirmed*
    persona is an idempotent no-op: no config rewrite, no Soul rewrite, and no
    ``companion.persona.selected`` event. The first confirmation from an
    *unconfirmed* companion still records ``from=None``. Unknown persona raises
    :class:`deeptutor.services.companion.personas.UnknownPersonaError` (even for
    the current persona, before any no-op); a missing companion or
    cross-account access raises :class:`CompanionError`.

    config is written before the Soul: if a crash lands in between, the next
    read self-heals the Soul from the (authoritative) new soul_origin.
    """
    companion = get_companion(actor)
    if companion is None:
        raise CompanionError(
            "companion does not exist yet; call get_or_create_companion first",
            error_code="companion_not_found",
        )
    # Validate the preset up front: an unknown persona raises before any
    # mutation or no-op short-circuit, so a rejected persona never emits.
    new_origin = soul_origin_for(persona_id)
    # Unconfirmed companions (empty soul_origin) have no confirmed persona,
    # so "from" is None.
    previous_origin = companion.config.soul_origin or {}
    previous = (
        previous_origin.get("id") if previous_origin.get("type") == SOUL_ORIGIN_TYPE else None
    )
    if previous == persona_id:
        # Already confirmed to this preset: idempotent no-op, no telemetry.
        return CompanionIdentity(companion.partner_id, companion.config)
    config = replace(companion.config, soul_origin=new_origin)
    manager = get_partner_manager()
    manager.save_config(companion.partner_id, config)
    _heal_soul(companion.partner_id, config)
    # Ids only, never raw user text.
    record(
        "companion.persona.selected",
        companion.partner_id,
        {"from": previous, "to": persona_id},
    )
    return CompanionIdentity(companion.partner_id, config)

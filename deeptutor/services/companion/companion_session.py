"""Companion session resolution.

Resolves a companion turn to one canonical (companion_id, owner_id,
"companion:main", source), shared by the web chat, the im inbound path and the
proactive run_turn. The session key is the same regardless of entry, so a single
session carries both user dialogue and proactive messages and web / weixin /
feishu stay continuous. The owner is always a real user (disabled / deleted
accounts are rejected and never fall into the shared pool), and the actor handed
to the runner is the owner, so ``personal_actor_id`` returns the owner id (not
None) and the session dir is the owner's private one.

A slot counts as a companion when ``PartnerConfig.is_companion`` is set, or when
``soul_origin.type`` is the companion persona marker — the same rule as identity
lookup.

This module is pure resolution: no http, frontend, im or scheduling.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from deeptutor.multi_user.models import CurrentUser
from deeptutor.services.companion.contracts import COMPANION_SESSION_KEY
from deeptutor.services.companion.identities import CompanionError, get_companion
from deeptutor.services.companion.personas import SOUL_ORIGIN_TYPE
from deeptutor.services.partners.interaction import actor_for_account
from deeptutor.services.partners.manager import PartnerConfig, get_partner_manager

# CurrentUser, a user id, or None. None and other bad values are validated by
# the identity module and rejected with the matching error_code.
Actor = Union[str, CurrentUser, None]


@dataclass(frozen=True)
class CompanionTurnSession:
    """Resolution result for one companion turn.

    Fields: companion_id (partner id), owner_id (a real user id, used as the
    runner actor for the lock key and session dir), session_key (always
    companion:main), source (entry label for logging / telemetry only, never
    used for routing).
    """

    companion_id: str
    owner_id: str
    session_key: str
    source: str


def companion_session_key() -> str:
    """The single session key every companion turn shares: companion:main."""
    return COMPANION_SESSION_KEY


def _is_companion(config: PartnerConfig) -> bool:
    """Same companion check as identity lookup (flag or soul provenance)."""
    return bool(config.is_companion) or config.soul_origin.get("type") == SOUL_ORIGIN_TYPE


def resolve_by_user(actor: Actor, *, source: str = "web") -> CompanionTurnSession:
    """Resolve a companion turn from its owner (web chat / im inbound).

    Must run under the owner's user context: identity lookup requires the
    current user to match ``actor``. Reuses ``get_companion`` (account lookup,
    cross-account refusal, slot type check) and returns the canonical
    (companion_id, owner_id, companion:main, source). Raises CompanionError
    (with a specific error_code) when the account is unresolvable / disabled,
    or the slot is owned by someone else or holds a non-companion; raises
    ``companion_not_found`` when the owner has no companion yet.

    Parameters:
        actor: the one driving the turn (the companion owner); a CurrentUser or
            a user id, resolved by the identity module.
        source: entry label (logging / telemetry only).
    """
    identity = get_companion(actor)
    if identity is None:
        raise CompanionError(
            "the user has no companion yet",
            error_code="companion_not_found",
        )
    return CompanionTurnSession(
        companion_id=identity.partner_id,
        owner_id=identity.config.owner_id,
        session_key=COMPANION_SESSION_KEY,
        source=source,
    )


def resolve_by_companion(
    companion_id: str,
    *,
    source: str = "auto",
) -> CompanionTurnSession:
    """Resolve by companion id (proactive: the scheduler hands it over).

    Loads the partner config, checks it is a companion, and validates that the
    owner account is still valid (re-looked through ``actor_for_account`` so a
    disabled / deleted owner is refused instead of silently running a turn).
    The caller should rebuild ``owner_id`` into an actor
    (``actor_for_account``) and run under the owner's user context, so the
    runner uses the owner's identity + companion:main and queues on the same
    lock as user chat.
    """
    config: PartnerConfig | None = get_partner_manager().load_config(companion_id)
    if config is None:
        raise CompanionError(
            f"companion {companion_id!r} not found",
            error_code="companion_not_found",
        )
    if not _is_companion(config):
        raise CompanionError(
            f"{companion_id!r} is not a companion",
            error_code="slot_not_companion",
        )
    owner = actor_for_account(config.owner_id)
    if owner is None:
        raise CompanionError(
            f"owner of {companion_id!r} not found or disabled",
            error_code="account_unavailable",
        )
    return CompanionTurnSession(
        companion_id=companion_id,
        owner_id=config.owner_id,
        session_key=COMPANION_SESSION_KEY,
        source=source,
    )

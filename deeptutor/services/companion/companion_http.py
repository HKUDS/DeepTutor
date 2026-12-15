"""Companion HTTP service logic (A5).

Pure(ish) logic that the thin FastAPI router in
``deeptutor.api.routers.companion_web`` delegates to. This keeps the route
handlers boring and makes the behaviour unit-testable without an app:

* **Error mapping** — a :class:`CompanionError` (or any other error) maps to an
  HTTP status + a user-safe detail. Unknown / unexpected errors are 500 and
  never leak a stack.
* **First-visit greeting** — after the user has confirmed a personality, one
  assistant message is written to ``companion:main`` (model input =
  ``greeting_brief()``). It is deduplicated by a deterministic id plus an
  atomic flag file, so rapid-click / refresh / retry never duplicate, and a
  failed write clears the claim so a later request can make it up. It is a
  user-triggered onboarding turn: it does not go through B's scheduler and
  does not touch the daily proactive cap.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

from deeptutor.multi_user.models import CurrentUser
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.partners.config.paths import get_partner_dir
from deeptutor.services.companion.companion_session import COMPANION_SESSION_KEY
from deeptutor.services.companion.identities import (
    CompanionError,
    CompanionIdentity,
    set_persona,
)
from deeptutor.services.companion.personas import UnknownPersonaError
from deeptutor.services.companion.prompts import greeting_brief
from deeptutor.services.partners.interaction import (
    actor_for_account,
    session_store_for,
)
from deeptutor.services.partners.manager import get_partner_manager
from deeptutor.services.partners.runtime import PartnerTurnOptions

__all__ = [
    "GreetingResult",
    "confirm_persona",
    "companion_detail",
    "companion_status",
    "ensure_greeting",
]


# ── HTTP error mapping ─────────────────────────────────────────────────

# Map keyed on ``error_code`` — never on message strings (messages are not
# a stable contract).
_COMPACTION_ERROR_TO_STATUS: dict[str, int] = {
    "actor_missing": 400,
    "actor_invalid": 400,
    "actor_empty": 400,
    "actor_mismatch": 403,
    "cross_account": 403,
    "account_unavailable": 404,
    "companion_not_found": 404,
    "slot_not_companion": 409,
    "create_lock_timeout": 503,
    "workspace_unresolvable": 500,
}

# User-facing details. 4xx reuse the curated string; everything unexpected
# falls to the generic line so no internal detail / stack ever leaks.
_USER_DETAIL: dict[str, str] = {
    "actor_missing": "Sign in to continue.",
    "actor_invalid": "Please sign in again.",
    "actor_empty": "Sign in to continue.",
    "actor_mismatch": "You can only access your own companion.",
    "cross_account": "This companion belongs to another account.",
    "account_unavailable": "This account can no longer reach its companion.",
    "companion_not_found": "No companion yet for this account.",
    "slot_not_companion": "This slot is not a companion.",
    "create_lock_timeout": "We are still setting up your companion. Try again shortly.",
    "workspace_unresolvable": "We could not resolve your workspace. Try again.",
}

_GENERIC_DETAIL = "Something went wrong. Please try again."


def companion_status(error: object) -> int:
    """HTTP status for *error*. Unknown / unexpected -> 500."""
    if isinstance(error, CompanionError):
        return _COMPACTION_ERROR_TO_STATUS.get(error.error_code, 500)
    if isinstance(error, UnknownPersonaError):
        return 422
    return 500


def companion_detail(error: object) -> str:
    """A user-safe detail string (no stack, no internal text)."""
    if isinstance(error, CompanionError):
        return _USER_DETAIL.get(error.error_code, _GENERIC_DETAIL)
    return _GENERIC_DETAIL


def companion_response(error: object) -> tuple[int, str]:
    """(status, detail) the router raises as an HTTPException."""
    return companion_status(error), companion_detail(error)


# ── first-visit greeting ──────────────────────────────────────────────

_GREETING_VERSION = "v1"
_GREETING_FLAG = "companion_greeting.flag"
# Mirrors the production runner: a model error is folded into the reply as
# ``Sorry, the turn failed: …`` rather than raising.
_GREETING_FAILURE_PREFIX = "Sorry, the turn failed: "


@dataclass(frozen=True)
class GreetingResult:
    """Whether a new greeting was written by this call."""

    companion_id: str
    sent: bool
    status: str  # "sent" | "already_sent" | "no_reply" | "claim_conflict"


def _greeting_id(companion_id: str) -> str:
    return f"cmp-greet-{_GREETING_VERSION}-{companion_id}"


def _greeting_flag(companion_id: str) -> Path:
    return get_partner_dir(companion_id) / _GREETING_FLAG


async def _run_greeting_turn(companion_id: str, owner_id: str, on_event=None) -> str:
    """Unpersisted greeting turn. The model input is ``greeting_brief()`` only
    (no learning context, no command handling). Raises on a model failure so
    the flag claim is cleared and the caller can retry."""
    owner = actor_for_account(owner_id)
    if owner is None:
        raise CompanionError("companion owner is unavailable", error_code="account_unavailable")
    manager = get_partner_manager()
    await manager.start_partner(companion_id)
    runner = manager.get_partner(companion_id).runner
    msg = InboundMessage(
        channel="web",
        sender_id="web",
        chat_id="companion",
        content=greeting_brief(),
        session_key_override=COMPANION_SESSION_KEY,
        actor=owner,
    )
    final = await runner.process_message(
        msg,
        on_event=on_event,
        options=PartnerTurnOptions(persist=False, allow_commands=False, capture_events=False),
    )
    final = (final or "").strip()
    if final.startswith(_GREETING_FAILURE_PREFIX):
        raise RuntimeError(final)
    return final


async def ensure_greeting(companion_id: str, owner_id: str, on_event=None) -> GreetingResult:
    """Write the one-time first-visit greeting to ``companion:main`` if not
    already present.

    The atomic flag file ``companion_greeting.flag`` in the companion dir is the
    dedupe key (content = the deterministic greeting id). The claim is created
    *before* the turn so two concurrent calls both pass the fast path yet only
    one claims the file and runs the LLM. On success the flag is rewritten to
    the id (completed); on any failure it is unlinked so a later request can
    re-claim and make the greeting up.
    """
    companion_id = companion_id.strip()
    if not companion_id:
        raise CompanionError("companion id is empty", error_code="invalid_companion_id")
    gid = _greeting_id(companion_id)
    flag = _greeting_flag(companion_id)

    # Fast path: an already-completed greeting means no LLM call at all.
    if flag.exists():
        try:
            existing = flag.read_text(encoding="utf-8").strip()
        except OSError:
            existing = ""
        if existing == gid:
            return GreetingResult(companion_id, False, "already_sent")

    # Claim (atomic, exclusive). A second concurrent caller gets
    # FileExistsError and treats the greeting as already owned.
    try:
        with open(flag, "x", encoding="utf-8") as handle:
            handle.write("claiming")
    except FileExistsError:
        try:
            existing = flag.read_text(encoding="utf-8").strip()
        except OSError:
            existing = ""
        if existing == gid:
            return GreetingResult(companion_id, False, "already_sent")
        return GreetingResult(companion_id, False, "claim_conflict")

    try:
        reply = await _run_greeting_turn(companion_id, owner_id, on_event)
        if not reply:
            flag.unlink(missing_ok=True)
            return GreetingResult(companion_id, False, "no_reply")
        store = session_store_for(companion_id, actor_for_account(owner_id))
        store.append(
            COMPANION_SESSION_KEY,
            "assistant",
            reply,
            channel="web",
            sender_id=companion_id,
            chat_id="companion",
            metadata={"greeting": True, "greeting_id": gid},
        )
    except Exception:
        # Any failure (model error, store write, actor lookup) releases the
        # claim so the next request can retry the greeting.
        flag.unlink(missing_ok=True)
        raise
    flag.write_text(gid, encoding="utf-8")
    return GreetingResult(companion_id, True, "sent")


# ── persona confirm (triggers the first greeting) ─────────────────────


async def confirm_persona(
    actor: CurrentUser, persona_id: str, on_event=None
) -> Tuple[CompanionIdentity, GreetingResult]:
    """Confirm / switch the companion's personality and, on the first
    confirmation, write the one-visit greeting to ``companion:main``.

    *persona_id* is validated by :func:`set_persona` and raises
    :class:`UnknownPersonaError` (HTTP 422) for an id outside the presets.
    Re-confirming the same persona is a no-op; the greeting flag in
    :func:`ensure_greeting` guarantees it is written at most once, so a
    re-confirm or a switch never re-sends it.
    """
    identity = set_persona(actor, persona_id)
    greeting = await ensure_greeting(identity.partner_id, actor.id, on_event)
    return identity, greeting

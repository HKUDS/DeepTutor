"""Proactive companion brain (A4).

A thin adapter over the shared proactive candidate pipeline
(``deeptutor.services.partners.companion_runtime.generate_candidate``): it
resolves the companion owner, enters that owner's ``user_context`` and calls
``PartnerRunner.run_proactive(trigger, is_current=...)``. There is no second
execution path here.

``PartnerRunner.run_proactive`` validates the trigger against the learning
agreement (``verified_brief``), checks ``is_current`` before every model
request, runs the turn on the ``partner`` capability with only the proactive
read tools registered (``partner_read``; ``stay_quiet`` for an optional check),
and never persists the turn (``persist=False``). The scheduler (module B)
passes its own task-validity check as ``is_current``; this adapter forwards it
unchanged and returns the ``PartnerCandidate`` outcome as-is:

* ``reply`` — the message text;
* ``silent`` — a genuine quiet turn;
* ``superseded`` — the event expired or lost its lease while the turn ran;
* turn failures raise (``CandidateError`` carries the model's retry advice) so
  the scheduler applies its retry/fail policy.
"""

from __future__ import annotations

from collections.abc import Callable

from deeptutor.services.companion.contracts import PartnerCandidate, Trigger
from deeptutor.services.partners.companion_runtime import generate_candidate


class ProactiveCompanionBrain:
    """A4 entry point; usable directly as the scheduler's ``candidate`` callable."""

    async def __call__(
        self,
        trigger: Trigger,
        is_current: Callable[[], bool],
    ) -> PartnerCandidate:
        return await generate_candidate(trigger, is_current)


def get_companion_brain() -> ProactiveCompanionBrain:
    """The active A brain instance."""
    return ProactiveCompanionBrain()


__all__ = ["ProactiveCompanionBrain", "get_companion_brain"]

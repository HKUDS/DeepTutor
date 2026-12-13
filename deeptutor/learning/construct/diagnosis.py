"""Differential Diagnosis state machine with dual write barriers and falsification log."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from .schemas import (
    FalsificationEntry,
    HypothesisClass,
    HypothesisEntry,
    KnowledgeGapCard,
)

MIN_DELAYED_TRANSFER_SECONDS = 6 * 3600  # >= 6 hours delay for genuine demonstrated mastery


class DiagnosisWriteBarrierError(ValueError):
    """Raised when an agent attempts to write a supported diagnosis without passing the gate."""


class DiagnosisGateReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    stop_probe_gate: str  # "held" | "passed"
    supported_write_gate: str  # "held" | "passed"
    allowed_write_class: str  # "surface-signal" | "suspected-blocker" | "supported-diagnosis"
    allowed_diagnosis_status: str
    barrier_reason: str = ""


def evaluate_diagnosis_gates(
    hypotheses: Sequence[HypothesisEntry],
    *,
    probe_count: int = 0,
    shared_intervention: bool = False,
    learner_requested_teaching: bool = False,
) -> DiagnosisGateReport:
    """Evaluate GitLearnOS's dual gates: Stop-probe Gate vs Supported-write Gate.

    - ``stop_probe_gate`` passes when remaining active classes share the next teaching
      intervention, the 1-3 probe budget is exhausted, or the learner asked to be taught.
      Stopping probes allows writing at most ``suspected-blocker``, never ``supported-diagnosis``.
    - ``supported_write_gate`` passes ONLY when a specific hypothesis has positive
      discriminating evidence AND every competing hypothesis that would change the
      teaching intervention has been ``ruled_out`` or ``falsified``.
    """
    supported = [
        h for h in hypotheses if h.status == "supported" and h.discriminating_evidence.strip()
    ]
    unresolved_action_changers = [
        h for h in hypotheses if h.status == "active" and h.changes_intervention
    ]

    if len(supported) == 1 and not unresolved_action_changers:
        return DiagnosisGateReport(
            stop_probe_gate="passed",
            supported_write_gate="passed",
            allowed_write_class="supported-diagnosis",
            allowed_diagnosis_status="source-supported",
            barrier_reason="",
        )

    can_stop_probing = shared_intervention or learner_requested_teaching or probe_count >= 3
    if can_stop_probing:
        reason = (
            "Stopped probing (shared intervention / budget / learner request), "
            "but intervention-changing alternatives remain unsplit; capped at suspected-blocker."
        )
        return DiagnosisGateReport(
            stop_probe_gate="passed",
            supported_write_gate="held",
            allowed_write_class="suspected-blocker",
            allowed_diagnosis_status="agent-hypothesis",
            barrier_reason=reason,
        )

    reason = (
        "Surface signal not yet discriminated: keep competing hypotheses active and ask "
        "1-3 smallest qualitative probes before writing a supported diagnosis."
    )
    return DiagnosisGateReport(
        stop_probe_gate="held",
        supported_write_gate="held",
        allowed_write_class="surface-signal",
        allowed_diagnosis_status="unknown",
        barrier_reason=reason,
    )


def enforce_diagnosis_gates(
    gap: KnowledgeGapCard,
    *,
    probe_count: int = 0,
    shared_intervention: bool = False,
    learner_requested_teaching: bool = False,
    strict: bool = True,
) -> KnowledgeGapCard:
    """Apply dual write barriers to ``gap``. Rejects ungrounded ``supported-diagnosis`` writes."""
    report = evaluate_diagnosis_gates(
        gap.hypotheses,
        probe_count=probe_count,
        shared_intervention=shared_intervention,
        learner_requested_teaching=learner_requested_teaching,
    )
    if (
        strict
        and gap.write_class == "supported-diagnosis"
        and report.supported_write_gate != "passed"
    ):
        raise DiagnosisWriteBarrierError(report.barrier_reason)

    return gap.model_copy(
        update={
            "stop_probe_gate": report.stop_probe_gate,
            "supported_write_gate": report.supported_write_gate,
            "write_class": report.allowed_write_class,
            "diagnosis_status": report.allowed_diagnosis_status,
            "barrier_reason": report.barrier_reason,
        }
    )


def falsify_hypothesis(
    gap: KnowledgeGapCard,
    hypothesis_class: HypothesisClass,
    *,
    contradicting_evidence: str,
    evidence_ref: str = "",
) -> KnowledgeGapCard:
    """Mark a retracted hypothesis ``falsified`` and preserve it in ``falsification_log``."""
    updated_hyps: list[HypothesisEntry] = []
    found = False
    for entry in gap.hypotheses:
        if entry.hypothesis_class == hypothesis_class:
            found = True
            updated_hyps.append(
                entry.model_copy(
                    update={
                        "status": "falsified",
                        "discriminating_evidence": contradicting_evidence,
                        "evidence_ref": evidence_ref or entry.evidence_ref,
                    }
                )
            )
        else:
            updated_hyps.append(entry)
    if not found:
        updated_hyps.append(
            HypothesisEntry(
                hypothesis_class=hypothesis_class,
                status="falsified",
                discriminating_evidence=contradicting_evidence,
                evidence_ref=evidence_ref,
            )
        )
    new_log = [
        *gap.falsification_log,
        FalsificationEntry(
            hypothesis_class=hypothesis_class,
            contradicting_evidence=contradicting_evidence,
            evidence_ref=evidence_ref,
            result="falsified",
        ),
    ]
    return gap.model_copy(update={"hypotheses": updated_hyps, "falsification_log": new_log})


def apply_contradiction_inquiry(
    gap: KnowledgeGapCard,
    *,
    new_failure_observation: str,
    evidence_id: str,
) -> KnowledgeGapCard:
    """Open a contradiction inquiry when a previously ``demonstrated`` point fails."""
    existing_classes = {h.hypothesis_class for h in gap.hypotheses}
    seeded = list(gap.hypotheses)
    for cls in (
        HypothesisClass.TRANSFER_FAILURE,
        HypothesisClass.MASTERY_OVERESTIMATED,
        HypothesisClass.INCIDENTAL,
    ):
        if cls not in existing_classes:
            seeded.append(HypothesisEntry(hypothesis_class=cls, status="active"))
    evidence_ids = list(dict.fromkeys([*gap.evidence_ids, evidence_id]))
    return gap.model_copy(
        update={
            "resolution": "needs-check",
            "mastery": "learning",
            "observable_problem": new_failure_observation,
            "hypotheses": seeded,
            "stop_probe_gate": "held",
            "supported_write_gate": "held",
            "write_class": "surface-signal",
            "evidence_ids": evidence_ids,
            "next_action": "Contradiction with prior mastery: run one discriminating probe "
            "(forgetting vs transfer-failure vs overestimated prior mastery).",
        }
    )


def apply_external_resolution(
    gap: KnowledgeGapCard,
    *,
    channel: str,
    resolution_summary: str,
    evidence_id: str,
    schedule_delayed_check: bool = True,
) -> KnowledgeGapCard:
    """Reconcile external teacher/class resolution: stop redundant AI teaching, keep mastery honest."""
    evidence_ids = list(dict.fromkeys([*gap.evidence_ids, evidence_id]))
    next_action = (
        "Retire redundant AI explanation; run delayed independent transfer check later."
        if schedule_delayed_check
        else "Resolved externally; no follow-up review requested."
    )
    # Resolution never auto-upgrades mastery to demonstrated without delayed independent transfer.
    new_mastery = "learning" if gap.mastery != "demonstrated" else "demonstrated"
    return gap.model_copy(
        update={
            "resolution": "resolved",
            "mastery": new_mastery,
            "external_resolution_summary": f"[{channel}] {resolution_summary}",
            "evidence_ids": evidence_ids,
            "next_action": next_action,
        }
    )


def promote_mastery_with_delayed_transfer(
    gap: KnowledgeGapCard,
    *,
    independent: bool,
    novel_transfer: bool,
    elapsed_seconds: float,
    evidence_id: str,
) -> KnowledgeGapCard:
    """Upgrade mastery to ``demonstrated`` ONLY on delayed independent novel transfer."""
    evidence_ids = list(dict.fromkeys([*gap.evidence_ids, evidence_id]))
    if independent and novel_transfer and elapsed_seconds >= MIN_DELAYED_TRANSFER_SECONDS:
        return gap.model_copy(
            update={
                "resolution": "resolved",
                "mastery": "demonstrated",
                "evidence_ids": evidence_ids,
                "next_action": "Mastery demonstrated via delayed independent transfer.",
            }
        )
    return gap.model_copy(
        update={
            "mastery": "learning",
            "evidence_ids": evidence_ids,
            "next_action": "Immediate or assisted success stays 'learning'; schedule delayed novel transfer check.",
        }
    )

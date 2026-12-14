"""Deterministic acceptance tests for GitLearnOS differential diagnosis & model cards."""

from __future__ import annotations

from pathlib import Path

import pytest

from deeptutor.learning.construct import (
    DiagnosisWriteBarrierError,
    HypothesisClass,
    HypothesisEntry,
    KnowledgeConstructService,
    KnowledgeGapCard,
    ModelPromotionError,
    ReusableModelCard,
    TargetedVariantSpec,
    VariantContractError,
    apply_contradiction_inquiry,
    validate_targeted_variant,
)


def test_differential_diagnosis_dual_write_gates_and_falsification_log(tmp_path: Path) -> None:
    svc = KnowledgeConstructService(
        db_path=tmp_path / "timeline.sqlite3",
        projection_root=tmp_path / "tree",
    )

    # 1. Surface complaint with unsplit competing hypotheses MUST NOT write supported-diagnosis
    unsplit_gap = KnowledgeGapCard(
        gap_id="gap-quadratic-max",
        subject="math",
        knowledge_id="math/quadratics/max-min",
        situation_fingerprint="quadratic-max-opening-direction",
        observable_problem="Learner says: cannot find the maximum of a quadratic.",
        write_class="supported-diagnosis",
        hypotheses=[
            HypothesisEntry(
                hypothesis_class=HypothesisClass.CONCEPT_UNESTABLISHED, status="active"
            ),
            HypothesisEntry(
                hypothesis_class=HypothesisClass.PROCEDURE_UNAVAILABLE, status="active"
            ),
            HypothesisEntry(hypothesis_class=HypothesisClass.CALCULATION_ERROR, status="active"),
        ],
    )
    with pytest.raises(DiagnosisWriteBarrierError):
        svc.record_diagnosis_gap(unsplit_gap, probe_count=0, strict_gates=True)

    # 2. Shared intervention stops probing, but caps write_class at suspected-blocker
    suspected_gap = unsplit_gap.model_copy(update={"write_class": "surface-signal"})
    saved_suspected, receipt = svc.record_diagnosis_gap(
        suspected_gap,
        probe_count=2,
        shared_intervention=True,
    )
    assert saved_suspected.stop_probe_gate == "passed"
    assert saved_suspected.supported_write_gate == "held"
    assert saved_suspected.write_class == "suspected-blocker"
    assert receipt.applied is True

    # 3. Falsifying a hypothesis preserves it in falsification_log (never deletes it)
    after_falsify, _ = svc.falsify_gap_hypothesis(
        "gap-quadratic-max",
        HypothesisClass.CALCULATION_ERROR,
        contradicting_evidence="Qualitative probe without arithmetic still picked wrong opening.",
        evidence_ref="probe:1",
    )
    assert len(after_falsify.falsification_log) == 1
    assert after_falsify.falsification_log[0].hypothesis_class == HypothesisClass.CALCULATION_ERROR

    # 4. Positive discriminating evidence + ruled-out action-changing alternatives passes supported gate
    supported_gap = after_falsify.model_copy(
        update={
            "write_class": "supported-diagnosis",
            "hypotheses": [
                HypothesisEntry(
                    hypothesis_class=HypothesisClass.CONCEPT_UNESTABLISHED,
                    status="supported",
                    discriminating_evidence="Predicted upward opening for y=-2x^2+4x+1.",
                ),
                HypothesisEntry(
                    hypothesis_class=HypothesisClass.PROCEDURE_UNAVAILABLE,
                    status="ruled_out",
                ),
                HypothesisEntry(
                    hypothesis_class=HypothesisClass.CALCULATION_ERROR,
                    status="falsified",
                ),
            ],
        }
    )
    saved_supported, _ = svc.record_diagnosis_gap(supported_gap, probe_count=2)
    assert saved_supported.supported_write_gate == "passed"
    assert saved_supported.write_class == "supported-diagnosis"


def test_external_teacher_resolution_vs_delayed_transfer_mastery_and_contradiction(
    tmp_path: Path,
) -> None:
    svc = KnowledgeConstructService(db_path=tmp_path / "timeline.sqlite3")
    gap = KnowledgeGapCard(
        gap_id="gap-lenz-reversal",
        subject="physics",
        knowledge_id="physics/em-induction/lenz-law",
        situation_fingerprint="dual-stage-flux-reversal",
        observable_problem="Misses current direction reversal when magnet reverses motion.",
        mastery="learning",
    )
    svc.record_diagnosis_gap(gap)

    # Teacher resolves it -> resolution='resolved', mastery stays 'learning' (NOT demonstrated!)
    resolved, _ = svc.reconcile_external_feedback(
        "gap-lenz-reversal",
        channel="teacher",
        resolution_summary="Teacher drew two-stage flux-time graph in class.",
        evidence_id="teacher:note-1",
    )
    assert resolved.resolution == "resolved"
    assert resolved.mastery == "learning"

    # Immediate imitation (300s) does NOT earn demonstrated mastery
    imm, _ = svc.record_transfer_check(
        "gap-lenz-reversal",
        independent=True,
        novel_transfer=True,
        elapsed_seconds=300.0,
        evidence_id="rev:imm",
    )
    assert imm.mastery == "learning"

    # Delayed independent novel transfer (>=6h) earns demonstrated mastery
    demo, _ = svc.record_transfer_check(
        "gap-lenz-reversal",
        independent=True,
        novel_transfer=True,
        elapsed_seconds=2 * 86400.0,
        evidence_id="rev:delayed",
    )
    assert demo.mastery == "demonstrated"

    # Contradiction on a previously demonstrated point opens competing hypotheses
    contradicted = apply_contradiction_inquiry(
        demo,
        new_failure_observation="Failed coil-withdrawal variant on quiz.",
        evidence_id="quiz:99",
    )
    assert contradicted.resolution == "needs-check"
    assert contradicted.mastery == "learning"
    classes = {h.hypothesis_class for h in contradicted.hypotheses}
    assert HypothesisClass.TRANSFER_FAILURE in classes
    assert HypothesisClass.MASTERY_OVERESTIMATED in classes


def test_reusable_model_promotion_gate_variant_contract_and_overrides(tmp_path: Path) -> None:
    svc = KnowledgeConstructService(db_path=tmp_path / "timeline.sqlite3")

    weak_model = ReusableModelCard(
        model_id="model-chain-rule",
        title="Composite Chain Rule",
        subject="math",
        knowledge_id="math/calculus/chain-rule",
        one_sentence="Differentiate outer function, then multiply by inner derivative.",
        recognition_cues=["Nested expression f(g(x))"],
        answer_structure=["Identify u=g(x)", "Compute f'(u)", "Multiply by g'(x)"],
        common_traps=["Forgetting inner factor"],
        promotion_evidence_ids=["ev:only-one"],
        synthesis_source="agent-hypothesis",
    )
    # Single observation cannot promote to active
    with pytest.raises(ModelPromotionError):
        svc.save_model_card(weak_model, promote=True)

    # Two distinct observations pass promotion gate
    strong_model = weak_model.model_copy(update={"promotion_evidence_ids": ["ev:1", "ev:2"]})
    promoted, receipt = svc.save_model_card(strong_model, promote=True)
    assert promoted.status == "active"
    assert receipt.applied is True

    # Natural-language one-turn override 'do_not_store' skips commit
    skipped_receipt = svc.save_model_card(
        strong_model.model_copy(update={"model_id": "model-skip"}),
        promote=False,
        user_utterance="这题只解答，别记入档案",
    )[1]
    assert skipped_receipt.applied is False
    assert skipped_receipt.override_directive == "do_not_store"

    # Variant contract requires non-empty attribution and fresh question
    with pytest.raises(VariantContractError):
        validate_targeted_variant(
            TargetedVariantSpec(
                target_kp_id="math/calculus/chain-rule",
                target_gap_id="gap-chain",
                original_problem="f(x) = sin(2x+1)",
                variant_question="f(x) = sin(2x+1)",
                measured_step="inner derivative",
                why_this_question="Same problem",
            )
        )

    valid = validate_targeted_variant(
        TargetedVariantSpec(
            target_kp_id="math/calculus/chain-rule",
            target_gap_id="gap-chain",
            original_problem="f(x) = sin(2x+1), find f'(x)",
            variant_question="g(x) = cos(3x^2 - 1), find g'(0)",
            held_constant_dimensions=["outer trig derivative"],
            measured_step="inner polynomial derivative multiplication",
            why_this_question="Isolates inner-factor omission without adding implicit differentiation.",
        )
    )
    assert valid.target_gap_id == "gap-chain"

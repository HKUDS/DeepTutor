"""Benchmark & invariant tests for the symbolic/numeric math verification checker."""

from __future__ import annotations

from pathlib import Path

import yaml

from deeptutor.services.math_verify.checker import verify_relation_claim
from deeptutor.services.math_verify.extractor import extract_verifiable_formulas
from deeptutor.services.math_verify.models import Verdict

FIXTURES_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "math_verify_cases.yaml"


def _evaluate_markdown_verdict(markdown: str) -> tuple[str, list[dict]]:
    """Aggregate claim verdicts for a single-formula markdown snippet."""

    formulas, _ = extract_verifiable_formulas(markdown, max_formulas=10)
    if not formulas:
        return "skip", []

    items = [
        verify_relation_claim(formula.formula_key, claim)
        for formula in formulas
        for claim in formula.claims
    ]
    if not items:
        return "skip", []
    if any(item.verdict == Verdict.INVALID for item in items):
        return "invalid", [item.to_dict() for item in items]
    if all(item.verdict == Verdict.VALID for item in items):
        return "valid", [item.to_dict() for item in items]
    return "undecidable", [item.to_dict() for item in items]


def test_labeled_benchmark_zero_false_invalid_and_high_recall() -> None:
    dataset = yaml.safe_load(FIXTURES_PATH.read_text(encoding="utf-8"))
    cases = dataset["cases"]
    assert len(cases) >= 80, f"Expected >=80 benchmark cases, got {len(cases)}"

    false_invalids: list[str] = []
    valid_total = 0
    valid_hits = 0
    invalid_total = 0
    invalid_hits = 0
    mismatches: list[str] = []

    for case in cases:
        cid = case["id"]
        expected = case["expected"]
        actual, details = _evaluate_markdown_verdict(case["markdown"])

        if expected != "invalid" and actual == "invalid":
            false_invalids.append(f"{cid}: expected={expected}, got=invalid ({details})")

        if expected == "valid":
            valid_total += 1
            if actual == "valid":
                valid_hits += 1
            else:
                mismatches.append(f"{cid}: expected=valid, got={actual} ({details})")
        elif expected == "invalid":
            invalid_total += 1
            if actual == "invalid":
                invalid_hits += 1
                # Every invalid verdict MUST carry counterexample / numeric evidence
                inv_items = [d for d in details if d["verdict"] == "invalid"]
                assert inv_items and inv_items[0]["evidence"] is not None, (
                    f"{cid} missing counterexample evidence: {details}"
                )
                assert "lhs" in inv_items[0]["evidence"] and "rhs" in inv_items[0]["evidence"]
            else:
                mismatches.append(f"{cid}: expected=invalid, got={actual} ({details})")
        elif expected != actual:
            mismatches.append(f"{cid}: expected={expected}, got={actual} ({details})")

    # Hard acceptance gate 1: ZERO false "invalid" verdicts across valid/undecidable/skip cases
    assert false_invalids == [], "False INVALID verdicts detected:\n" + "\n".join(false_invalids)

    # Hard acceptance gate 2: valid recall >= 80%
    valid_recall = valid_hits / max(1, valid_total)
    assert valid_recall >= 0.80, (
        f"Valid recall {valid_recall:.1%} < 80%. Mismatches:\n" + "\n".join(mismatches)
    )

    # Hard acceptance gate 3: invalid detection recall >= 90%
    invalid_recall = invalid_hits / max(1, invalid_total)
    assert invalid_recall >= 0.90, (
        f"Invalid recall {invalid_recall:.1%} < 90%. Mismatches:\n" + "\n".join(mismatches)
    )

    # Also enforce exact match across our curated regression suite
    assert mismatches == [], "Benchmark mismatches:\n" + "\n".join(mismatches)

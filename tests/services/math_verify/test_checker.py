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


def test_exact_decimal_and_close_constant_comparisons() -> None:
    for tex in (
        "0.1+0.2=0.3",
        "0.3-0.2=0.1",
        "1.2+2.4=3.6",
        ".5^2=0.25",
        r"\sqrt{0.25}=0.5",
        "0.1x+0.2x=0.3x",
        "10^{-70}>0",
        r"10^{-400}\ne 0",
        "10^{20}<10^{20}+1",
        "0.123456789012345678901>0.123456789012345678900",
    ):
        assert _evaluate_markdown_verdict(f"${tex}$")[0] == "valid", tex

    for tex in (
        "0.1+0.2>0.3",
        r"0.1+0.2\ne 0.3",
        "10^{-70}=0",
        "10^{-400}=0",
        "10^{20}=10^{20}+1",
        "10^{100}+1=10^{100}",
        "1=1.000000000000000001",
        "x+10^{-70}=x",
    ):
        verdict, items = _evaluate_markdown_verdict(f"${tex}$")
        assert verdict == "invalid", tex
        if "=" in tex:
            evidence = items[0]["evidence"]
            assert evidence["lhs"] != evidence["rhs"], tex


def test_equations_are_not_universal_identities() -> None:
    for tex in (
        "2x=x+1",
        "x+1=2x",
        "x^2=5x-6",
        "x^2-5x+6=0",
        "x^2=x",
        "x^2+2x=2x^2+3",
    ):
        verdict, items = _evaluate_markdown_verdict(f"${tex}$")
        assert verdict == "undecidable", tex
        assert items[0]["reason"] == "missing_assumptions"


def test_logical_derivations_stay_whole() -> None:
    for tex in (
        r"x+1=2x\Rightarrow x=1",
        r"2x=4\implies x=2",
        r"x^2=1\iff x=1",
        r"x+1=2x\Longleftrightarrow x=1",
        r"\begin{aligned}x+1&=2x\\&\Rightarrow x=1\end{aligned}",
        "x+1=2x ⇒ x=1",
    ):
        verdict, items = _evaluate_markdown_verdict("$$" + tex + "$$")
        assert verdict == "undecidable", tex
        assert len(items) == 1
        assert items[0]["reason"] == "unsupported_construct"


def test_nonpolynomial_equations_require_context() -> None:
    for tex in (
        r"\sqrt{x}=x-2",
        "2^x=x+2",
        r"\cos x=x",
        r"\sin x=\cos x",
        r"\frac{1}{x}=x+1",
        r"x=\sin x",
        r"\ln x=2^x",
    ):
        verdict, items = _evaluate_markdown_verdict(f"${tex}$")
        assert verdict == "undecidable", tex
        assert items[0]["reason"] == "missing_assumptions"
    assert _evaluate_markdown_verdict(r"$\cos x+1=\cos x+2$")[0] == "invalid"


def test_counterexample_keeps_difference_when_display_values_round_together() -> None:
    for tex in ("10^{150}+1=10^{150}", "x+10^{150}=x+10^{150}+1"):
        verdict, items = _evaluate_markdown_verdict(f"${tex}$")
        assert verdict == "invalid"
        evidence = items[0]["evidence"]
        assert evidence["difference"] == ("1" if tex.startswith("10") else "-1")


def test_aligned_equations_restart_without_resetting_span_indices() -> None:
    verdict, items = _evaluate_markdown_verdict(
        r"$$\begin{aligned}x^2-5x+6&=0\\x^2&=5x-6\end{aligned}$$"
    )
    assert verdict == "undecidable"
    assert [item["relation_index"] for item in items] == [0, 1]
    assert [item["reason"] for item in items] == ["missing_assumptions"] * 2

    for row in (r"&=x^2+1", r"x^2+2x+1&=x^2+1"):
        verdict, items = _evaluate_markdown_verdict(
            r"$$\begin{aligned}(x+1)^2&=x^2+2x+1\\" + row + r"\end{aligned}$$"
        )
        assert items[0]["verdict"] == "valid"
        assert verdict == ("invalid" if row.startswith("&") else "undecidable")

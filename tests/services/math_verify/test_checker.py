"""Benchmark & invariant tests for the symbolic/numeric math verification checker."""

from __future__ import annotations

from pathlib import Path

import sympy as sp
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


def test_conditions_are_not_refuted_by_sampling() -> None:
    for tex in (
        r"\frac{1}{2}mv^2 = mgh",
        "F - mg = ma",
        r"qvB = \frac{mv^2}{r}",
        r"mg\sin\theta = \mu mg\cos\theta",
        "(x+2)^2 = x^2 + 36",
        r"\tan A+\tan B+\tan C = \tan A\tan B\tan C",
        "a^2 + b^2 = 2ab",
        "F = ma = mg",
    ):
        verdict, items = _evaluate_markdown_verdict(f"${tex}$")
        assert verdict == "undecidable", tex
        assert {item["reason"] for item in items} == {"missing_assumptions"}, tex


def test_wrong_rewrites_need_a_trivial_solution_or_a_split_function() -> None:
    # The first equation of each pair has a useful solution; the second does not.
    for condition, mistake in (
        ("(x+2)^2 = x^2 + 36", "(x+3)^2 = x^2 + 9"),
        ("(a+b)^2 = 4ab", "(a+b)^2 = a^2 + b^2"),
        (r"\cos 2x = \sin^2 x", r"\cos 2x = 1 + 2\sin^2 x"),
        (r"\sqrt{x+5} = \sqrt{x} + 1", r"\sqrt{x+y} = \sqrt{x} + \sqrt{y}"),
        (r"\frac{1}{x}+\frac{1}{y} = \frac{4}{x+y}", r"\frac{1}{x}+\frac{1}{y} = \frac{1}{x+y}"),
        ("C(1-r) = Cr", "a(b+c) = ab + c"),
        (r"(x+\sqrt{2})^2 = x^2 + \pi x", r"(x+\sqrt{2})^2 = x^2 + 2"),
        ("x-(y-z) = xyz", "x-(y-z) = x-y-z"),
    ):
        assert _evaluate_markdown_verdict(f"${condition}$")[0] == "undecidable", condition
        assert _evaluate_markdown_verdict(f"${mistake}$")[0] == "invalid", mistake


def test_implicit_time_dependence_is_not_differentiated_as_a_constant() -> None:
    for tex in (
        r"\frac{d}{dt}(mv) = F",
        r"\frac{d}{dt}\left(\frac{1}{2}mv^2\right) = mva",
        r"\frac{dN}{dt} = -\lambda N",
    ):
        verdict, items = _evaluate_markdown_verdict(f"${tex}$")
        assert verdict == "undecidable", tex
        assert items[0]["reason"] == "unsupported_construct"
    # A critical-point condition is an equation, not an evaluation.
    assert _evaluate_markdown_verdict(r"$\frac{d}{dx}(x^2-4x) = 0$")[0] == "undecidable"
    assert _evaluate_markdown_verdict(r"$\frac{d}{dx}(5x) = 3$")[0] == "invalid"


def test_rounded_decimals_are_reported_as_rounded() -> None:
    for tex in (r"\pi = 3.14", r"\pi = 3.1415", r"\frac{1}{3} = 0.333", r"\sqrt{2} = 1.414"):
        verdict, items = _evaluate_markdown_verdict(f"${tex}$")
        assert verdict == "undecidable", tex
        assert items[0]["reason"] == "rounded_value"
    for tex in (r"\pi = 3.24", "0.1+0.2 = 0.31", r"\frac{1}{3} = 0.34"):
        assert _evaluate_markdown_verdict(f"${tex}$")[0] == "invalid", tex


def test_explicit_product_ends_a_function_argument() -> None:
    from deeptutor.services.math_verify.parser import parse_relation_sides

    for tex, expected in (
        (r"\sin x \cdot \cos x", "sin(x)*cos(x)"),
        (r"\ln x \times 2", "2*log(x)"),
        (r"\cos x^2 \cdot 2x", "2*x*cos(x**2)"),
        (r"\log_2 8 \cdot 3", "9"),
        (r"\sin 2x", "sin(2*x)"),
        (r"\sin 2 \cdot 30^\circ", "sqrt(3)/2"),
    ):
        parsed = parse_relation_sides(tex, "0").candidates[0].lhs
        assert (parsed - sp.sympify(expected)).simplify() == 0, tex
    for tex in (
        r"\frac{d}{dx} \sin^2 x = 2\sin x \cdot \cos x",
        r"\log_2 8 \cdot \log_3 9 = 6",
        r"\frac{d}{dx}(\sin x e^x) = \cos x e^x + \sin x e^x",
    ):
        assert _evaluate_markdown_verdict(f"${tex}$")[0] == "valid", tex

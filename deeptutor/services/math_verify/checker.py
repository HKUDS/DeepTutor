"""Deterministic symbolic + arbitrary-precision counterexample verifier.

Core invariant:
- ``VALID`` requires a **symbolic** proof across at least one standard
  mathematical interpretation of the formula (or 50-digit exact evaluation for
  closed constant expressions with no free variables).
- ``INVALID`` requires a **verified rational counterexample** inside the real
  domain under **every** candidate interpretation, and is suppressed when the
  identity holds under positive-variable assumptions (``missing_assumptions``)
  or looks like a conditional equation to solve.
- Everything else returns ``UNDECIDABLE`` with a structured reason code.
"""

from __future__ import annotations

from dataclasses import dataclass
import random
import re
import time
from typing import Any

import sympy as sp

from .models import RelationClaim, UndecidableReason, Verdict, VerifyItem
from .parser import ParsedCandidate, parse_relation_sides

_OPERATOR_TEX_RE = re.compile(r"\\(?:frac\s*\{\s*(?:\\mathrm\{d\}|d)|sum|prod)(?![A-Za-z])")

# Deterministic human-friendly rational test pool: small integers first so
# counterexamples shown in tooltips (e.g. a=1, b=2 -> lhs=9, rhs=5) are easy
# for learners to verify mentally, followed by non-degenerate rationals.
_SMALL_POSITIVE_POOL: tuple[sp.Rational, ...] = (
    sp.Integer(2),
    sp.Integer(3),
    sp.Integer(1),
    sp.Integer(4),
    sp.Rational(1, 2),
    sp.Rational(3, 2),
    sp.Rational(2, 3),
    sp.Integer(5),
    sp.Rational(5, 2),
    sp.Rational(3, 4),
    sp.Rational(4, 3),
    sp.Integer(6),
    sp.Rational(7, 3),
    sp.Rational(5, 4),
)

_INTEGER_POOL: tuple[sp.Integer, ...] = tuple(sp.Integer(k) for k in (2, 3, 4, 5, 1, 6, 7, 8))


@dataclass(frozen=True)
class _CandidateResult:
    verdict: Verdict
    evidence: dict[str, Any] | None = None
    reason: UndecidableReason | None = None


def _integer_constrained_names(lhs: sp.Expr, rhs: sp.Expr) -> set[str]:
    names: set[str] = set()
    for expr in (lhs, rhs):
        for node in expr.atoms(sp.factorial, sp.binomial):
            for sym in node.free_symbols:
                names.add(sym.name)
        for node in expr.atoms(sp.Sum, sp.Product):
            for sym in node.free_symbols:
                names.add(sym.name)
    return names


def _rebind_assumptions(
    lhs: sp.Expr,
    rhs: sp.Expr,
    *,
    positive: bool,
    int_names: set[str],
) -> tuple[sp.Expr, sp.Expr]:
    free = lhs.free_symbols | rhs.free_symbols
    if not free:
        return lhs, rhs
    mapping: dict[sp.Symbol, sp.Symbol] = {}
    for sym in free:
        if sym.name in int_names:
            mapping[sym] = (
                sp.Symbol(sym.name, integer=True, positive=True)
                if positive
                else sp.Symbol(sym.name, integer=True, nonnegative=True)
            )
        else:
            mapping[sym] = (
                sp.Symbol(sym.name, real=True, positive=True)
                if positive
                else sp.Symbol(sym.name, real=True)
            )
    return lhs.xreplace(mapping), rhs.xreplace(mapping)


def _normalize_floats_if_present(expr: sp.Expr) -> sp.Expr:
    if not expr.has(sp.Float):
        return expr
    try:
        return sp.nsimplify(expr, rational=True)
    except Exception:
        return expr


def _is_symbolically_zero(diff: sp.Expr) -> bool:
    """Apply a fast cascade of algebraic/trig simplifications to prove ``diff == 0``."""

    if diff == 0 or diff is sp.S.Zero:
        return True

    # Exact rational conversion only when exact decimal floats (e.g. 0.5 = 1/2) appear.
    candidates = [diff]
    if diff.has(sp.Float):
        rationalized = _normalize_floats_if_present(diff)
        if rationalized != diff:
            candidates.append(rationalized)

    for expr in candidates:
        if expr == 0:
            return True
        try:
            if sp.expand(expr) == 0:
                return True
        except Exception:
            pass
        try:
            if not expr.has(sp.sin, sp.cos, sp.tan, sp.cot, sp.sec, sp.csc, sp.log, sp.exp):
                if sp.cancel(expr) == 0:
                    return True
        except Exception:
            pass
        try:
            if expr.has(sp.sin, sp.cos, sp.tan, sp.cot, sp.sec, sp.csc, sp.asin, sp.acos, sp.atan):
                if sp.trigsimp(expr) == 0:
                    return True
        except Exception:
            pass
        try:
            if expr.has(sp.log):
                if sp.simplify(sp.logcombine(expr, force=False)) == 0:
                    return True
        except Exception:
            pass
        try:
            if sp.simplify(expr) == 0:
                return True
        except Exception:
            pass
    return False


def _is_nonzero_constant(diff: sp.Expr) -> bool:
    """Return True if ``diff`` simplifies to a constant strictly different from 0."""

    for candidate in (diff, sp.expand(diff), sp.simplify(diff)):
        if not candidate.free_symbols and not candidate.has(sp.core.function.AppliedUndef):
            try:
                val = complex(candidate.evalf(40))
                if abs(val) > 1e-25:
                    return True
            except Exception:
                continue
    return False


def _format_sympy_value(exact_expr: sp.Expr, numeric_val: sp.Expr) -> str:
    """Format a substituted value cleanly for user-facing counterexample display."""

    if exact_expr.is_Integer or exact_expr.is_Rational:
        s = str(exact_expr)
        if len(s) <= 12:
            return s
    try:
        re_part, im_part = numeric_val.as_real_imag()
        if abs(float(im_part)) < 1e-30:
            val = float(re_part)
            if abs(val - round(val)) < 1e-12 and abs(val) < 1e12:
                return str(int(round(val)))
            return f"{val:.6g}"
        return f"{float(re_part):.4g}{float(im_part):+.4g}i"
    except Exception:
        return str(exact_expr)[:24]


def _generate_sample_points(
    symbols: list[sp.Symbol],
    int_names: set[str],
    *,
    max_points: int = 32,
) -> list[dict[sp.Symbol, sp.Rational]]:
    ordered = sorted(symbols, key=lambda s: s.name)
    k = len(ordered)
    points: list[dict[sp.Symbol, sp.Rational]] = []
    seen: set[tuple[sp.Rational, ...]] = set()

    def _add(vals: tuple[sp.Rational, ...]) -> None:
        if vals not in seen and len(points) < max_points:
            seen.add(vals)
            points.append(dict(zip(ordered, vals, strict=True)))

    def _pool_for(sym: sp.Symbol) -> tuple[sp.Rational, ...]:
        return _INTEGER_POOL if sym.name in int_names else _SMALL_POSITIVE_POOL

    # Tier 1: clean small-integer tuples (1..4) for readable tooltips
    small_tiers = (
        (sp.Integer(1), sp.Integer(2), sp.Integer(3)),
        (sp.Integer(2), sp.Integer(3), sp.Integer(4)),
    )
    if k == 1:
        for v in _pool_for(ordered[0])[:14]:
            _add((v,))
    elif k == 2:
        p0, p1 = _pool_for(ordered[0]), _pool_for(ordered[1])
        # Distinct pairs first (avoids symmetric coincidences like a=b), then equal pairs
        for a in p0[:5]:
            for b in p1[:5]:
                if a != b:
                    _add((a, b))
        for a in small_tiers[0]:
            _add((a, a))
    else:
        # Distinct small values per variable first
        base_vals = [_pool_for(sym)[idx % len(_pool_for(sym))] for idx, sym in enumerate(ordered)]
        _add(tuple(base_vals))
        shifted_vals = [
            _pool_for(sym)[(idx + 1) % len(_pool_for(sym))] for idx, sym in enumerate(ordered)
        ]
        _add(tuple(shifted_vals))

    # Tier 2: deterministic pseudo-random combinations with a fixed seed
    rng = random.Random(20261213 + k)  # noqa: S311 - deterministic math test sampling, not crypto
    attempts = 0
    while len(points) < max_points and attempts < max_points * 6:
        attempts += 1
        combo = tuple(rng.choice(_pool_for(sym)) for sym in ordered)
        _add(combo)

    return points


def _eval_closed_numeric_pair(
    lhs: sp.Expr,
    rhs: sp.Expr,
    *,
    allow_complex: bool,
) -> tuple[sp.Expr, sp.Expr, float, float] | None:
    """Evaluate closed (no-free-symbol) ``lhs`` and ``rhs`` to 50 digits.

    Returns ``(v_l, v_r, abs_diff, scale)`` or ``None`` if undefined / out of real domain.
    """

    if lhs.has(sp.oo, -sp.oo, sp.zoo, sp.nan) or rhs.has(sp.oo, -sp.oo, sp.zoo, sp.nan):
        return None
    try:
        v_l = lhs.evalf(50)
        v_r = rhs.evalf(50)
        re_l, im_l = v_l.as_real_imag()
        re_r, im_r = v_r.as_real_imag()
        if not (re_l.is_Float or re_l.is_Integer or re_l.is_Rational):
            return None
        if not (re_r.is_Float or re_r.is_Integer or re_r.is_Rational):
            return None
        im_l_f = abs(float(im_l))
        im_r_f = abs(float(im_r))
        if not allow_complex and (im_l_f > 1e-30 or im_r_f > 1e-30):
            return None
        diff_val = abs(complex(float(re_l) - float(re_r), float(im_l) - float(im_r)))
        mag_l = abs(complex(float(re_l), float(im_l)))
        mag_r = abs(complex(float(re_r), float(im_r)))
        scale = max(1.0, mag_l, mag_r)
        return v_l, v_r, diff_val, scale
    except Exception:
        return None


def _check_closed_relation(lhs: sp.Expr, op: str, rhs: sp.Expr) -> _CandidateResult:
    """Verify a relation with zero free variables."""

    allow_complex = bool(lhs.has(sp.I) or rhs.has(sp.I))
    if op == "=":
        if _is_symbolically_zero(lhs - rhs):
            return _CandidateResult(verdict=Verdict.VALID, evidence={"method": "symbolic"})
        evaluated = _eval_closed_numeric_pair(lhs, rhs, allow_complex=allow_complex)
        if evaluated is None:
            return _CandidateResult(
                verdict=Verdict.UNDECIDABLE,
                reason=UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE,
            )
        v_l, v_r, diff_val, scale = evaluated
        if diff_val / scale > 1e-25:
            exact_diff = sp.simplify(lhs - rhs)
            if exact_diff != 0:
                return _CandidateResult(
                    verdict=Verdict.INVALID,
                    evidence={
                        "counterexample": {},
                        "lhs": _format_sympy_value(lhs, v_l),
                        "rhs": _format_sympy_value(rhs, v_r),
                    },
                )
        # Numeric difference ~0 without symbolic proof: verify to 80 digits for closed constants
        try:
            high_diff = abs(complex((lhs - rhs).evalf(80)))
            if high_diff < 1e-65:
                return _CandidateResult(
                    verdict=Verdict.VALID,
                    evidence={"method": "exact_numeric"},
                )
        except Exception:
            pass
        return _CandidateResult(
            verdict=Verdict.UNDECIDABLE,
            reason=UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE,
        )

    # Closed inequality / !=
    if allow_complex and op != "!=":
        return _CandidateResult(
            verdict=Verdict.UNDECIDABLE,
            reason=UndecidableReason.UNSUPPORTED_CONSTRUCT,
        )
    evaluated = _eval_closed_numeric_pair(lhs, rhs, allow_complex=(op == "!=" and allow_complex))
    if evaluated is None:
        return _CandidateResult(
            verdict=Verdict.UNDECIDABLE,
            reason=UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE,
        )
    v_l, v_r, diff_val, scale = evaluated
    rel_gap = diff_val / scale

    if op == "!=":
        if _is_symbolically_zero(lhs - rhs):
            return _CandidateResult(
                verdict=Verdict.INVALID,
                evidence={
                    "counterexample": {},
                    "lhs": _format_sympy_value(lhs, v_l),
                    "rhs": _format_sympy_value(rhs, v_r),
                },
            )
        if rel_gap > 1e-25:
            return _CandidateResult(verdict=Verdict.VALID, evidence={"method": "exact_numeric"})
        return _CandidateResult(
            verdict=Verdict.UNDECIDABLE,
            reason=UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE,
        )

    # Ordered real comparison: <, <=, >, >=
    if _is_symbolically_zero(lhs - rhs):
        holds = op in ("<=", ">=")
        if holds:
            return _CandidateResult(verdict=Verdict.VALID, evidence={"method": "symbolic"})
        return _CandidateResult(
            verdict=Verdict.INVALID,
            evidence={
                "counterexample": {},
                "lhs": _format_sympy_value(lhs, v_l),
                "rhs": _format_sympy_value(rhs, v_r),
            },
        )

    if rel_gap <= 1e-25:
        return _CandidateResult(
            verdict=Verdict.UNDECIDABLE,
            reason=UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE,
        )

    re_l = float(v_l.as_real_imag()[0])
    re_r = float(v_r.as_real_imag()[0])
    holds = (
        (op == "<" and re_l < re_r)
        or (op == "<=" and re_l <= re_r)
        or (op == ">" and re_l > re_r)
        or (op == ">=" and re_l >= re_r)
    )
    if holds:
        return _CandidateResult(verdict=Verdict.VALID, evidence={"method": "exact_numeric"})
    return _CandidateResult(
        verdict=Verdict.INVALID,
        evidence={
            "counterexample": {},
            "lhs": _format_sympy_value(lhs, v_l),
            "rhs": _format_sympy_value(rhs, v_r),
        },
    )


def _check_symbolic_inequality(
    lhs_real: sp.Expr,
    op: str,
    rhs_real: sp.Expr,
    *,
    int_names: set[str],
) -> _CandidateResult:
    """Check an inequality containing free variables."""

    diff = lhs_real - rhs_real
    forms = [diff]
    for transform in (sp.expand, sp.factor, sp.simplify):
        try:
            f = transform(diff)
            if f not in forms:
                forms.append(f)
        except Exception:
            continue

    if op == "!=":
        if any(f == 0 for f in forms):
            # Identically equal => ``A != A`` is universally false!
            pts = _generate_sample_points(
                list(lhs_real.free_symbols | rhs_real.free_symbols), int_names, max_points=4
            )
            pt = pts[0] if pts else {}
            sub_l = lhs_real.xreplace(pt)
            v_l = sub_l.evalf(30)
            return _CandidateResult(
                verdict=Verdict.INVALID,
                evidence={
                    "counterexample": {s.name: str(val) for s, val in pt.items()},
                    "lhs": _format_sympy_value(sub_l, v_l),
                    "rhs": _format_sympy_value(sub_l, v_l),
                },
            )
        if any(f.is_positive is True or f.is_negative is True for f in forms):
            return _CandidateResult(verdict=Verdict.VALID, evidence={"method": "symbolic"})
        return _CandidateResult(
            verdict=Verdict.UNDECIDABLE,
            reason=UndecidableReason.MISSING_ASSUMPTIONS,
        )

    # Check universally true over all reals
    is_always_true = False
    is_always_false = False
    for f in forms:
        if op == ">=":
            if f.is_nonnegative is True or f.is_positive is True:
                is_always_true = True
            if f.is_negative is True:
                is_always_false = True
        elif op == ">":
            if f.is_positive is True:
                is_always_true = True
            if f.is_nonpositive is True or f.is_negative is True or f == 0:
                is_always_false = True
        elif op == "<=":
            if f.is_nonpositive is True or f.is_negative is True:
                is_always_true = True
            if f.is_positive is True:
                is_always_false = True
        elif op == "<":
            if f.is_negative is True:
                is_always_true = True
            if f.is_nonnegative is True or f.is_positive is True or f == 0:
                is_always_false = True

    if is_always_true:
        return _CandidateResult(verdict=Verdict.VALID, evidence={"method": "symbolic"})

    if is_always_false:
        free = list(lhs_real.free_symbols | rhs_real.free_symbols)
        for pt in _generate_sample_points(free, int_names, max_points=8):
            sub_l = lhs_real.xreplace(pt)
            sub_r = rhs_real.xreplace(pt)
            evaluated = _eval_closed_numeric_pair(sub_l, sub_r, allow_complex=False)
            if evaluated is not None:
                v_l, v_r, _, _ = evaluated
                return _CandidateResult(
                    verdict=Verdict.INVALID,
                    evidence={
                        "counterexample": {s.name: str(val) for s, val in pt.items()},
                        "lhs": _format_sympy_value(sub_l, v_l),
                        "rhs": _format_sympy_value(sub_r, v_r),
                    },
                )
        return _CandidateResult(
            verdict=Verdict.INVALID,
            evidence={"counterexample": {}, "lhs": str(lhs_real), "rhs": str(rhs_real)},
        )

    return _CandidateResult(
        verdict=Verdict.UNDECIDABLE,
        reason=UndecidableReason.MISSING_ASSUMPTIONS,
    )


def _looks_like_conditional_equation(
    claim: RelationClaim,
    lhs: sp.Expr,
    rhs: sp.Expr,
) -> bool:
    """Detect ``F(x) = c`` equations-to-solve so we don't flag them as invalid identities."""

    if claim.has_condition_context:
        return True
    # If either original LaTeX side explicitly invoked a calculus/summation operator
    # (e.g. \frac{d}{dx}(5x) = 3), it is an evaluation claim, not an equation to solve.
    if _OPERATOR_TEX_RE.search(claim.lhs_tex) or _OPERATOR_TEX_RE.search(claim.rhs_tex):
        return False

    free_l = lhs.free_symbols
    free_r = rhs.free_symbols
    # One side is a literal constant while the other side has free variables
    # (e.g. x^2 - 5x + 6 = 0, x^2 + y^2 = 1, \sin x = 1/2).
    if (not free_l and free_r) or (not free_r and free_l):
        return True
    # Disjoint variable sets (e.g. a + b = c + d) usually state a constraint relation.
    if free_l and free_r and free_l.isdisjoint(free_r):
        return True
    return False


def _verify_candidate(claim: RelationClaim, cand: ParsedCandidate) -> _CandidateResult:
    lhs, rhs = cand.lhs, cand.rhs
    op = claim.op

    # Residual unevaluated calculus / abstract functions cannot be sampled safely.
    has_abstract = any(
        expr.has(sp.core.function.AppliedUndef, sp.Derivative, sp.Sum, sp.Product)
        for expr in (lhs, rhs)
    )
    free_all = lhs.free_symbols | rhs.free_symbols
    if not free_all and not has_abstract:
        return _check_closed_relation(lhs, op, rhs)

    int_names = _integer_constrained_names(lhs, rhs)
    lhs_real, rhs_real = _rebind_assumptions(lhs, rhs, positive=False, int_names=int_names)

    if op != "=":
        if has_abstract:
            return _CandidateResult(
                verdict=Verdict.UNDECIDABLE,
                reason=UndecidableReason.UNSUPPORTED_CONSTRUCT,
            )
        return _check_symbolic_inequality(lhs_real, op, rhs_real, int_names=int_names)

    # 1. Equality proof over all real numbers
    diff_real = lhs_real - rhs_real
    if _is_symbolically_zero(diff_real):
        return _CandidateResult(verdict=Verdict.VALID, evidence={"method": "symbolic"})

    if has_abstract:
        return _CandidateResult(
            verdict=Verdict.UNDECIDABLE,
            reason=UndecidableReason.UNSUPPORTED_CONSTRUCT,
        )

    # 2. Universal contradiction check (e.g. x + 1 = x + 2, \sin^2 x + \cos^2 x = 2)
    is_contradiction = _is_nonzero_constant(diff_real)

    # 3. Positive-domain assumption check (e.g. \sqrt{x^2} = x, \ln(x^2) = 2\ln x, \sqrt{ab} = \sqrt{a}\sqrt{b})
    if not is_contradiction:
        lhs_pos, rhs_pos = _rebind_assumptions(lhs, rhs, positive=True, int_names=int_names)
        if _is_symbolically_zero(lhs_pos - rhs_pos):
            return _CandidateResult(
                verdict=Verdict.UNDECIDABLE,
                reason=UndecidableReason.MISSING_ASSUMPTIONS,
            )
        if _looks_like_conditional_equation(claim, lhs_real, rhs_real):
            return _CandidateResult(
                verdict=Verdict.UNDECIDABLE,
                reason=UndecidableReason.MISSING_ASSUMPTIONS,
            )

    # 4. Counterexample search over positive rationals, verified with exact rational substitution
    allow_complex = bool(lhs_real.has(sp.I) or rhs_real.has(sp.I))
    free_syms = list(lhs_real.free_symbols | rhs_real.free_symbols)
    sample_points = _generate_sample_points(free_syms, int_names, max_points=32)

    for pt in sample_points:
        sub_l = lhs_real.xreplace(pt)
        sub_r = rhs_real.xreplace(pt)
        evaluated = _eval_closed_numeric_pair(sub_l, sub_r, allow_complex=allow_complex)
        if evaluated is None:
            continue
        v_l, v_r, diff_val, scale = evaluated
        if diff_val / scale > 1e-25:
            try:
                exact_diff = sp.simplify(sub_l - sub_r)
                if exact_diff == 0:
                    continue
                if abs(complex(exact_diff.evalf(60))) <= 1e-25:
                    continue
            except Exception:
                continue
            return _CandidateResult(
                verdict=Verdict.INVALID,
                evidence={
                    "counterexample": {s.name: str(val) for s, val in pt.items()},
                    "lhs": _format_sympy_value(sub_l, v_l),
                    "rhs": _format_sympy_value(sub_r, v_r),
                },
            )

    return _CandidateResult(
        verdict=Verdict.UNDECIDABLE,
        reason=UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE,
    )


def verify_relation_claim(formula_key: str, claim: RelationClaim) -> VerifyItem:
    """Verify a single ``RelationClaim`` and return its ``VerifyItem``."""

    t0 = time.perf_counter()

    if claim.precheck_undecidable is not None:
        return VerifyItem(
            formula_key=formula_key,
            tex=claim.raw_tex,
            relation_index=claim.relation_index,
            verdict=Verdict.UNDECIDABLE,
            reason=claim.precheck_undecidable.value,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
        )

    outcome = parse_relation_sides(claim.lhs_tex, claim.rhs_tex)
    if outcome.undecidable_reason is not None or not outcome.candidates:
        reason = outcome.undecidable_reason or UndecidableReason.PARSE_FAILED
        return VerifyItem(
            formula_key=formula_key,
            tex=claim.raw_tex,
            relation_index=claim.relation_index,
            verdict=Verdict.UNDECIDABLE,
            reason=reason.value,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
        )

    results: list[_CandidateResult] = []
    for cand in outcome.candidates:
        res = _verify_candidate(claim, cand)
        # If ANY standard mathematical interpretation proves the identity, accept VALID.
        if res.verdict == Verdict.VALID:
            return VerifyItem(
                formula_key=formula_key,
                tex=claim.raw_tex,
                relation_index=claim.relation_index,
                verdict=Verdict.VALID,
                evidence=res.evidence,
                reason=None,
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
            )
        results.append(res)

    # Emit INVALID only when EVERY candidate interpretation produced a verified counterexample.
    if results and all(r.verdict == Verdict.INVALID for r in results):
        first = results[0]
        return VerifyItem(
            formula_key=formula_key,
            tex=claim.raw_tex,
            relation_index=claim.relation_index,
            verdict=Verdict.INVALID,
            evidence=first.evidence,
            reason=None,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Otherwise at least one interpretation was undecidable (e.g. missing assumptions).
    undecidable_res = next(
        (r for r in results if r.verdict == Verdict.UNDECIDABLE),
        _CandidateResult(
            verdict=Verdict.UNDECIDABLE,
            reason=UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE,
        ),
    )
    reason_val = (
        undecidable_res.reason.value
        if undecidable_res.reason is not None
        else UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE.value
    )
    return VerifyItem(
        formula_key=formula_key,
        tex=claim.raw_tex,
        relation_index=claim.relation_index,
        verdict=Verdict.UNDECIDABLE,
        evidence=None,
        reason=reason_val,
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
    )

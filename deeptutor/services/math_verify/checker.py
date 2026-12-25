"""Deterministic symbolic + arbitrary-precision counterexample verifier.

Core invariant:
- ``VALID`` requires a **symbolic** proof across at least one standard
  mathematical interpretation of the formula.
- ``INVALID`` requires a **verified rational counterexample** inside the real
  domain under **every** candidate interpretation, and is suppressed when the
  identity holds under positive-variable assumptions (``missing_assumptions``)
  or states a condition on its variables rather than an identity.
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


def _is_symbolically_zero(expr: sp.Expr) -> bool:
    """Apply a fast cascade of algebraic/trig simplifications to prove ``diff == 0``."""

    if expr == 0 or expr is sp.S.Zero:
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
            if candidate.is_finite is True and candidate.is_zero is False:
                return True
    return False


def _format_sympy_value(expr: sp.Expr) -> str:
    """Prefer exact values so close but distinct sides stay distinguishable."""
    value = sp.simplify(expr)
    try:
        exact = str(value)
    except ValueError:  # Integer exceeds Python's decimal digit limit.
        return str(value.evalf(25))
    if len(exact) <= 128:
        return exact
    return str(value.evalf(25))


def _comparison_values(lhs: sp.Expr, rhs: sp.Expr) -> dict[str, str]:
    """Include the signed gap if rounding would hide a counterexample."""
    values = {"lhs": _format_sympy_value(lhs), "rhs": _format_sympy_value(rhs)}
    if values["lhs"] == values["rhs"]:
        difference = sp.simplify(lhs - rhs)
        if difference.is_zero is False:
            values["difference"] = _format_sympy_value(difference)
    return values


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


def _in_domain(lhs: sp.Expr, rhs: sp.Expr, *, allow_complex: bool) -> bool:
    return all(
        value.is_finite is True and (allow_complex or value.is_real is True) for value in (lhs, rhs)
    )


def _check_closed_relation(lhs: sp.Expr, op: str, rhs: sp.Expr) -> _CandidateResult:
    """Compare the exact difference. Small magnitude alone never proves equality."""
    unknown = _CandidateResult(
        verdict=Verdict.UNDECIDABLE,
        reason=UndecidableReason.NO_PROOF_NO_COUNTEREXAMPLE,
    )
    allow_complex = op in ("=", "!=") and (lhs.has(sp.I) or rhs.has(sp.I))
    if not _in_domain(lhs, rhs, allow_complex=allow_complex):
        return unknown

    diff = sp.simplify(lhs - rhs)
    if diff.has(sp.Float):
        return unknown
    if op in ("=", "!="):
        if diff.is_zero is None:
            return unknown
        holds = diff.is_zero if op == "=" else not diff.is_zero
    elif op == "<":
        holds = diff.is_negative
    elif op == "<=":
        holds = diff.is_nonpositive
    elif op == ">":
        holds = diff.is_positive
    elif op == ">=":
        holds = diff.is_nonnegative
    else:
        return unknown
    if holds is None:
        return unknown
    if holds:
        return _CandidateResult(verdict=Verdict.VALID, evidence={"method": "symbolic"})
    return _CandidateResult(
        verdict=Verdict.INVALID,
        evidence={
            "counterexample": {},
            **_comparison_values(lhs, rhs),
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
            return _CandidateResult(
                verdict=Verdict.INVALID,
                evidence={
                    "counterexample": {s.name: str(val) for s, val in pt.items()},
                    "lhs": _format_sympy_value(sub_l),
                    "rhs": _format_sympy_value(sub_l),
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
            if _in_domain(sub_l, sub_r, allow_complex=False):
                return _CandidateResult(
                    verdict=Verdict.INVALID,
                    evidence={
                        "counterexample": {s.name: str(val) for s, val in pt.items()},
                        **_comparison_values(sub_l, sub_r),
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


_BRACKETED_SUM_RE = re.compile(r"\([^()]*[^()\s][^()]*[+-][^()]*\)")
_TRIG = (sp.sin, sp.cos, sp.tan, sp.cot, sp.sec, sp.csc)


def _is_identity_claim(claim: RelationClaim, lhs: sp.Expr, rhs: sp.Expr) -> bool:
    """Whether a failing equation can only be a wrong rewrite.

    ``mgh = \\frac12 mv^2`` fails for almost every value of its variables and is
    still correct: it states a condition, not an identity. Sampling cannot tell
    the two apart, so an equation counts as a condition unless its form shows
    one side was rewritten into the other:

    - both sides use the same variables, and
    - a derivative, sum or product was evaluated; or a function of a compound
      argument was split into its parts (``\\sqrt{a+b} = \\sqrt a + \\sqrt b``);
      or a product, power or multiple angle was expanded and the two sides can
      only agree in a trivial case (``(a+b)^2 = a^2 + b^2`` needs ``ab = 0``).
    """

    if claim.has_condition_context:
        return False
    if not lhs.free_symbols or lhs.free_symbols != rhs.free_symbols:
        return False
    if _OPERATOR_TEX_RE.search(claim.lhs_tex) or _OPERATOR_TEX_RE.search(claim.rhs_tex):
        return True
    if _splits_function(lhs, rhs) or _splits_function(rhs, lhs):
        return True
    if lhs.has(*_TRIG) or rhs.has(*_TRIG):
        return _expands_angle_wrongly(lhs, rhs)
    if len(lhs.free_symbols) > 1:
        # sqrt(a^2+b^2) = a+b: compare the squares.
        for root, other in ((lhs, rhs), (rhs, lhs)):
            if root.is_Pow and root.exp == sp.Rational(1, 2) and root.base.is_Add:
                return _agrees_only_trivially(root.base, other**2)
        # SymPy distributes signs and numbers while parsing: x-(y-z) is only
        # visible as a bracketed sum in the source.
        if _BRACKETED_SUM_RE.search(claim.lhs_tex) or _BRACKETED_SUM_RE.search(claim.rhs_tex):
            return _agrees_only_trivially(lhs, rhs)
    if claim.is_continuation or _has_unexpanded_product(lhs) or _has_unexpanded_product(rhs):
        return _agrees_only_trivially(lhs, rhs)
    return False


def _has_unexpanded_product(expr: sp.Expr) -> bool:
    return any(
        isinstance(node, (sp.Mul, sp.Pow)) and any(arg.is_Add for arg in node.args)
        for node in sp.preorder_traversal(expr)
    )


def _function_arguments(expr: sp.Expr) -> dict[Any, list[sp.Expr]]:
    """Arguments by function family: trigonometric, log, root and exponential."""

    found: dict[Any, list[sp.Expr]] = {}
    for node in sp.preorder_traversal(expr):
        if isinstance(node, _TRIG):
            found.setdefault("trig", []).append(node.args[0])
        elif isinstance(node, sp.log):
            found.setdefault("log", []).append(node.args[0])
        elif isinstance(node, sp.exp):
            found.setdefault(("exp", sp.E), []).append(node.args[0])
        elif node.is_Pow and node.exp.free_symbols and not node.base.free_symbols:
            found.setdefault(("exp", node.base), []).append(node.exp)
        elif node.is_Pow and node.exp.is_Rational and not node.exp.is_Integer:
            found.setdefault(("root", abs(node.exp)), []).append(node.base)
    return found


def _splits_function(whole: sp.Expr, parts: sp.Expr) -> bool:
    """``f(a, b together)`` on one side against ``f(a)`` and ``f(b)`` on the other."""

    part_arguments = _function_arguments(parts)
    for family, arguments in _function_arguments(whole).items():
        others = part_arguments.get(family, [])
        for argument in arguments:
            names = argument.free_symbols
            if len(names) < 2:
                continue
            pieces = [other.free_symbols for other in others if other.free_symbols]
            if len(pieces) > 1 and all(piece < names for piece in pieces):
                if set().union(*pieces) == names:
                    return True
            # 2^a * 2^b is already 2^(a+b) here, so 2^(ab) is a wrong product rule.
            if isinstance(family, tuple) and family[0] == "exp" and whole.is_Pow and parts.is_Pow:
                if any(other.free_symbols == names for other in others):
                    return True
    return False


def _agrees_only_trivially(lhs: sp.Expr, rhs: sp.Expr) -> bool:
    """Whether ``lhs = rhs`` holds only where a variable vanishes or both sides do.

    An equation worth stating has other solutions: ``(x+2)^2 = x^2 + 36`` holds
    at ``x = 8``, while ``(x+3)^2 = x^2 + 9`` needs ``x = 0``.
    """

    names = sorted(lhs.free_symbols | rhs.free_symbols, key=lambda symbol: symbol.name)
    try:
        numerator, _ = sp.fraction(sp.together(lhs - rhs))
        if not numerator.is_polynomial(*names):
            return False
        left, right = (sp.fraction(sp.together(side))[0] for side in (lhs, rhs))
        _, factors = sp.factor_list(sp.expand(numerator), *names)
        shared = sp.gcd(sp.expand(left), sp.expand(right))
        return bool(factors) and all(
            _vanishes_only_trivially(factor, shared, single=len(names) == 1)
            for factor, _ in factors
        )
    except (sp.PolynomialError, sp.polys.polyerrors.DomainError, NotImplementedError):
        return False  # Unknown solutions: treat the equation as a condition.


def _vanishes_only_trivially(factor: sp.Expr, shared: sp.Expr, *, single: bool) -> bool:
    symbols = sorted(factor.free_symbols, key=lambda symbol: symbol.name)
    if factor.is_Symbol or sp.rem(shared, factor, *symbols) == 0:
        return True
    polynomial = sp.Poly(factor, *symbols)
    if len(symbols) == 1:
        # Multiplying by one hides a lost factor: a(b+c) = ab+c holds at a = 1.
        trivial = {0} if single else {0, 1, -1}
        return all(root in trivial for root in sp.real_roots(polynomial))
    # a^2 + ab + b^2 has no zero for positive values, so nothing meets the condition.
    signs = {coefficient.is_positive for coefficient in polynomial.coeffs()}
    return polynomial.is_homogeneous and len(signs) == 1 and None not in signs


def _expands_angle_wrongly(lhs: sp.Expr, rhs: sp.Expr) -> bool:
    """Judge a multiple-angle rewrite in one variable, e.g. ``cos 2x = 1 + 2 sin^2 x``."""

    names = lhs.free_symbols | rhs.free_symbols
    left_angles = {node.args[0] for node in lhs.atoms(*_TRIG)}
    right_angles = {node.args[0] for node in rhs.atoms(*_TRIG)}
    if len(names) != 1 or not left_angles or not right_angles or left_angles == right_angles:
        return False
    symbol = next(iter(names))
    multiples = [angle / symbol for angle in left_angles | right_angles]
    if not all(multiple.is_Rational for multiple in multiples):
        return False
    unit = sp.gcd_list(multiples)
    sine, cosine = sp.symbols("sine cosine")
    expanded = sp.expand_trig((lhs - rhs).subs(symbol, symbol / unit))
    expanded = (
        expanded.rewrite(sp.cos).rewrite(sp.sin) if expanded.has(sp.sec, sp.csc) else expanded
    )
    replaced = expanded.replace(sp.tan, lambda arg: sp.sin(arg) / sp.cos(arg)).subs(
        {sp.sin(symbol): sine, sp.cos(symbol): cosine}
    )
    if replaced.has(*_TRIG) or replaced.free_symbols - {sine, cosine}:
        return False
    numerator, _ = sp.fraction(sp.together(replaced))
    if not numerator.is_polynomial(sine, cosine):
        return False
    _, remainder = sp.reduced(sp.expand(numerator), [cosine**2 + sine**2 - 1], cosine, sine)
    _, factors = sp.factor_list(remainder, sine, cosine)
    return bool(factors) and all(factor in (sine, cosine) for factor, _ in factors)


_DECIMAL_LITERAL_RE = re.compile(r"[+-]?\d*\.(\d+)")


def _is_rounded_value(claim: RelationClaim, lhs: sp.Expr, rhs: sp.Expr) -> bool:
    """``\\pi = 3.14`` rounds a value to the digits shown; it is not a wrong result."""

    if claim.op != "=":
        return False
    for tex, shown, value in ((claim.lhs_tex, lhs, rhs), (claim.rhs_tex, rhs, lhs)):
        literal = _DECIMAL_LITERAL_RE.fullmatch(tex.replace(" ", ""))
        if literal is None or not value.is_real:
            continue
        unit = sp.Rational(1, 10 ** len(literal.group(1)))
        cut_off = abs(value) - abs(shown)  # 3.1415 drops the digits after it.
        for within in (abs(value - shown) <= unit / 2, sp.And(cut_off >= 0, cut_off < unit)):
            if within == True:  # noqa: E712 - SymPy relational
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
        closed = _check_closed_relation(lhs, op, rhs)
        if closed.verdict == Verdict.INVALID and _is_rounded_value(claim, lhs, rhs):
            return _CandidateResult(
                verdict=Verdict.UNDECIDABLE, reason=UndecidableReason.ROUNDED_VALUE
            )
        return closed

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
        if not _is_identity_claim(claim, lhs_real, rhs_real):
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
        if not _in_domain(sub_l, sub_r, allow_complex=allow_complex):
            continue
        exact_diff = sp.simplify(sub_l - sub_r)
        if not exact_diff.has(sp.Float) and exact_diff.is_zero is False:
            return _CandidateResult(
                verdict=Verdict.INVALID,
                evidence={
                    "counterexample": {s.name: str(val) for s, val in pt.items()},
                    **_comparison_values(sub_l, sub_r),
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

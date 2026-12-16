"""LaTeX-to-SymPy translation with strict guardrails against silent misparses.

``latex2sympy2_extended`` silently turns several non-algebraic constructs
(``f'(x)``, ``\\overline{AB}``, ``\\vec{a}``, ``\\text{cm}``) into ordinary
SymPy ``Symbol`` objects, and parses bare ``\\log`` as base-10 and ``i`` as a
free variable. This module intercepts unsupported constructs up front and
produces candidate interpretations where mathematical convention is ambiguous
(e.g., ``\\log`` as natural log vs common log, ``i`` as imaginary unit vs
variable) so the checker never emits a false ``invalid`` verdict.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

import sympy as sp

from .models import UndecidableReason

# Constructs that latex2sympy2_extended either misparses silently or cannot
# represent faithfully as elementary scalar expressions.
_UNSUPPORTED_LATEX_RE = re.compile(
    r"(?:"
    r"\\(?:vec|overrightarrow|overleftarrow|overline|underline|widehat|widetilde"
    r"|angle|measuredangle|triangle|perp|parallel|cong|sim|simeq|approx|propto"
    r"|pm|mp|cdots|ldots|vdots|ddots|dots|int|iint|iiint|oint|lim|limsup|liminf"
    r"|bigcup|bigcap|subset|subseteq|supset|supseteq|in|notin|forall|exists"
    r"|nabla|partial|otimes|oplus|times(?=\\mathbf|\\vec)|choose)(?![A-Za-z])"
    r"|'"
    r"|\\prime(?![A-Za-z])"
    r")"
)

_FREE_TEXT_RE = re.compile(
    r"\\(?:text|textbf|textit|textrm|textsf|texttt|mbox|hbox)\s*\{([^{}]*)\}"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# Shorthand commands normalized before invoking the ANTLR grammar.
_DFRAC_RE = re.compile(r"\\(?:dfrac|tfrac|cfrac)(?![A-Za-z])")
_SHORTHAND_FRAC_RE = re.compile(r"\\frac(?![A-Za-z])\s*([0-9A-Za-z])\s*([0-9A-Za-z])")
_SHORTHAND_SQRT_RE = re.compile(r"\\sqrt(?![A-Za-z\[])\s*([0-9A-Za-z])")
_ROMAN_DIFF_RE = re.compile(
    r"\\frac\s*\{\s*\\(?:mathrm|text)\s*\{\s*d\s*\}(\s*\^[^{}]+|\s*\^\{[^{}]+\})?\s*\}"
    r"\s*\{\s*\\(?:mathrm|text)\s*\{\s*d\s*\}\s*([A-Za-z])\s*(\^[^{}]+|\^\{[^{}]+\})?\s*\}"
)
_ROMAN_CONST_RE = re.compile(r"\\mathrm\s*\{\s*([ei])\s*\}")
_STYLE_STRIP_RE = re.compile(
    r"\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle|limits|nolimits)(?![A-Za-z])"
)
_BARE_LOG_RE = re.compile(r"\\log(?![A-Za-z_])")
_LG_RE = re.compile(r"\\lg(?![A-Za-z])")
_ARCCOT_RE = re.compile(r"\\arccot(?![A-Za-z])")
_SAFE_SYMBOL_NAME_RE = re.compile(r"^[A-Za-z]+(?:_(?:\{?[A-Za-z0-9,]+\}?))?$")


@dataclass(frozen=True)
class ParsedCandidate:
    """One valid mathematical interpretation of a ``(lhs, rhs)`` pair."""

    label: str
    lhs: sp.Expr
    rhs: sp.Expr


@dataclass(frozen=True)
class ParseOutcome:
    """Result of translating a relation's LHS and RHS into SymPy expressions."""

    candidates: tuple[ParsedCandidate, ...] = ()
    undecidable_reason: UndecidableReason | None = None


_DECIMAL_RE = re.compile(r"(?<![0-9.])([0-9]*)\.([0-9]+)(?![0-9.])")


def _decimal_fraction(match: re.Match[str]) -> str:
    # Preserve the original digits before the parser can round or evaluate them.
    whole, fraction = match.groups()
    numerator = (whole + fraction).lstrip("0") or "0"
    denominator = "1" + "0" * len(fraction)
    return rf"(\frac{{{numerator}}}{{{denominator}}})"


def preprocess_latex(tex: str) -> str:
    """Normalize benign LaTeX presentation variants prior to parsing."""

    s = str(tex or "").strip()
    s = _STYLE_STRIP_RE.sub("", s)
    s = _ROMAN_DIFF_RE.sub(
        lambda m: rf"\frac{{d{m.group(1) or ''}}}{{d{m.group(2)}{m.group(3) or ''}}}",
        s,
    )
    s = _ROMAN_CONST_RE.sub(r"\1", s)
    s = _DFRAC_RE.sub(r"\\frac", s)
    s = _SHORTHAND_FRAC_RE.sub(r"\\frac{\1}{\2}", s)
    s = _SHORTHAND_SQRT_RE.sub(r"\\sqrt{\1}", s)
    s = _LG_RE.sub(r"\\log_{10}", s)
    return _DECIMAL_RE.sub(_decimal_fraction, s)


def _check_raw_guardrails(tex: str) -> UndecidableReason | None:
    if _CJK_RE.search(tex):
        return UndecidableReason.FREE_TEXT
    for match in _FREE_TEXT_RE.finditer(tex):
        if match.group(1).strip():
            return UndecidableReason.FREE_TEXT
    if _UNSUPPORTED_LATEX_RE.search(tex):
        return UndecidableReason.UNSUPPORTED_CONSTRUCT
    if _ARCCOT_RE.search(tex):
        return UndecidableReason.UNSUPPORTED_CONSTRUCT
    return None


def _inspect_ast_guardrails(expr: Any) -> UndecidableReason | None:
    """Reject SymPy ASTs containing constructs v1 refuses to decide."""

    if not isinstance(expr, sp.Basic):
        return UndecidableReason.PARSE_FAILED
    if expr.has(sp.Integral, sp.Limit):
        return UndecidableReason.UNSUPPORTED_CONSTRUCT
    if expr.has(sp.oo, -sp.oo, sp.zoo, sp.nan):
        return UndecidableReason.UNSUPPORTED_CONSTRUCT
    for sym in expr.atoms(sp.Symbol):
        name = sym.name
        if len(name) > 16 or not _SAFE_SYMBOL_NAME_RE.match(name):
            return UndecidableReason.UNSUPPORTED_CONSTRUCT
    for summation in expr.atoms(sp.Sum, sp.Product):
        # Allow bounded finite sums/products; infinite bounds were caught by sp.oo above,
        # but guard any multi-dimensional or malformed limits cleanly.
        for lim in summation.limits:
            if len(lim) != 3:
                return UndecidableReason.UNSUPPORTED_CONSTRUCT
    return None


def _evaluate_safe_operators(expr: sp.Expr) -> sp.Expr:
    """Evaluate ``UnevaluatedExpr`` wrappers and safe elementary ``Derivative`` / finite ``Sum``."""

    # Unwrap UnevaluatedExpr produced by \gcd, \lcm, % etc.
    cleaned = expr.replace(
        lambda node: isinstance(node, sp.UnevaluatedExpr),
        lambda node: node.args[0],
    )
    if cleaned.has(sp.Derivative):
        # Do not attempt to differentiate undefined functions f(x).
        if not any(d.has(sp.core.function.AppliedUndef) for d in cleaned.atoms(sp.Derivative)):
            cleaned = cleaned.doit(deep=True)
    if cleaned.has(sp.Sum, sp.Product):
        can_eval = True
        for node in cleaned.atoms(sp.Sum, sp.Product):
            for _, lower, upper in node.limits:
                if lower.is_Integer and upper.is_Integer and abs(int(upper - lower)) > 200:
                    can_eval = False
                    break
        if can_eval:
            cleaned = cleaned.doit(deep=True)
    return cleaned


def _parse_single_expr_raw(tex: str) -> sp.Expr:
    from latex2sympy2_extended import latex2sympy
    from latex2sympy2_extended.latex2sympy2 import ConversionConfig

    cfg = ConversionConfig(
        interpret_as_mixed_fractions=True,
        interpret_simple_eq_as_assignment=False,
        interpret_contains_as_eq=False,
        lowercase_symbols=False,
    )
    parsed = latex2sympy(tex, conversion_config=cfg, convert_degrees=True)
    if not isinstance(parsed, sp.Expr):
        raise TypeError(f"Expected SymPy Expr, got {type(parsed).__name__}")
    return parsed


def parse_relation_sides(lhs_tex: str, rhs_tex: str) -> ParseOutcome:
    """Parse ``lhs_tex`` and ``rhs_tex`` into one or more candidate ``(lhs, rhs)`` ASTs."""

    for side in (lhs_tex, rhs_tex):
        guard = _check_raw_guardrails(side)
        if guard is not None:
            return ParseOutcome(undecidable_reason=guard)

    norm_lhs = preprocess_latex(lhs_tex)
    norm_rhs = preprocess_latex(rhs_tex)
    if not norm_lhs or not norm_rhs:
        return ParseOutcome(undecidable_reason=UndecidableReason.PARSE_FAILED)

    # Ambiguity 1: bare \log without explicit subscript base (base-e vs base-10)
    has_bare_log = bool(_BARE_LOG_RE.search(norm_lhs) or _BARE_LOG_RE.search(norm_rhs))
    tex_variants: list[tuple[str, str, str]] = [("default", norm_lhs, norm_rhs)]
    if has_bare_log:
        ln_lhs = _BARE_LOG_RE.sub(r"\\ln", norm_lhs)
        ln_rhs = _BARE_LOG_RE.sub(r"\\ln", norm_rhs)
        tex_variants = [
            ("log_natural", ln_lhs, ln_rhs),
            ("log_base10", norm_lhs, norm_rhs),
        ]

    base_candidates: list[ParsedCandidate] = []
    for label, v_lhs, v_rhs in tex_variants:
        try:
            raw_lhs = _parse_single_expr_raw(v_lhs)
            raw_rhs = _parse_single_expr_raw(v_rhs)
        except Exception:
            continue
        guard_l = _inspect_ast_guardrails(raw_lhs)
        guard_r = _inspect_ast_guardrails(raw_rhs)
        if guard_l is not None:
            return ParseOutcome(undecidable_reason=guard_l)
        if guard_r is not None:
            return ParseOutcome(undecidable_reason=guard_r)
        try:
            lhs_expr = _evaluate_safe_operators(raw_lhs)
            rhs_expr = _evaluate_safe_operators(raw_rhs)
        except Exception:
            continue
        base_candidates.append(ParsedCandidate(label=label, lhs=lhs_expr, rhs=rhs_expr))

    if not base_candidates:
        return ParseOutcome(undecidable_reason=UndecidableReason.PARSE_FAILED)

    # Ambiguity 2: symbol ``i`` may denote the imaginary unit ``I`` (e.g. ``i^2 = -1``,
    # ``e^{i\pi} + 1 = 0``) or an ordinary scalar variable/index.
    expanded_candidates: list[ParsedCandidate] = []
    for cand in base_candidates:
        free_by_name = {s.name: s for s in (cand.lhs.free_symbols | cand.rhs.free_symbols)}
        if "i" in free_by_name:
            sym_i = free_by_name["i"]
            expanded_candidates.append(
                ParsedCandidate(
                    label=f"{cand.label}+imag_i",
                    lhs=cand.lhs.xreplace({sym_i: sp.I}),
                    rhs=cand.rhs.xreplace({sym_i: sp.I}),
                )
            )
        expanded_candidates.append(cand)

    return ParseOutcome(candidates=tuple(expanded_candidates))

"""Extract verifiable mathematical relation claims from Markdown prose.

This module intentionally has **zero** SymPy / ANTLR imports so the fast
post-turn precheck in ``TurnExecutor`` runs in sub-millisecond pure Python
even when the heavy symbolic worker has not been spawned yet.
"""

from __future__ import annotations

import re

from .formula_key import compute_formula_key, normalize_tex_for_key
from .models import ExtractedFormula, RelationClaim, UndecidableReason

_FENCED_CODE_RE = re.compile(r"(```+|~~~+)[\s\S]*?\1")
_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]+?)\1")

# Match math spans in priority order:
# 1. $$ ... $$ (display)
# 2. \[ ... \] (display)
# 3. \( ... \) (inline)
# 4. $ ... $   (inline, single-line, non-whitespace boundaries, unescaped $)
_MATH_SPAN_RE = re.compile(
    r"(?P<dd>(?<!\\)\$\$[\s\S]+?(?<!\\)\$\$)"
    r"|(?P<br>\\\[[\s\S]+?\\\])"
    r"|(?P<pr>\\\([\s\S]+?\\\))"
    r"|(?P<sd>(?<!\\)(?<!\$)\$(?!\$)(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)(?<!\\)\$(?!\$))"
)

_LOGIC_RE = re.compile(
    r"\\(?:implies|impliedby|iff|"
    r"(?:Right|Left|Leftright|Longright|Longleft|Longleftright)arrow)(?![A-Za-z])"
    r"|[⇒⇐⇔⟹⟸⟺]|<=>|=>"
)

# Quick pre-filter: does a string even contain a relational operator token?
_QUICK_RELATION_RE = re.compile(
    r"=|<|>|\\(?:ne|neq|le|leq|leqslant|ge|geq|geqslant|lt|gt|equiv|approx|sim|propto)(?![A-Za-z])"
    rf"|{_LOGIC_RE.pattern}"
)

_ALIGN_ENV_RE = re.compile(
    r"^\s*\\begin\{(?P<env>aligned|align\*?|eqnarray\*?|gather\*?|gathered)\}"
    r"(?P<body>[\s\S]*?)"
    r"\\end\{(?P=env)\}\s*$"
)
_UNSUPPORTED_ENV_RE = re.compile(
    r"\\begin\{(?:cases|dcases|rcases|matrix|pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|array|smallmatrix)\}"
)
_FREE_TEXT_CMD_RE = re.compile(
    r"\\(?:text|textbf|textit|textrm|textsf|texttt|mbox|hbox)\s*\{([^{}]*)\}"
)
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_TAG_STRIP_RE = re.compile(r"\\(?:notag|nonumber)(?![A-Za-z])|\\tag\*?\s*\{[^{}]*\}")
_ROW_SPACING_RE = re.compile(r"^\s*\[[^\[\]]*\]")
_TRAILING_PUNCT_RE = re.compile(r"(?<!\\)[\s,.;，。；]+$")
_BOXED_OUTER_RE = re.compile(r"^\s*\\boxed\s*\{([\s\S]*)\}\s*$")

# Known mathematical functions that must NEVER be mistaken for an undefined
# function signature ``f(x)`` on the LHS of a definition.
_KNOWN_MATH_FUNCS = frozenset(
    {
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "arcsin",
        "arccos",
        "arctan",
        "arccot",
        "asin",
        "acos",
        "atan",
        "sinh",
        "cosh",
        "tanh",
        "coth",
        "ln",
        "log",
        "lg",
        "exp",
        "sqrt",
        "abs",
        "gcd",
        "lcm",
        "max",
        "min",
        "sup",
        "inf",
        "det",
        "dim",
        "ker",
        "deg",
        "lim",
        "arg",
        "Re",
        "Im",
        "sgn",
        "sign",
        "floor",
        "ceil",
    }
)

# Constants that cannot be assigned/defined as ordinary variables.
_RESERVED_CONSTANTS = frozenset({"pi", r"\pi", "infty", r"\infty"})

# Single-symbol LHS: e.g. x, a_n, x_{1}, \alpha, \theta_0, \hat{y}, \Delta x
_SIMPLE_SYMBOL_LHS_RE = re.compile(
    r"^(?:"
    r"(?:\\(?:hat|bar|tilde|dot|ddot)\s*\{\s*)?"
    r"(?:[A-Za-z]|\\(?:alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta"
    r"|iota|kappa|lambda|mu|nu|xi|rho|sigma|tau|upsilon|phi|varphi|chi|psi|omega"
    r"|Gamma|Delta|Theta|Lambda|Xi|Sigma|Upsilon|Phi|Psi|Omega))"
    r"(?:\s*\})?"
    r"(?:_(?:\{[^{}]+\}|[A-Za-z0-9]))?"
    r"'*"
    r"|"
    r"[A-Za-z](?:_(?:\{[^{}]+\}|[A-Za-z0-9]))?"
    r")$"
)

# Function signature LHS: e.g. f(x), g(x, y), P_n(x), y'(x)
_FUNC_SIG_LHS_RE = re.compile(
    r"^(?P<name>\\?[A-Za-z]+)(?:_(?:\{[^{}]+\}|[A-Za-z0-9]))?'*\s*"
    r"(?:\\left)?\(\s*(?P<args>[A-Za-z0-9_,\s\\]+?)\s*(?:\\right)?\)$"
)

# Surrounding prose cues indicating a hypothesis / equation-to-solve rather than
# an unconditional algebraic identity claim.
_CONDITION_PROSE_ZH_RE = re.compile(
    r"(?:设|令|若|当|如果|假定|假设|已知|满足|解方程|原方程|方程(?:为|是)?|解得|使得|给定|其中|考虑)"
    r"[^。！？.!?\n]{0,20}$"
)
_CONDITION_PROSE_EN_RE = re.compile(
    r"\b(?:let|if|when|suppose|assume|assuming|given|solve|solving|equation"
    r"|where|satisfies|satisfy|such\s+that|for\s+which|consider)\b"
    r"[^.!?\n]{0,28}$",
    re.IGNORECASE,
)

# Ordered relational operators recognized at top brace/bracket depth.
_REL_OP_SPECS: tuple[tuple[str, str], ...] = (
    (r"\leqslant", "<="),
    (r"\geqslant", ">="),
    (r"\approx", "approx"),
    (r"\propto", "propto"),
    (r"\equiv", "equiv"),
    (r"\neq", "!="),
    (r"\leq", "<="),
    (r"\geq", ">="),
    (r"\sim", "sim"),
    (r"\ne", "!="),
    (r"\le", "<="),
    (r"\ge", ">="),
    (r"\lt", "<"),
    (r"\gt", ">"),
    ("!=", "!="),
    ("<=", "<="),
    (">=", ">="),
    ("=", "="),
    ("<", "<"),
    (">", ">"),
)

_STANDALONE_OPS = frozenset(token for token, _ in _REL_OP_SPECS)
_GROUP_SEPARATOR_RE = re.compile(
    r"(?:[,;，；]|\\q?quad(?![A-Za-z]))(?:\s|\\[,;:!]|\\q?quad(?![A-Za-z]))*"
)

_SUPPORTED_COMPARE_OPS = frozenset({"=", "!=", "<=", ">=", "<", ">"})


def _mask_code(markdown: str) -> str:
    """Replace fenced and inline code with spaces of identical length."""

    def _blank(match: re.Match[str]) -> str:
        text = match.group(0)
        return "".join("\n" if ch == "\n" else " " for ch in text)

    masked = _FENCED_CODE_RE.sub(_blank, markdown)
    masked = _INLINE_CODE_RE.sub(_blank, masked)
    return masked


def _unwrap_span(match: re.Match[str]) -> tuple[str, bool]:
    raw = match.group(0)
    if match.group("dd") is not None:
        return raw[2:-2], True
    if match.group("br") is not None:
        return raw[2:-2], True
    if match.group("pr") is not None:
        return raw[2:-2], False
    return raw[1:-1], False


def _looks_like_currency_or_prose_span(inner: str) -> bool:
    """Guard against stray `$5 and $10` spans that slipped past delimiter regex."""

    stripped = inner.strip()
    if not stripped:
        return True
    if stripped[0].isdigit() and " " in stripped and not _QUICK_RELATION_RE.search(stripped):
        return True
    return False


def _has_condition_context(masked_markdown: str, span_start: int) -> bool:
    window_start = max(0, span_start - 36)
    prefix = masked_markdown[window_start:span_start]
    # Stop at the most recent sentence/line boundary so cues from a previous
    # sentence do not bleed into the next formula.
    for sep in ("\n\n", "。", "！", "？", ";", "；"):
        idx = prefix.rfind(sep)
        if idx != -1:
            prefix = prefix[idx + len(sep) :]
    if _CONDITION_PROSE_ZH_RE.search(prefix):
        return True
    if _CONDITION_PROSE_EN_RE.search(prefix):
        return True
    return False


def _strip_outer_decorations(tex: str) -> str:
    s = _TAG_STRIP_RE.sub("", tex).strip()
    s = _TRAILING_PUNCT_RE.sub("", s).strip()
    # Unwrap outer \boxed{...} only when braces are balanced around the whole expr.
    boxed = _BOXED_OUTER_RE.match(s)
    if boxed:
        candidate = boxed.group(1).strip()
        depth = 0
        balanced = True
        for ch in candidate:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    balanced = False
                    break
        if balanced and depth == 0:
            s = _TRAILING_PUNCT_RE.sub("", candidate).strip()
    return s


def _split_top_level_relations(
    tex: str, *, include_separators: bool = False
) -> list[tuple[int, int, str]]:
    """Return ``(start, end, canonical_op)`` for top-level relational operators."""

    hits: list[tuple[int, int, str]] = []
    brace_depth = 0
    paren_depth = 0
    bracket_depth = 0
    env_depth = 0
    i = 0
    n = len(tex)

    while i < n:
        ch = tex[i]
        if include_separators and not (brace_depth or paren_depth or bracket_depth or env_depth):
            separator = _GROUP_SEPARATOR_RE.match(tex, i)
            if separator:
                hits.append((i, separator.end(), "separator"))
                i = separator.end()
                continue
        if ch == "\\":
            if tex.startswith(r"\begin{", i):
                env_depth += 1
                end_brace = tex.find("}", i + 7)
                i = end_brace + 1 if end_brace != -1 else i + 7
                continue
            if tex.startswith(r"\end{", i):
                env_depth = max(0, env_depth - 1)
                end_brace = tex.find("}", i + 5)
                i = end_brace + 1 if end_brace != -1 else i + 5
                continue
            # Escaped delimiters \{ \} \( \) \[ \] do not affect structural depth
            if i + 1 < n and tex[i + 1] in "{}()[]":
                i += 2
                continue
            if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0 and env_depth == 0:
                matched_op = False
                for token, canonical in _REL_OP_SPECS:
                    if not token.startswith("\\"):
                        continue
                    if tex.startswith(token, i):
                        after = i + len(token)
                        if after == n or not tex[after].isalpha():
                            hits.append((i, after, canonical))
                            i = after
                            matched_op = True
                            break
                if matched_op:
                    continue
            # Advance past normal LaTeX control word
            j = i + 1
            while j < n and tex[j].isalpha():
                j += 1
            i = max(i + 1, j)
            continue

        if ch == "{":
            brace_depth += 1
            i += 1
            continue
        if ch == "}":
            brace_depth = max(0, brace_depth - 1)
            i += 1
            continue
        if ch == "(":
            paren_depth += 1
            i += 1
            continue
        if ch == ")":
            paren_depth = max(0, paren_depth - 1)
            i += 1
            continue
        if ch == "[":
            bracket_depth += 1
            i += 1
            continue
        if ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            i += 1
            continue

        if brace_depth == 0 and paren_depth == 0 and bracket_depth == 0 and env_depth == 0:
            matched_ascii = False
            for token, canonical in _REL_OP_SPECS:
                if token.startswith("\\"):
                    continue
                if tex.startswith(token, i):
                    hits.append((i, i + len(token), canonical))
                    i += len(token)
                    matched_ascii = True
                    break
            if matched_ascii:
                continue

        i += 1

    return hits


def _split_top_level_rows(body: str) -> list[str]:
    """Split an ``aligned`` body on top-level ``\\\\`` row breaks."""

    rows: list[str] = []
    start = 0
    brace_depth = 0
    env_depth = 0
    i = 0
    n = len(body)
    while i < n:
        if body.startswith(r"\begin{", i):
            env_depth += 1
            end_b = body.find("}", i + 7)
            i = end_b + 1 if end_b != -1 else i + 7
            continue
        if body.startswith(r"\end{", i):
            env_depth = max(0, env_depth - 1)
            end_b = body.find("}", i + 5)
            i = end_b + 1 if end_b != -1 else i + 5
            continue
        if body[i] == "{":
            brace_depth += 1
            i += 1
            continue
        if body[i] == "}":
            brace_depth = max(0, brace_depth - 1)
            i += 1
            continue
        if brace_depth == 0 and env_depth == 0 and body.startswith(r"\\", i):
            rows.append(body[start:i])
            i += 2
            spacing = _ROW_SPACING_RE.match(body[i:])
            if spacing:
                i += spacing.end()
            start = i
            continue
        i += 1
    rows.append(body[start:])
    return [r.strip() for r in rows if r.strip()]


def _extract_base_symbol_name(lhs: str) -> str | None:
    """If ``lhs`` looks like a definition target (symbol or ``f(x)``), return its base identifier."""

    cleaned = lhs.strip()
    if not cleaned or cleaned in _RESERVED_CONSTANTS:
        return None

    m_sym = _SIMPLE_SYMBOL_LHS_RE.match(cleaned)
    if m_sym:
        # Extract the main identifier token (e.g. 'a_n' -> 'a_n', '\alpha' -> '\alpha', 'x' -> 'x')
        inner = re.sub(r"^\\(?:hat|bar|tilde|dot|ddot)\s*\{\s*|\s*\}$", "", cleaned)
        inner = inner.rstrip("'")
        if inner in _RESERVED_CONSTANTS:
            return None
        return inner

    m_fn = _FUNC_SIG_LHS_RE.match(cleaned)
    if m_fn:
        fn_name = m_fn.group("name").lstrip("\\")
        if fn_name in _KNOWN_MATH_FUNCS or fn_name in _RESERVED_CONSTANTS:
            return None
        args = [a.strip() for a in m_fn.group("args").split(",") if a.strip()]
        # Arguments in a function definition must be simple parameter names, not numbers/expressions.
        if args and all(re.fullmatch(r"[A-Za-z](?:_[A-Za-z0-9]+)?", a) for a in args):
            return fn_name
    return None


def _symbol_appears_in_rhs(symbol_token: str, rhs: str) -> bool:
    escaped = re.escape(symbol_token)
    if symbol_token.startswith("\\"):
        pattern = escaped + r"(?![A-Za-z])"
    else:
        # Avoid matching 'e' inside '\exp' or 'x' inside '\max'
        pattern = r"(?<![\\A-Za-z])" + escaped + r"(?![A-Za-z0-9_])"
    return re.search(pattern, rhs) is not None


def _is_definition_pair(lhs_tex: str, op: str, rhs_tex: str) -> bool:
    if op != "=":
        return False
    # Do not silently swallow free-text prose or ±/ellipsis expressions as plain definitions.
    if _precheck_undecidable_reason(lhs_tex, op, rhs_tex) is not None:
        return False
    lhs_tex = normalize_tex_for_key(lhs_tex)
    # A signed coefficient such as -b=5 is a value assignment. Keep
    # equations with expressions on either side for the checker.
    if lhs_tex.startswith(("+", "-")) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", rhs_tex):
        if _SIMPLE_SYMBOL_LHS_RE.fullmatch(lhs_tex[1:]):
            lhs_tex = lhs_tex[1:]
    base = _extract_base_symbol_name(lhs_tex)
    if not base:
        return False
    if _symbol_appears_in_rhs(base, rhs_tex):
        return False
    return True


def _precheck_undecidable_reason(lhs_tex: str, op: str, rhs_tex: str) -> UndecidableReason | None:
    if op not in _SUPPORTED_COMPARE_OPS:
        return UndecidableReason.UNSUPPORTED_CONSTRUCT
    combined = f"{lhs_tex} {rhs_tex}"
    if _UNSUPPORTED_ENV_RE.search(combined):
        return UndecidableReason.UNSUPPORTED_CONSTRUCT
    if _CJK_CHAR_RE.search(combined):
        return UndecidableReason.FREE_TEXT
    for match in _FREE_TEXT_CMD_RE.finditer(combined):
        txt = match.group(1).strip()
        if txt:
            return UndecidableReason.FREE_TEXT
    if any(
        tok in combined
        for tok in (
            r"\cdots",
            r"\ldots",
            r"\dots",
            "...",
            r"\pm",
            r"\mp",
            r"\int",
            r"\oint",
            r"\lim",
        )
    ):
        return UndecidableReason.UNSUPPORTED_CONSTRUCT
    return None


def _claims_from_single_line(
    line_tex: str,
    *,
    start_index: int,
    continues_previous_row: bool = False,
    has_condition_context: bool,
) -> tuple[list[RelationClaim], str | None, bool]:
    """Parse one line into binary relation claims.

    Returns ``(claims, last_rhs, all_skipped_as_definition)``.
    """

    cleaned = _strip_outer_decorations(line_tex)
    if not cleaned or normalize_tex_for_key(cleaned) in _STANDALONE_OPS:
        return [], None, False

    # A separator between two complete relations starts an independent
    # chain. Keep commas in arguments and spacing around operators intact.
    tokens = _split_top_level_relations(cleaned, include_separators=True)
    if not any(op != "separator" for _, _, op in tokens):
        return [], None, False

    groups: list[tuple[str, list[str], list[str]]] = []
    group_start = 0
    segments: list[str] = []
    ops: list[str] = []
    cursor = 0
    for i, (op_start, op_end, canonical_op) in enumerate(tokens):
        if canonical_op == "separator":
            if not ops or i + 1 == len(tokens):
                continue
            next_start, _, next_op = tokens[i + 1]
            if next_op == "separator":
                continue
            left = cleaned[cursor:op_start].strip()
            right = cleaned[op_end:next_start].strip()
            if not left or not right:
                continue
            # Avoid splitting numbers such as 1,000 or spacing in 1\quad +2.
            if cleaned[op_start:op_end] == "," and left[-1].isdigit() and right.isdigit():
                continue
            if cleaned[op_start] == "\\" and (left[-1] in "+-*/" or right[0] in "+-*/"):
                continue
            segments.append(_strip_outer_decorations(cleaned[cursor:op_start]))
            groups.append((cleaned[group_start:op_start], segments, ops))
            group_start = op_end
            segments, ops = [], []
        else:
            segments.append(_strip_outer_decorations(cleaned[cursor:op_start]))
            ops.append(canonical_op)
        cursor = op_end
    segments.append(_strip_outer_decorations(cleaned[cursor:]))
    groups.append((cleaned[group_start:], segments, ops))

    claims: list[RelationClaim] = []
    for index, (raw, parts, operators) in enumerate(groups):
        claims.extend(
            _claims_from_chain(
                raw.strip(),
                parts,
                operators,
                start_index=start_index + len(claims),
                continues_previous_row=continues_previous_row and index == 0,
                has_condition_context=has_condition_context,
            )
        )
    return claims, segments[-1] if all(segments) else None, not claims


def _claims_from_chain(
    raw_tex: str,
    segments: list[str],
    ops: list[str],
    *,
    start_index: int,
    continues_previous_row: bool,
    has_condition_context: bool,
) -> list[RelationClaim]:
    # Malformed unary relation like ``= 5`` with no LHS
    if any(seg == "" for seg in segments):
        claim = RelationClaim(
            relation_index=start_index,
            lhs_tex=segments[0] if segments else "",
            op=ops[0],
            rhs_tex=segments[1] if len(segments) > 1 else "",
            raw_tex=raw_tex,
            has_condition_context=has_condition_context,
            precheck_undecidable=UndecidableReason.PARSE_FAILED,
        )
        return [claim]

    claims: list[RelationClaim] = []
    rel_idx = start_index
    for idx, op in enumerate(ops):
        lhs_seg = segments[idx]
        rhs_seg = segments[idx + 1]
        # In a chain ``f(x) = (x+1)^2 = x^2 + 2x + 1``, skip the leading
        # definition head ``f(x) = (x+1)^2`` and verify the algebraic steps!
        if idx == 0 and _is_definition_pair(lhs_seg, op, rhs_seg):
            continue
        # In an equation-solving chain ``x^2 - 5x + 6 = (x-2)(x-3) = 0``,
        # if the trailing step sets a multivariable/variable expression equal
        # to literal 0 while previous steps factored it, mark condition context
        # on the trailing ``= 0`` so it isn't misflagged as an invalid identity.
        step_cond = has_condition_context or (
            idx == len(ops) - 1 and len(ops) > 1 and op == "=" and rhs_seg == "0"
        )
        reason = _precheck_undecidable_reason(lhs_seg, op, rhs_seg)
        claims.append(
            RelationClaim(
                relation_index=rel_idx,
                is_continuation=continues_previous_row or idx > 0,
                lhs_tex=lhs_seg,
                op=op,
                rhs_tex=rhs_seg,
                raw_tex=f"{lhs_seg} {_pretty_op(op)} {rhs_seg}",
                has_condition_context=step_cond,
                precheck_undecidable=reason,
            )
        )
        rel_idx += 1

    return claims


def _pretty_op(op: str) -> str:
    return {
        "=": "=",
        "!=": r"\neq",
        "<=": r"\le",
        ">=": r"\ge",
        "<": "<",
        ">": ">",
    }.get(op, op)


def _strip_alignment_annotation(row: str) -> str:
    """Remove alignment tabs ``&`` and trailing ``&& \\text{(reason)}`` annotations."""

    parts = row.split("&")
    if len(parts) >= 3:
        tail = parts[-1].strip()
        if tail.startswith(r"\text") or tail.startswith("(") or _CJK_CHAR_RE.search(tail):
            parts = parts[:-1]
    return " ".join(p.strip() for p in parts if p.strip()).strip()


def _extract_claims_from_tex(
    raw_tex: str,
    *,
    has_condition_context: bool,
) -> tuple[tuple[RelationClaim, ...], bool]:
    """Extract all verifiable binary relation claims from one formula span."""

    # Premises are not standalone identities. Keep the entire implication
    # together, including aligned derivations spanning several rows.
    logic = _LOGIC_RE.search(raw_tex)
    if logic and _LOGIC_RE.fullmatch(normalize_tex_for_key(_strip_outer_decorations(raw_tex))):
        return (), False
    if logic:
        claim = RelationClaim(
            relation_index=0,
            lhs_tex=raw_tex[: logic.start()].strip(),
            op=logic.group(),
            rhs_tex=raw_tex[logic.end() :].strip(),
            raw_tex=raw_tex.strip(),
            precheck_undecidable=UndecidableReason.UNSUPPORTED_CONSTRUCT,
        )
        return (claim,), False

    align_match = _ALIGN_ENV_RE.match(raw_tex.strip())
    if not align_match:
        claims, _, skipped_def = _claims_from_single_line(
            raw_tex,
            start_index=0,
            has_condition_context=has_condition_context,
        )
        return tuple(claims), skipped_def

    rows = _split_top_level_rows(align_match.group("body"))
    all_claims: list[RelationClaim] = []
    prev_rhs: str | None = None
    saw_any_definition = False

    for row in rows:
        cleaned_row = _strip_outer_decorations(_strip_alignment_annotation(row))
        if not cleaned_row:
            continue
        hits = _split_top_level_relations(cleaned_row)
        if not hits:
            prev_rhs = None
            continue
        first_start, _, _ = hits[0]
        leading_lhs = cleaned_row[:first_start].strip()
        if not leading_lhs and prev_rhs is not None:
            # Continuation line ``&= expr`` chains from ``prev_rhs``.
            synthesized = f"{prev_rhs} {cleaned_row}"
            row_claims, last_rhs, skipped_def = _claims_from_single_line(
                synthesized,
                continues_previous_row=True,
                start_index=len(all_claims),
                has_condition_context=has_condition_context,
            )
        else:
            row_claims, last_rhs, skipped_def = _claims_from_single_line(
                cleaned_row,
                start_index=len(all_claims),
                has_condition_context=has_condition_context,
            )
        all_claims.extend(row_claims)
        if last_rhs is not None:
            prev_rhs = last_rhs
        if skipped_def:
            saw_any_definition = True

    return tuple(all_claims), (saw_any_definition and not all_claims)


def has_verifiable_math_candidates(markdown: str) -> bool:
    """Fast pure-Python precheck used after ``DONE`` to decide whether to schedule verification."""

    if not markdown or not _QUICK_RELATION_RE.search(markdown):
        return False
    formulas, _ = extract_verifiable_formulas(markdown, max_formulas=1)
    return len(formulas) > 0


def extract_verifiable_formulas(
    markdown: str,
    *,
    max_formulas: int = 50,
) -> tuple[list[ExtractedFormula], int]:
    """Extract up to ``max_formulas`` verifiable relational formulas from markdown.

    Returns ``(formulas, overflow_relation_count)``. Pure expressions without
    relational operators and pure definitions (``f(x) = x^2 + 1``, ``a = 3``)
    are excluded rather than emitted as undecidable noise.
    """

    if not markdown or not _QUICK_RELATION_RE.search(markdown):
        return [], 0

    masked = _mask_code(markdown)
    cap = max(1, int(max_formulas))
    results: list[ExtractedFormula] = []
    overflow = 0

    for match in _MATH_SPAN_RE.finditer(masked):
        inner, is_display = _unwrap_span(match)
        if _looks_like_currency_or_prose_span(inner):
            continue
        if not _QUICK_RELATION_RE.search(inner):
            continue
        key = compute_formula_key(inner)
        if not key:
            continue
        cond_ctx = _has_condition_context(masked, match.start())
        claims, skipped_def = _extract_claims_from_tex(
            inner,
            has_condition_context=cond_ctx,
        )
        if skipped_def or not claims:
            continue
        if len(results) >= cap:
            overflow += len(claims)
            continue
        results.append(
            ExtractedFormula(
                formula_key=key,
                raw_tex=inner.strip(),
                display_mode=is_display,
                claims=claims,
                skipped_as_definition=False,
            )
        )

    return results, overflow

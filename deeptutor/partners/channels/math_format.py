"""IM-friendly LaTeX formatting for channels without native math rendering (WeChat, Feishu).

Two-tier outbound transformation (never mutates stored Web JSONL):
- Tier 1 (zero dependencies, always available): converts LaTeX expressions into
  clean, readable Unicode typography while preserving code blocks and currency.
- Tier 2 (optional, automatic fallback to Tier 1): renders complex block formulas
  (matrices, aligned equations, integrals/sums with bounds, nested fractions)
  into a single crisp white-background PNG formula card attached via ``msg.media``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import html
import json
import logging
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
import uuid

logger = logging.getLogger(__name__)

# ── Unicode tables for Tier 1 ────────────────────────────────────────────────

_SUPERSCRIPTS: dict[str, str] = {
    "0": "⁰",
    "1": "¹",
    "2": "²",
    "3": "³",
    "4": "⁴",
    "5": "⁵",
    "6": "⁶",
    "7": "⁷",
    "8": "⁸",
    "9": "⁹",
    "+": "⁺",
    "-": "⁻",
    "=": "⁼",
    "(": "⁽",
    ")": "⁾",
    "n": "ⁿ",
    "i": "ⁱ",
    "T": "ᵀ",
    "t": "ᵗ",
    "*": "⁎",
}

_SUBSCRIPTS: dict[str, str] = {
    "0": "₀",
    "1": "₁",
    "2": "₂",
    "3": "₃",
    "4": "₄",
    "5": "₅",
    "6": "₆",
    "7": "₇",
    "8": "₈",
    "9": "₉",
    "+": "₊",
    "-": "₋",
    "=": "₌",
    "(": "₍",
    ")": "₎",
    "a": "ₐ",
    "e": "ₑ",
    "h": "ₕ",
    "i": "ᵢ",
    "j": "ⱼ",
    "k": "ₖ",
    "l": "ₗ",
    "m": "ₘ",
    "n": "ₙ",
    "o": "ₒ",
    "p": "ₚ",
    "r": "ᵣ",
    "s": "ₛ",
    "t": "ₜ",
    "u": "ᵤ",
    "v": "ᵥ",
    "x": "ₓ",
}

_BLACKBOARD_BOLD: dict[str, str] = {
    "R": "ℝ",
    "N": "ℕ",
    "Z": "ℤ",
    "Q": "ℚ",
    "C": "ℂ",
    "E": "𝔼",
    "P": "ℙ",
    "F": "𝔽",
}

_LATEX_SYMBOLS: dict[str, str] = {
    # Greek lowercase
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "varepsilon": "ε",
    "zeta": "ζ",
    "eta": "η",
    "theta": "θ",
    "vartheta": "ϑ",
    "iota": "ι",
    "kappa": "κ",
    "lambda": "λ",
    "mu": "μ",
    "nu": "ν",
    "xi": "ξ",
    "pi": "π",
    "varpi": "ϖ",
    "rho": "ρ",
    "varrho": "ϱ",
    "sigma": "σ",
    "varsigma": "ς",
    "tau": "τ",
    "upsilon": "υ",
    "phi": "φ",
    "varphi": "φ",
    "chi": "χ",
    "psi": "ψ",
    "omega": "ω",
    # Greek uppercase
    "Gamma": "Γ",
    "Delta": "Δ",
    "Theta": "Θ",
    "Lambda": "Λ",
    "Xi": "Ξ",
    "Pi": "Π",
    "Sigma": "Σ",
    "Upsilon": "Υ",
    "Phi": "Φ",
    "Psi": "Ψ",
    "Omega": "Ω",
    # Operators & relations
    "pm": "±",
    "mp": "∓",
    "times": "×",
    "div": "÷",
    "cdot": "·",
    "cdots": "⋯",
    "ldots": "…",
    "dots": "…",
    "vdots": "⋮",
    "ddots": "⋱",
    "ast": "*",
    "star": "⋆",
    "circ": "∘",
    "bullet": "•",
    "oplus": "⊕",
    "otimes": "⊗",
    "le": "≤",
    "leq": "≤",
    "ge": "≥",
    "geq": "≥",
    "ne": "≠",
    "neq": "≠",
    "approx": "≈",
    "equiv": "≡",
    "sim": "∼",
    "simeq": "≃",
    "cong": "≅",
    "propto": "∝",
    "ll": "≪",
    "gg": "≫",
    "in": "∈",
    "notin": "∉",
    "ni": "∋",
    "subset": "⊂",
    "subseteq": "⊆",
    "supset": "⊃",
    "supseteq": "⊇",
    "cup": "∪",
    "cap": "∩",
    "emptyset": "∅",
    "varnothing": "∅",
    "setminus": "\\",
    "forall": "∀",
    "exists": "∃",
    "nexists": "∄",
    "neg": "¬",
    "lnot": "¬",
    "land": "∧",
    "wedge": "∧",
    "lor": "∨",
    "vee": "∨",
    "implies": "⇒",
    "iff": "⇔",
    "to": "→",
    "rightarrow": "→",
    "leftarrow": "←",
    "leftrightarrow": "↔",
    "Rightarrow": "⇒",
    "Leftarrow": "⇐",
    "Leftrightarrow": "⇔",
    "mapsto": "↦",
    "uparrow": "↑",
    "downarrow": "↓",
    # Calculus & big operators
    "infty": "∞",
    "partial": "∂",
    "nabla": "∇",
    "sum": "∑",
    "prod": "∏",
    "int": "∫",
    "iint": "∬",
    "iiint": "∭",
    "oint": "∮",
    "lim": "lim",
    "max": "max",
    "min": "min",
    "sup": "sup",
    "inf": "inf",
    "arg": "arg",
    "det": "det",
    "tr": "tr",
    "rank": "rank",
    "dim": "dim",
    "ker": "ker",
    "log": "log",
    "ln": "ln",
    "exp": "exp",
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "cot": "cot",
    "sec": "sec",
    "csc": "csc",
    "arcsin": "arcsin",
    "arccos": "arccos",
    "arctan": "arctan",
    "sinh": "sinh",
    "cosh": "cosh",
    "tanh": "tanh",
    # Geometry & misc
    "perp": "⊥",
    "parallel": "∥",
    "angle": "∠",
    "triangle": "△",
    "degree": "°",
    "therefore": "∴",
    "because": "∵",
    "ell": "ℓ",
    "hbar": "ℏ",
    "Re": "Re",
    "Im": "Im",
    "prime": "′",
    "langle": "⟨",
    "rangle": "⟩",
    "lceil": "⌈",
    "rceil": "⌉",
    "lfloor": "⌊",
    "rfloor": "⌋",
    "Vert": "‖",
    "vert": "|",
    "mid": "|",
    "quad": "  ",
    "qquad": "    ",
}

_IGNORED_COMMANDS = frozenset(
    {
        "left",
        "right",
        "big",
        "Big",
        "bigg",
        "Bigg",
        "bigl",
        "bigr",
        "Bigl",
        "Bigr",
        "displaystyle",
        "textstyle",
        "scriptstyle",
        "limits",
        "nolimits",
        "notag",
        "nonumber",
        "hline",
    }
)

_TEXT_WRAPPERS = frozenset(
    {
        "text",
        "textrm",
        "textit",
        "textbf",
        "mathrm",
        "mathbf",
        "mathit",
        "mathsf",
        "mathtt",
        "mathcal",
        "boldsymbol",
        "bm",
        "operatorname",
        "boxed",
    }
)

_ACCENT_MARKS: dict[str, str] = {
    "hat": "\u0302",
    "widehat": "\u0302",
    "bar": "\u0304",
    "overline": "\u0304",
    "tilde": "\u0303",
    "widetilde": "\u0303",
    "vec": "\u20d7",
    "dot": "\u0307",
    "ddot": "\u0308",
}

_COMPLEX_ENV_RE = re.compile(
    r"\\begin\{(?:[bpvBV]?matrix|smallmatrix|aligned?|align\*?|cases|array|gather\*?|eqnarray\*?|split)\}"
)
_COMPLEX_OP_RE = re.compile(
    r"\\(?:iint|iiint|oint|int|sum|prod|lim|binom|dfrac|cfrac)(?![A-Za-z])"
)
_FRAC_RE = re.compile(r"\\(?:d|t|c)?frac(?![A-Za-z])")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_CODE_SPAN_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)")
_BLOCK_MATH_RE = re.compile(r"(?<!\\)\$\$([\s\S]+?)(?<!\\)\$\$|\\\[([\s\S]+?)\\\]")
_INLINE_PAREN_RE = re.compile(r"\\\((.+?)\\\)", re.DOTALL)
# Inline $...$ must not start/end with whitespace, cannot span blank lines,
# and closing $ must not be immediately followed by a digit (protects "$5 to $10").
_INLINE_DOLLAR_RE = re.compile(
    r"(?<!\\)(?<!\$)\$(?!\$)(?!\s)([^$\n]+?)(?<!\s)(?<!\\)\$(?!\$|\d)"
)


@dataclass(frozen=True)
class PreparedImMessage:
    """Transformed outbound message content + media paths + temp files to clean up."""

    content: str
    media: list[str] = field(default_factory=list)
    temp_files: list[str] = field(default_factory=list)
    rendered_formula_count: int = 0


def _read_braced(src: str, pos: int) -> tuple[str, int]:
    """Read a ``{...}`` group or a single token starting at *pos*."""
    n = len(src)
    while pos < n and src[pos].isspace():
        pos += 1
    if pos >= n:
        return "", pos
    if src[pos] == "{":
        depth = 0
        start = pos + 1
        i = pos
        while i < n:
            ch = src[i]
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return src[start:i], i + 1
            i += 1
        return src[start:], n
    if src[pos] == "\\":
        j = pos + 1
        if j < n and src[j].isalpha():
            while j < n and src[j].isalpha():
                j += 1
            return src[pos:j], j
        return src[pos : min(pos + 2, n)], min(pos + 2, n)
    return src[pos], pos + 1


def _to_script(text: str, table: dict[str, str], prefix: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return ""
    if all(ch in table or ch == " " for ch in cleaned):
        return "".join(table.get(ch, ch) for ch in cleaned)
    if len(cleaned) == 1:
        return f"{prefix}{cleaned}"
    return f"{prefix}({cleaned})"


def _needs_parens_in_frac(expr: str) -> bool:
    s = expr.strip()
    if not s:
        return False
    if s.startswith("(") and s.endswith(")"):
        return False
    return any(ch in s for ch in (" ", "+", "-", "±", "×", "÷", "/"))


def _format_environment(env: str, body: str) -> str:
    rows = [r.strip() for r in re.split(r"\\\\", body.strip()) if r.strip()]
    if env in {"bmatrix", "pmatrix", "vmatrix", "Bmatrix", "Vmatrix", "matrix", "smallmatrix", "array"}:
        lbr, rbr = {
            "bmatrix": ("[", "]"),
            "pmatrix": ("(", ")"),
            "vmatrix": ("|", "|"),
            "Bmatrix": ("{", "}"),
            "Vmatrix": ("‖", "‖"),
        }.get(env, ("[", "]"))
        formatted_rows = []
        for row in rows:
            cols = [_convert_latex_expr(c.strip()) for c in row.split("&")]
            formatted_rows.append(f"{lbr} " + ", ".join(cols) + f" {rbr}")
        if len(formatted_rows) <= 2:
            return "[ " + "; ".join(formatted_rows) + " ]"
        return "\n".join(formatted_rows)
    if env == "cases":
        formatted_rows = []
        for row in rows:
            parts = [_convert_latex_expr(c.strip()) for c in row.split("&")]
            formatted_rows.append("  • " + " , ".join(parts))
        return "\n".join(formatted_rows)
    # aligned / align / gather / split
    formatted_rows = []
    for row in rows:
        cleaned = row.replace("&", " ")
        formatted_rows.append(_convert_latex_expr(cleaned))
    return "\n".join(formatted_rows)


def _convert_latex_expr(expr: str) -> str:
    """Convert a single LaTeX math expression (without outer $ delimiters) to Unicode."""
    s = expr.strip()
    if not s:
        return ""

    # Handle \begin{env}...\end{env} blocks first
    env_pattern = re.compile(r"\\begin\{([^}]+)\}(?:\[[^\]]*\])?(?:\{[^}]*\})?([\s\S]*?)\\end\{\1\}")
    while True:
        match = env_pattern.search(s)
        if not match:
            break
        env_name = match.group(1).rstrip("*")
        replacement = _format_environment(env_name, match.group(2))
        s = s[: match.start()] + replacement + s[match.end() :]

    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\":
            if i + 1 >= n:
                i += 1
                continue
            nxt = s[i + 1]
            # Spacing / escaped punctuation
            if nxt in {",", ";", ":", " "}:
                out.append(" ")
                i += 2
                continue
            if nxt == "!":
                i += 2
                continue
            if nxt == "\\":
                out.append("\n")
                i += 2
                continue
            if nxt in {"{", "}", "%", "$", "&", "#", "_"}:
                out.append(nxt)
                i += 2
                continue
            if nxt == "|":
                out.append("‖")
                i += 2
                continue
            # Named command
            j = i + 1
            while j < n and s[j].isalpha():
                j += 1
            cmd = s[i + 1 : j]
            i = j

            if not cmd:
                continue
            if cmd in _IGNORED_COMMANDS:
                # \left. or \right. consumes trailing invisible delimiter dot
                if cmd in {"left", "right"} and i < n and s[i] == ".":
                    i += 1
                continue
            if cmd in {"frac", "dfrac", "tfrac", "cfrac"}:
                num_raw, i = _read_braced(s, i)
                den_raw, i = _read_braced(s, i)
                num = _convert_latex_expr(num_raw)
                den = _convert_latex_expr(den_raw)
                num_s = f"({num})" if _needs_parens_in_frac(num) else num
                den_s = f"({den})" if _needs_parens_in_frac(den) else den
                out.append(f"{num_s}/{den_s}")
                continue
            if cmd == "binom":
                top_raw, i = _read_braced(s, i)
                bot_raw, i = _read_braced(s, i)
                out.append(f"C({_convert_latex_expr(top_raw)}, {_convert_latex_expr(bot_raw)})")
                continue
            if cmd == "sqrt":
                root_index = ""
                if i < n and s[i] == "[":
                    end_idx = s.find("]", i + 1)
                    if end_idx != -1:
                        root_index = _convert_latex_expr(s[i + 1 : end_idx])
                        i = end_idx + 1
                body_raw, i = _read_braced(s, i)
                body = _convert_latex_expr(body_raw)
                prefix = _to_script(root_index, _SUPERSCRIPTS, "") if root_index else ""
                if len(body) <= 2 and not any(c in body for c in (" ", "+", "-", "/")):
                    out.append(f"{prefix}√{body}")
                else:
                    out.append(f"{prefix}√({body})")
                continue
            if cmd == "mathbb":
                inner, i = _read_braced(s, i)
                mapped = "".join(_BLACKBOARD_BOLD.get(c, c) for c in inner.strip())
                out.append(mapped)
                continue
            if cmd in _TEXT_WRAPPERS:
                inner, i = _read_braced(s, i)
                out.append(_convert_latex_expr(inner) if cmd in {"mathbf", "boldsymbol", "bm", "boxed"} else inner)
                continue
            if cmd in _ACCENT_MARKS:
                inner, i = _read_braced(s, i)
                inner_conv = _convert_latex_expr(inner)
                mark = _ACCENT_MARKS[cmd]
                if len(inner_conv) == 1:
                    out.append(inner_conv + mark)
                else:
                    out.append(f"{cmd}({inner_conv})")
                continue
            if cmd in _LATEX_SYMBOLS:
                sym = _LATEX_SYMBOLS[cmd]
                out.append(sym)
                continue
            # Unknown command: drop leading backslash to keep readable text
            out.append(cmd)
            continue

        if ch in {"^", "_"}:
            arg_raw, i = _read_braced(s, i + 1)
            arg = _convert_latex_expr(arg_raw)
            if ch == "^" and arg in {"∘", "°"}:
                out.append("°")
            elif ch == "^":
                out.append(_to_script(arg, _SUPERSCRIPTS, "^"))
            else:
                out.append(_to_script(arg, _SUBSCRIPTS, "_"))
            continue

        if ch in {"{", "}"}:
            i += 1
            continue

        out.append(ch)
        i += 1

    text = "".join(out)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def _looks_like_math_inline(expr: str) -> bool:
    """Guard against false positives on currency or plain prose between two $ signs."""
    s = expr.strip()
    if not s:
        return False
    # Currency guard: pure numbers like "5" or "100.50" shouldn't happen unless paired,
    # and prose with lots of spaces and no math tokens is unlikely to be inline LaTeX.
    if re.fullmatch(r"\d+(?:[.,]\d+)?", s):
        return False
    if "\\" in s or "^" in s or "_" in s or any(op in s for op in ("=", "+", "-", "<", ">", "/", "*")):
        return True
    # Short single variable / identifier like $x$, $n$, $A$, $f(x)$
    if len(s) <= 12 and re.fullmatch(r"[A-Za-z][A-Za-z0-9(), ]*", s):
        return True
    return False


def latex_to_unicode(text: str) -> str:
    """Convert LaTeX math expressions in *text* to clean Unicode while leaving code intact."""
    if not text or ("$" not in text and "\\(" not in text and "\\[" not in text):
        return text

    parts = _CODE_SPAN_RE.split(text)
    converted_parts: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            # Inside ```...``` or `...` — keep verbatim
            converted_parts.append(part)
            continue

        def _replace_block(m: re.Match[str]) -> str:
            raw = m.group(1) if m.group(1) is not None else m.group(2)
            return _convert_latex_expr(raw or "")

        def _replace_paren(m: re.Match[str]) -> str:
            return _convert_latex_expr(m.group(1))

        def _replace_inline(m: re.Match[str]) -> str:
            expr = m.group(1)
            if not _looks_like_math_inline(expr):
                return m.group(0)
            return _convert_latex_expr(expr)

        segment = _BLOCK_MATH_RE.sub(_replace_block, part)
        segment = _INLINE_PAREN_RE.sub(_replace_paren, segment)
        segment = _INLINE_DOLLAR_RE.sub(_replace_inline, segment)
        converted_parts.append(segment)

    return "".join(converted_parts)


def is_complex_latex(expr: str) -> bool:
    """Return True when a block formula benefits from image rendering over plain Unicode."""
    s = expr.strip()
    if not s:
        return False
    if _COMPLEX_ENV_RE.search(s):
        return True
    if _COMPLEX_OP_RE.search(s):
        return True
    frac_count = len(_FRAC_RE.findall(s))
    if frac_count >= 2:
        return True
    if frac_count == 1 and ("\\sqrt" in s or len(s) >= 28):
        return True
    if "\\\\" in s:
        return True
    return False


# ── Tier 2: MathJax SVG -> merged white-background PNG card ──────────────────


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    mise = shutil.which("mise")
    if mise:
        return mise
    return None


def _render_script_path() -> Path | None:
    repo_root = Path(__file__).resolve().parents[3]
    candidate = repo_root / "web" / "scripts" / "render_math_svg.mjs"
    if candidate.is_file() and (repo_root / "web" / "node_modules" / "mathjax-full").exists():
        return candidate
    return None


def _strip_outer_svg(svg_str: str) -> tuple[str, list[float]]:
    vb_match = re.search(r'viewBox="([^"]+)"', svg_str)
    vb = (
        [float(x) for x in vb_match.group(1).split()]
        if vb_match
        else [0.0, 0.0, 1000.0, 500.0]
    )
    inner_match = re.search(r"<svg[^>]*>([\s\S]*)</svg>", svg_str)
    inner = inner_match.group(1) if inner_match else svg_str
    inner = inner.replace("currentColor", "#18181b")
    return inner, vb


def _compose_formula_card_svg(items: list[dict[str, Any]]) -> str:
    """Combine one or more MathJax SVGs into one clean white formula card."""
    # MathJax viewBox units are roughly 1000 units = 1em; scale to ~24px/em for crisp readability.
    scale = 0.026
    pad_x = 32.0
    pad_y = 26.0
    gap_y = 24.0
    label_w = 42.0 if len(items) > 1 else 0.0
    min_card_w = 340.0

    parsed: list[tuple[str, float, float, float, float]] = []
    max_content_w = 0.0
    total_h = pad_y
    for idx, item in enumerate(items):
        inner, vb = _strip_outer_svg(str(item.get("svg") or ""))
        vx, vy, vw, vh = vb if len(vb) == 4 else (0.0, 0.0, 1000.0, 500.0)
        w_px = max(vw * scale, 20.0)
        h_px = max(vh * scale, 20.0)
        parsed.append((inner, vx, vy, w_px, h_px))
        max_content_w = max(max_content_w, w_px)
        total_h += h_px
        if idx < len(items) - 1:
            total_h += gap_y
    total_h += pad_y

    card_w = max(min_card_w, pad_x * 2 + label_w + max_content_w)

    chunks = [
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{card_w:.1f}" height="{total_h:.1f}" viewBox="0 0 {card_w:.1f} {total_h:.1f}">',
        f'<rect x="0" y="0" width="{card_w:.1f}" height="{total_h:.1f}" rx="12" fill="#ffffff" stroke="#e4e4e7" stroke-width="1.5"/>',
    ]

    cursor_y = pad_y
    for idx, (inner, vx, vy, w_px, h_px) in enumerate(parsed):
        if len(items) > 1:
            label_y = cursor_y + h_px / 2 + 6
            chunks.append(
                f'<text x="{pad_x:.1f}" y="{label_y:.1f}" '
                f'font-family="Helvetica, Arial, sans-serif" font-size="16" font-weight="600" fill="#71717a">'
                f"{html.escape(f'({idx + 1})')}</text>"
            )
        # Center single formula horizontally; left-align numbered list
        if len(items) == 1:
            offset_x = (card_w - w_px) / 2.0
        else:
            offset_x = pad_x + label_w
        tx = offset_x - vx * scale
        ty = cursor_y - vy * scale
        chunks.append(
            f'<g transform="translate({tx:.2f},{ty:.2f}) scale({scale:.5f})" fill="#18181b" stroke="#18181b">'
            f"{inner}</g>"
        )
        cursor_y += h_px
        if idx < len(items) - 1:
            div_y = cursor_y + gap_y / 2.0
            chunks.append(
                f'<line x1="{pad_x:.1f}" y1="{div_y:.1f}" x2="{card_w - pad_x:.1f}" y2="{div_y:.1f}" '
                f'stroke="#f4f4f5" stroke-width="1"/>'
            )
            cursor_y += gap_y

    chunks.append("</svg>")
    return "\n".join(chunks)


def _rasterize_svg_to_png(svg_markup: str, output_path: Path) -> bool:
    """Rasterize standalone SVG to crisp white-background PNG using PyMuPDF."""
    try:
        import pymupdf  # type: ignore[import-not-found]
    except Exception:
        return False

    try:
        doc = pymupdf.open(stream=svg_markup.encode("utf-8"), filetype="svg")
        try:
            page = doc[0]
            pix = page.get_pixmap(dpi=220, alpha=False)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            pix.save(str(output_path))
        finally:
            doc.close()
        return output_path.is_file() and output_path.stat().st_size > 0
    except Exception:
        logger.debug("PyMuPDF SVG rasterization failed", exc_info=True)
        return False


async def render_formulas_card_png(
    formulas: list[str],
    output_path: Path,
    *,
    timeout_s: float = 8.0,
) -> bool:
    """Render *formulas* into one white-background PNG card at *output_path*.

    Returns ``False`` cleanly when Node, ``mathjax-full``, or ``pymupdf`` is
    unavailable so callers can fall back to Tier 1 Unicode formatting.
    """
    if not formulas:
        return False
    script = _render_script_path()
    node_bin = _find_node_binary()
    if script is None or node_bin is None:
        return False

    cmd = (
        [node_bin, "exec", "node@22.23.5", "--", "node", str(script)]
        if Path(node_bin).name == "mise"
        else [node_bin, str(script)]
    )
    stdin_bytes = json.dumps({"formulas": formulas}, ensure_ascii=False).encode("utf-8")

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(stdin_bytes), timeout=timeout_s)
        if proc.returncode != 0:
            logger.debug(
                "MathJax SVG renderer exited with %s: %s",
                proc.returncode,
                stderr.decode("utf-8", errors="ignore")[:300],
            )
            return False
        data = json.loads(stdout.decode("utf-8"))
        svgs = data.get("svgs") or []
        if len(svgs) != len(formulas):
            return False
        card_svg = _compose_formula_card_svg(svgs)
        return await asyncio.to_thread(_rasterize_svg_to_png, card_svg, output_path)
    except Exception:
        logger.debug("Formula card PNG rendering failed; falling back to Unicode", exc_info=True)
        return False


async def prepare_im_math_message(
    content: str,
    *,
    media: list[str] | None = None,
    temp_dir: Path | None = None,
    enable_images: bool = True,
) -> PreparedImMessage:
    """Prepare *content* and *media* for IM channels lacking native LaTeX rendering.

    - Complex block equations (matrices, aligned systems, bounded integrals/sums,
      nested fractions) are merged into a single crisp PNG formula card attached
      to ``media``, with numbered placeholders in the text.
    - All remaining inline/simple LaTeX (and any block whose image render fails)
      is converted to readable Unicode typography.
    """
    base_media = list(media or [])
    if not content or ("$" not in content and "\\(" not in content and "\\[" not in content):
        return PreparedImMessage(content=content, media=base_media)

    parts = _CODE_SPAN_RE.split(content)
    complex_blocks: list[tuple[int, int, int, str]] = []  # (part_idx, start, end, expr)

    if enable_images:
        for part_idx, part in enumerate(parts):
            if part_idx % 2 == 1:
                continue
            for match in _BLOCK_MATH_RE.finditer(part):
                raw_expr = (match.group(1) if match.group(1) is not None else match.group(2) or "").strip()
                if is_complex_latex(raw_expr):
                    complex_blocks.append((part_idx, match.start(), match.end(), raw_expr))

    temp_files: list[str] = []
    rendered_count = 0

    if complex_blocks:
        target_dir = temp_dir or Path(tempfile.gettempdir()) / "deeptutor_im_math"
        out_path = target_dir / f"formula_{uuid.uuid4().hex[:12]}.png"
        ok = await render_formulas_card_png([item[3] for item in complex_blocks], out_path)
        if ok:
            temp_files.append(str(out_path))
            base_media.append(str(out_path))
            rendered_count = len(complex_blocks)
            is_cjk = bool(_CJK_RE.search(content))

            # Replace complex blocks with clean numbered markers (reverse order per part).
            by_part: dict[int, list[tuple[int, int, int]]] = {}
            for seq, (part_idx, start, end, _expr) in enumerate(complex_blocks, start=1):
                by_part.setdefault(part_idx, []).append((seq, start, end))

            for part_idx, replacements in by_part.items():
                segment = parts[part_idx]
                for seq, start, end in reversed(replacements):
                    if len(complex_blocks) == 1:
                        marker = "[见公式图]" if is_cjk else "[See formula image]"
                    else:
                        marker = f"[见公式图 ({seq})]" if is_cjk else f"[See formula ({seq})]"
                    segment = segment[:start] + marker + segment[end:]
                parts[part_idx] = segment

    merged_text = "".join(parts)
    formatted_text = latex_to_unicode(merged_text)
    return PreparedImMessage(
        content=formatted_text,
        media=base_media,
        temp_files=temp_files,
        rendered_formula_count=rendered_count,
    )


def cleanup_temp_files(paths: list[str]) -> None:
    for file_path in paths:
        try:
            Path(file_path).unlink(missing_ok=True)
        except OSError:
            pass


__all__ = [
    "PreparedImMessage",
    "cleanup_temp_files",
    "is_complex_latex",
    "latex_to_unicode",
    "prepare_im_math_message",
    "render_formulas_card_png",
]

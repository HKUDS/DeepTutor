"""Deterministic formula key shared between Python backend and TypeScript frontend.

Keep the normalization rules in lockstep with ``web/lib/math-verify-key.ts``
so both sides derive the exact same key from a rendered math span.
"""

from __future__ import annotations

import hashlib
import re

_STYLE_COMMANDS_RE = re.compile(
    r"\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle)(?![A-Za-z])"
)
_SIZING_COMMANDS_RE = re.compile(
    r"\\(?:left|right|bigl|bigr|Bigl|Bigr|biggl|biggr|Biggl|Biggr|middle)(?:\s*\.)?(?![A-Za-z])"
)
_SPACING_COMMANDS_RE = re.compile(
    r"\\[,;:!]|\\(?:quad|qquad|enspace|thinspace|medspace|thickspace)(?![A-Za-z])"
)
_TAG_COMMAND_RE = re.compile(r"\\(?:notag|nonumber)(?![A-Za-z])|\\tag\*?\s*\{[^{}]*\}")
_WHITESPACE_RE = re.compile(r"\s+")
# Collapse whitespace around common operators/delimiters so minor spacing
# rewrites (e.g. ``a = b`` vs ``a=b``) map to the same canonical key.
_OP_SPACE_RE = re.compile(r"\s*([=<>+\-*/^_,;:()\[\]{}|&])\s*")


def normalize_tex_for_key(tex: str) -> str:
    """Canonicalize presentation-only LaTeX tokens before hashing."""

    s = str(tex or "").strip()
    if not s:
        return ""
    s = _TAG_COMMAND_RE.sub("", s)
    s = _STYLE_COMMANDS_RE.sub("", s)
    s = _SIZING_COMMANDS_RE.sub("", s)
    s = _SPACING_COMMANDS_RE.sub(" ", s)
    s = _WHITESPACE_RE.sub(" ", s).strip()
    s = _OP_SPACE_RE.sub(r"\1", s)
    return s


def compute_formula_key(tex: str) -> str:
    """Return a 16-hex-char SHA-1 prefix for the normalized TeX span."""

    canonical = normalize_tex_for_key(tex)
    if not canonical:
        return ""
    # SHA-1 is used purely as a deterministic content fingerprint, not for security.
    return hashlib.sha1(canonical.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]

"""Helpers for normalizing learner-facing text."""

from __future__ import annotations

import json
import re

# Match dense JSON-style ``\\uXXXX`` runs (3+ escapes), mirroring the web
# markdown decoder so mastery / ask_user cards do not leak literal escapes (#973).
_ESCAPED_UNICODE_RUN = re.compile(r"(?:\\u[0-9a-fA-F]{4}){3,}")

# Inline code is matched separately: code wins over emphasis, so a delimiter
# written inside backticks is never a formatting marker.
_CODE_WRAPPER = re.compile(r"(?<![\\\x60])(\x60+)[^\x60]+(\1)(?!\x60)")

# Match paired delimiters and leave literal operators such as 2**3 intact.
_FORMATTING_WRAPPERS = (
    re.compile(
        r"(?<![\\*A-Za-z0-9])(\*\*|__)(?=\S)(?:(?!\1).)+?(?<=\S)(\1)(?![*A-Za-z0-9])",
        re.DOTALL,
    ),
    re.compile(r"(?<![\\$])(\${1,2})[^$]+(\1)(?![$0-9])"),
    re.compile(r"(?<!\\)(\\\()(?:(?!\\[()]).)+?(\\\))", re.DOTALL),
    re.compile(r"(?<!\\)(\\\[)(?:(?!\\[\[\]]).)+?(\\\])", re.DOTALL),
)


def inline_formatting_markers(text: str) -> dict[int, int]:
    """Map inline wrapper starts to end offsets while keeping wrapped text.

    Inline code wins over emphasis. A ``**`` written inside backticks is code,
    and two separate snippets must not pair up across the text between them:
    ``"use `**a` and `b**` here"`` used to lose both operators as one bold
    span, turning the snippets into ``a`` and ``b``.
    """
    markers = {}
    code_spans = [(match.start(), match.end()) for match in _CODE_WRAPPER.finditer(text)]

    def _in_code(position: int) -> bool:
        return any(start <= position < end for start, end in code_spans)

    for match in _CODE_WRAPPER.finditer(text):
        for start, end in match.regs[1:]:
            markers[start] = end

    for pattern in _FORMATTING_WRAPPERS:
        for match in pattern.finditer(text):
            for start, end in match.regs[1:]:
                # A delimiter that opens or closes inside a code span is code.
                if _in_code(start) or _in_code(end - 1):
                    continue
                markers[start] = end
    return markers


def decode_escaped_unicode_for_display(text: str) -> str:
    """Decode dense ``\\uXXXX`` runs when they clearly represent non-ASCII text."""
    if not text or "\\u" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        run = match.group(0)
        # Decode the run as a JSON string, like the web decoder's JSON.parse:
        # characters outside the BMP (emoji, math letters) arrive as UTF-16
        # surrogate pairs that must be joined into one code point.
        # ``unicode_escape`` keeps the two halves as lone surrogates, which
        # UTF-8 cannot encode.
        try:
            decoded = json.loads(f'"{run}"')
        except ValueError:
            return run
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in decoded):
            # An unpaired surrogate is not text; keep the escapes visible.
            return run
        if any(ord(ch) > 0x7F for ch in decoded):
            return decoded
        return run

    return _ESCAPED_UNICODE_RUN.sub(_replace, text)


__all__ = ["decode_escaped_unicode_for_display", "inline_formatting_markers"]

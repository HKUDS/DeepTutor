"""Helpers for normalizing learner-facing text."""

from __future__ import annotations

import json
import re

# Match dense JSON-style ``\\uXXXX`` runs (3+ escapes), mirroring the web
# markdown decoder so mastery / ask_user cards do not leak literal escapes (#973).
_ESCAPED_UNICODE_RUN = re.compile(r"(?:\\u[0-9a-fA-F]{4}){3,}")

# Inline code is matched separately: code wins over emphasis, so a delimiter
# written inside backticks is never a formatting marker. Fences are taken
# whole, even when the body itself contains a backtick.
_CODE_WRAPPER = re.compile(r"(?<![\\\x60])(\x60+)[^\x60]+(\1)(?!\x60)")
_FENCE = re.compile(r"```[^\n`]*\n.*?```", re.DOTALL)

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


def _complete_code_spans(text: str) -> list[tuple[int, int, int, int]]:
    """Return ``(start, end, opening backticks, closing backticks)``."""
    spans: list[tuple[int, int, int, int]] = []
    for match in _FENCE.finditer(text):
        raw = match.group(0)
        open_len = len(raw) - len(raw.lstrip("`"))
        close_len = len(raw) - len(raw.rstrip("`"))
        spans.append((match.start(), match.end(), open_len, close_len))
    occupied = [(start, end) for start, end, _, _ in spans]
    for match in _CODE_WRAPPER.finditer(text):
        start, end = match.span()
        if any(start < stop and end > begin for begin, stop in occupied):
            continue
        spans.append((start, end, len(match.group(1)), len(match.group(2))))
    spans.sort()
    return spans


def _operator_prefix(text: str, start: int, end: int, open_len: int, close_len: int) -> str:
    """Last letter of a code body, so ``n**2`` stays an operator after the span."""
    body = text[start + open_len : end - close_len]
    tail = body[-1:] if body else ""
    if len(tail) == 1 and tail.isascii() and tail.isalnum():
        return tail
    return ""


def _mark_outside_code(
    text: str,
    gap_start: int,
    gap_end: int,
    prefix: str,
    markers: dict[int, int],
) -> None:
    if gap_start >= gap_end:
        return
    segment = f"{prefix}{text[gap_start:gap_end]}"
    shift = len(prefix)
    for pattern in _FORMATTING_WRAPPERS:
        for match in pattern.finditer(segment):
            for rel_start, rel_end in match.regs[1:]:
                if rel_start < shift:
                    continue
                markers[gap_start + rel_start - shift] = gap_start + rel_end - shift


def inline_formatting_markers(text: str) -> dict[int, int]:
    """Map inline wrapper starts to end offsets while keeping wrapped text.

    Complete code spans come out first. Emphasis and the other wrappers then
    run only in the gaps, so a ``**`` cannot pair through a code span or with
    a ``**`` written inside one. ``use `**a` and `b**` here`` keeps both
    operators. A letter at the end of a code body still counts, so ``n**2``
    glued on after that span keeps the operator.
    """
    markers: dict[int, int] = {}
    spans = _complete_code_spans(text)
    for start, end, open_len, close_len in spans:
        if open_len:
            markers[start] = start + open_len
        close_at = end - close_len
        if close_len and close_at != start:
            markers[close_at] = end
    cursor = 0
    prefix = ""
    for start, end, open_len, close_len in spans:
        _mark_outside_code(text, cursor, start, prefix, markers)
        prefix = _operator_prefix(text, start, end, open_len, close_len)
        cursor = end
    _mark_outside_code(text, cursor, len(text), prefix, markers)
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

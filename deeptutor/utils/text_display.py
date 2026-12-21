"""Helpers for normalizing learner-facing text."""

from __future__ import annotations

import json
import re

# Match dense JSON-style ``\\uXXXX`` runs (3+ escapes), mirroring the web
# markdown decoder so mastery / ask_user cards do not leak literal escapes (#973).
_ESCAPED_UNICODE_RUN = re.compile(r"(?:\\u[0-9a-fA-F]{4}){3,}")

# Match paired delimiters and leave literal operators such as 2**3 intact.
_FORMATTING_WRAPPERS = (
    re.compile(
        r"(?<![\\*A-Za-z0-9])(\*\*|__)(?=\S)(?:(?!\1).)+?(?<=\S)(\1)(?![*A-Za-z0-9])",
        re.DOTALL,
    ),
    re.compile(r"(?<![\\\x60])(\x60+)[^\x60]+(\1)(?!\x60)"),
    re.compile(r"(?<![\\$])(\${1,2})[^$]+(\1)(?![$0-9])"),
    re.compile(r"(?<!\\)(\\\()(?:(?!\\[()]).)+?(\\\))", re.DOTALL),
    re.compile(r"(?<!\\)(\\\[)(?:(?!\\[\[\]]).)+?(\\\])", re.DOTALL),
)


def inline_formatting_markers(text: str) -> dict[int, int]:
    """Map inline wrapper starts to end offsets while keeping wrapped text."""
    markers = {}
    for pattern in _FORMATTING_WRAPPERS:
        for match in pattern.finditer(text):
            for start, end in match.regs[1:]:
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


_CODE_FENCE_LINE = re.compile(r" {0,3}(`{3,})(?:[ \t]*([A-Za-z0-9_.+#-]+))?")


def _has_closed_code_fence(text: str) -> bool:
    opening = 0
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = _CODE_FENCE_LINE.fullmatch(line.rstrip(" \t"))
        if match is None:
            continue
        ticks, language = match.groups()
        if not opening:
            opening = len(ticks)
        elif language is None and len(ticks) >= opening:
            return True
    return False


def _escape_unambiguous_bare_quotes(text: str) -> str | None:
    # Do not reinterpret escapes inside a raw quoted span: for example, a
    # literal \n in print("a\nb") is indistinguishable from an encoded newline.
    quotes = [match.start(1) for match in re.finditer(r'(?<!\\)(?:\\\\)*(")', text)]
    if not quotes or len(quotes) % 2:
        return None
    if any(
        "\\" in text[start + 1 : end] for start, end in zip(quotes[::2], quotes[1::2], strict=True)
    ):
        return None
    return re.sub(r'(?<!\\)((?:\\\\)*)"', lambda match: match[1] + r"\"", text)


def decode_escaped_fenced_code_for_display(text: str) -> str:
    """Unwrap one extra JSON string layer only when it hides a fenced code block."""
    if "\n" not in text and "\r" not in text and r"\n" in text and "```" in text:
        try:
            decoded = json.loads(f'"{text}"')
        except ValueError:
            escaped = _escape_unambiguous_bare_quotes(text)
            try:
                decoded = json.loads(f'"{escaped}"') if escaped is not None else None
            except ValueError:
                decoded = None
        if decoded is not None:
            invalid_chars = any(
                (ord(ch) < 0x20 and ch not in "\r\n\t") or 0xD800 <= ord(ch) <= 0xDFFF
                for ch in decoded
            )
            if not invalid_chars and _has_closed_code_fence(decoded):
                return decoded
    return decode_escaped_unicode_for_display(text)


__all__ = [
    "decode_escaped_fenced_code_for_display",
    "decode_escaped_unicode_for_display",
    "inline_formatting_markers",
]

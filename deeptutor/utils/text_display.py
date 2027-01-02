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


def _backtick_run(text: str, index: int) -> int:
    end = index + 1
    while end < len(text) and text[end] == "`":
        end += 1
    return end - index


def _inline_code_spans(
    text: str, occupied: list[tuple[int, int]]
) -> list[tuple[int, int, int, int]]:
    """Pair each backtick run with a later run of the same length.

    A shorter run inside the span stays literal, so ``foo ` bar`` keeps the
    single tick. An unmatched opener is ordinary text.
    """
    spans: list[tuple[int, int, int, int]] = []
    index = 0
    length = len(text)
    while index < length:
        if text[index] != "`":
            index += 1
            continue
        if index > 0 and text[index - 1] == "\\":
            index += _backtick_run(text, index)
            continue
        opener = _backtick_run(text, index)
        if any(start <= index < stop for start, stop in occupied):
            index += opener
            continue
        cursor = index + opener
        closer = -1
        while cursor < length:
            if text[cursor] != "`":
                cursor += 1
                continue
            run = _backtick_run(text, cursor)
            if run == opener:
                closer = cursor
                break
            cursor += run
        if closer < 0:
            index += opener
            continue
        end = closer + opener
        if any(start < end and index < stop for start, stop in occupied):
            index += opener
            continue
        spans.append((index, end, opener, opener))
        index = end
    return spans


def _complete_code_spans(text: str) -> list[tuple[int, int, int, int]]:
    """Return ``(start, end, opening backticks, closing backticks)``."""
    spans: list[tuple[int, int, int, int]] = []
    for match in _FENCE.finditer(text):
        raw = match.group(0)
        open_len = len(raw) - len(raw.lstrip("`"))
        close_len = len(raw) - len(raw.rstrip("`"))
        spans.append((match.start(), match.end(), open_len, close_len))
    occupied = [(start, end) for start, end, _, _ in spans]
    spans.extend(_inline_code_spans(text, occupied))
    spans.sort()
    return spans


def _operator_prefix(text: str, start: int, end: int, open_len: int, close_len: int) -> str:
    """Last letter of a code body, so ``n**2`` stays an operator after the span."""
    body = text[start + open_len : end - close_len]
    tail = body[-1:] if body else ""
    if len(tail) == 1 and tail.isascii() and tail.isalnum():
        return tail
    return ""


def _is_fence_span(text: str, start: int, end: int, open_len: int) -> bool:
    return open_len >= 3 and text.startswith("```", start) and "\n" in text[start:end]


def _mark_patterns(
    text: str,
    gap_start: int,
    gap_end: int,
    prefix: str,
    markers: dict[int, int],
    patterns: tuple[re.Pattern[str], ...],
) -> None:
    if gap_start >= gap_end or not patterns:
        return
    segment = f"{prefix}{text[gap_start:gap_end]}"
    shift = len(prefix)
    for pattern in patterns:
        for match in pattern.finditer(segment):
            for rel_start, rel_end in match.regs[1:]:
                if rel_start < shift or rel_start < 0:
                    continue
                markers[gap_start + rel_start - shift] = gap_start + rel_end - shift


def _bridge_inline_code(
    text: str,
    seg_start: int,
    seg_end: int,
    inline_spans: list[tuple[int, int, int, int]],
) -> tuple[str, list[int | None]]:
    """Replace inline spans so a bold wrapper can see both of its delimiters.

    Inserted characters map to ``None`` and never become markers. The character
    after a span is the body's last letter when that keeps ``n**2`` an operator.
    """
    chars: list[str] = []
    mapping: list[int | None] = []
    cursor = seg_start
    sequence = 0
    for span_start, span_end, open_len, close_len in inline_spans:
        for index in range(cursor, span_start):
            chars.append(text[index])
            mapping.append(index)
        token = f"\ue000{sequence}\ue000"
        sequence += 1
        chars.extend(token)
        mapping.extend([None] * len(token))
        prefix = _operator_prefix(text, span_start, span_end, open_len, close_len)
        if prefix:
            chars.append("\ue001")
            chars.append(prefix)
            mapping.extend((None, None))
        cursor = span_end
    for index in range(cursor, seg_end):
        chars.append(text[index])
        mapping.append(index)
    return "".join(chars), mapping


def _mark_bridged_emphasis(
    prefix: str,
    masked: str,
    mapping: list[int | None],
    markers: dict[int, int],
) -> None:
    segment = f"{prefix}{masked}"
    shift = len(prefix)
    for match in _FORMATTING_WRAPPERS[0].finditer(segment):
        for rel_start, rel_end in match.regs[1:]:
            if rel_start < shift or rel_start < 0:
                continue
            original: list[int] = []
            for pos in range(rel_start, rel_end):
                mapped = mapping[pos - shift]
                if mapped is None:
                    original = []
                    break
                original.append(mapped)
            if not original:
                continue
            markers[original[0]] = original[-1] + 1


def inline_formatting_markers(text: str) -> dict[int, int]:
    """Map inline wrapper starts to end offsets while keeping wrapped text.

    Complete code spans come out first. A ``**`` inside a span stays literal,
    and a letter glued on after one still counts, so ``n**2`` stays an operator.
    ``use `**a` and `b**` here`` keeps both operators. A real bold wrapper may
    contain an inline span, so ``**bold `code` text**`` marks the outer
    delimiters. Math delimiters inside an inline span still come off.
    Emphasis does not pair across a fence.
    """
    markers: dict[int, int] = {}
    spans = _complete_code_spans(text)
    for start, end, open_len, close_len in spans:
        if open_len:
            markers[start] = start + open_len
        close_at = end - close_len
        if close_len and close_at != start:
            markers[close_at] = end

    fences = [span for span in spans if _is_fence_span(text, *span[:3])]
    fence_keys = {(span[0], span[1]) for span in fences}
    inlines = [span for span in spans if (span[0], span[1]) not in fence_keys]
    others = _FORMATTING_WRAPPERS[1:]
    cursor = 0
    prefix = ""
    for fence_start, fence_end, open_len, close_len in (*fences, (len(text), len(text), 0, 0)):
        local = [span for span in inlines if cursor <= span[0] and span[1] <= fence_start]
        if local:
            masked, mapping = _bridge_inline_code(text, cursor, fence_start, local)
            _mark_bridged_emphasis(prefix, masked, mapping, markers)
            gap_cursor = cursor
            gap_prefix = prefix
            for span_start, span_end, span_open, span_close in local:
                _mark_patterns(text, gap_cursor, span_start, gap_prefix, markers, others)
                # Math wrappers inside the code body still come off, so a
                # quote can read `$loss$` as `loss`. Emphasis inside the body
                # stays, so `2**3` is not treated as bold.
                _mark_patterns(
                    text,
                    span_start + span_open,
                    span_end - span_close,
                    "",
                    markers,
                    others,
                )
                gap_prefix = _operator_prefix(text, span_start, span_end, span_open, span_close)
                gap_cursor = span_end
            _mark_patterns(text, gap_cursor, fence_start, gap_prefix, markers, others)
        else:
            _mark_patterns(text, cursor, fence_start, prefix, markers, _FORMATTING_WRAPPERS)
        if fence_start >= len(text):
            break
        prefix = _operator_prefix(text, fence_start, fence_end, open_len, close_len)
        cursor = fence_end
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

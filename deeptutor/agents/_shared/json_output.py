"""Parsing helpers shared by agents that consume structured model output."""

from __future__ import annotations

import json
import re
from typing import Any, NamedTuple

_QUOTED_LABEL_RE = re.compile(r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')\s*[,}]""")
_BARE_OR_NUMBER_KEY_RE = re.compile(r"(?:[^\W\d][\w-]*|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*:")


class _BraceGroup(NamedTuple):
    end: int | None
    first_nested_end: int | None


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract the first usable JSON object from raw model output."""
    raw = (text or "").strip()
    if not raw:
        return {}

    # Only strip complete leading reasoning blocks; tags inside JSON strings
    # are payload data. Never fall back to JSON drafts from stripped reasoning.
    while match := re.match(r"<think\b[^>]*>.*?</think>\s*", raw, re.DOTALL | re.IGNORECASE):
        raw = raw[match.end() :]
    if re.match(r"<think\b[^>]*>", raw, re.IGNORECASE):
        raise json.JSONDecodeError("No JSON object found: unfinished reasoning block", raw, 0)

    # Preserve a complete object before looking for fenced examples in its
    # string values, including after a reasoning prelude has been removed.
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)\s*```", raw)
    for candidate in [*fenced, raw]:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            parsed = _decode_first_json_object(candidate)
            if parsed is not None:
                return parsed

    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        snippet = raw[start : end + 1]
        try:
            return json.loads(snippet)
        except json.JSONDecodeError:
            parsed = _decode_first_json_object(snippet)
            if parsed is not None:
                return parsed

    raise json.JSONDecodeError("No JSON object found", raw, 0)


def _decode_first_json_object(text: str) -> dict[str, Any] | None:
    decoder = json.JSONDecoder()
    stripped = (text or "").lstrip()
    if not stripped:
        return None

    pos = 0
    while (start := stripped.find("{", pos)) != -1:
        if start > 0 and stripped[start - 1] == "\\":
            pos = start + 1
            continue

        content_start = start + 1
        while content_start < len(stripped) and stripped[content_start].isspace():
            content_start += 1
        quote_started = content_start < len(stripped) and stripped[content_start] in "\"'"
        quoted_label = _QUOTED_LABEL_RE.match(stripped, content_start) is not None
        bare_or_number_key = _BARE_OR_NUMBER_KEY_RE.match(stripped, content_start) is not None

        try:
            parsed, _end = decoder.raw_decode(stripped[start:])
        except json.JSONDecodeError:
            if quote_started and not quoted_label:
                return None
            if bare_or_number_key and start == 0:
                return None
            group = _after_brace_group(stripped, start)
            # The brace group is prose, not JSON: anything object-shaped
            # nested inside it is an example, not the answer, so resume
            # after its matching brace instead of inside it.
            if group.end is not None:
                pos = group.end
            elif group.first_nested_end is not None:
                pos = group.first_nested_end
            else:
                return None
            continue
        if isinstance(parsed, dict):
            return parsed
        pos = start + 1
    return None


def _after_brace_group(text: str, start: int) -> _BraceGroup:
    """Describe the prose brace group beginning at ``start``."""
    decoder = json.JSONDecoder()
    depth = 1
    first_nested_end = None
    index = start + 1
    while index < len(text):
        char = text[index]
        if char in "{}" and index > 0 and text[index - 1] == "\\":
            index += 1
            continue
        if char == "{":
            try:
                _parsed, nested_end = decoder.raw_decode(text[index:])
            except json.JSONDecodeError:
                pass
            else:
                nested_end += index
                if depth == 1 and first_nested_end is None:
                    first_nested_end = nested_end
                index = nested_end
                continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 1 and first_nested_end is None:
                first_nested_end = index + 1
            if depth == 0:
                return _BraceGroup(index + 1, first_nested_end)
        index += 1
    return _BraceGroup(None, first_nested_end)


__all__ = ["extract_json_object"]

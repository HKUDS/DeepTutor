"""Parsing helpers shared by agents that consume structured model output."""

from __future__ import annotations

import json
import re
from typing import Any

_OBJECT_LIKE_CONTENT_RE = re.compile(r"(?:[^\W\d][\w-]*|\d+)\s*:")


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

    try:
        parsed, _end = decoder.raw_decode(stripped, 0)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    position = 0
    while (start := stripped.find("{", position)) != -1:
        content_start = start + 1
        while content_start < len(stripped) and stripped[content_start].isspace():
            content_start += 1
        object_like = content_start < len(stripped) and (
            stripped[content_start] in "\"'"
            or _OBJECT_LIKE_CONTENT_RE.match(stripped, content_start) is not None
        )

        try:
            parsed, _end = decoder.raw_decode(stripped, start)
        except json.JSONDecodeError:
            if object_like:
                return None
            group_end = _brace_group_end(stripped, start)
            position = start + 1 if group_end is None else group_end
        else:
            if isinstance(parsed, dict):
                return parsed
            position = start + 1
    return None


def _brace_group_end(text: str, start: int) -> int | None:
    """Return the offset after a balanced brace group, or None if unclosed."""
    depth = 0
    index = start

    while index < len(text):
        char = text[index]
        if char == "{":
            if index > start:
                try:
                    _parsed, decoded_end = json.JSONDecoder().raw_decode(text, index)
                except json.JSONDecodeError:
                    pass
                else:
                    index = decoded_end
                    continue
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1

    return None


__all__ = ["extract_json_object"]

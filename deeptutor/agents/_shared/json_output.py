"""Parsing helpers shared by agents that consume structured model output."""

from __future__ import annotations

import json
import re
from typing import Any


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

    # Scan every "{" so brace groups in leading prose (LaTeX, set notation,
    # e.g. ``f(x)={x+1}. Result: {"value": 3}``) do not hide the real
    # object. A group whose first non-space character is not a quote cannot
    # be a JSON object, so skip it. A quote-led group is an intended JSON
    # object: if it fails to decode (broken or truncated), stop instead of
    # falling back to a later object.
    index = stripped.find("{")
    while index != -1:
        try:
            parsed, _end = decoder.raw_decode(stripped[index:])
        except json.JSONDecodeError:
            rest = stripped[index + 1 :].lstrip()
            if rest.startswith('"'):
                return None
            index = stripped.find("{", index + 1)
            continue
        if isinstance(parsed, dict):
            return parsed
        index = stripped.find("{", index + 1)
    return None


__all__ = ["extract_json_object"]

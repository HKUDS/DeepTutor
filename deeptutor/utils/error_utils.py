#!/usr/bin/env python
"""
Error Utilities - Error formatting and handling utilities
"""

import ast
from collections.abc import Iterator, Mapping
import json
from typing import Any, Optional

# Upper bound on how much of an error message the text fallback inspects, so
# formatting a huge malformed message stays cheap.
_MAX_SCAN_CHARS = 64 * 1024


def _iter_brace_blocks(message: str) -> Iterator[str]:
    """Yield each top-level brace-balanced block of *message* in one pass.

    Quotes are only tracked inside a block, so apostrophes in surrounding
    prose do not hide the body. Each character is visited once and the
    yielded blocks never overlap, so the total work stays linear.
    """
    depth = 0
    start = 0
    quote: Optional[str] = None
    escape_next = False

    for idx, char in enumerate(message[:_MAX_SCAN_CHARS]):
        if depth == 0:
            if char == "{":
                depth = 1
                start = idx
                quote = None
                escape_next = False
            continue

        if escape_next:
            escape_next = False
            continue

        if char == "\\":
            escape_next = True
            continue

        # Python SDKs (e.g. openai) render the error body as a dict repr with
        # single-quoted strings, so track both quote styles.
        if char in "\"'" and (quote is None or quote == char):
            quote = None if quote else char
            continue

        if quote is None:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    yield message[start : idx + 1]


def _parse_error_payload(block: str) -> Any:
    """Parse a JSON object, or the Python dict repr that SDK errors use."""
    try:
        return json.loads(block)
    except (ValueError, MemoryError, RecursionError):
        # json also fails on deep nesting and on integers past Python's digit limit
        pass
    try:
        return ast.literal_eval(block)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def _format_error_info(error_info: Any) -> Optional[str]:
    """Render the message, type and code of an API error object."""
    if not isinstance(error_info, Mapping):
        return None
    parts = []
    if "message" in error_info:
        parts.append(f"Message: {error_info['message']}")
    if "type" in error_info:
        parts.append(f"Type: {error_info['type']}")
    if "code" in error_info:
        parts.append(f"Code: {error_info['code']}")
    return " | ".join(parts) if parts else None


def _format_structured_body(body: Any) -> Optional[str]:
    """Format the parsed body that SDK exceptions expose as ``exc.body``.

    Some SDKs keep the whole response (``{"error": {...}}``), others only
    the inner error object (``{"message": ..., "type": ...}``).
    """
    if not isinstance(body, Mapping):
        return None
    error_info = body.get("error")
    if isinstance(error_info, Mapping):
        return _format_error_info(error_info)
    return _format_error_info(body)


def format_exception_message(exc: Exception) -> str:
    """
    Format exception message for better readability

    Args:
        exc: The exception to format

    Returns:
        Formatted error message
    """
    # Prefer the structured body that API SDK exceptions already carry.
    formatted = _format_structured_body(getattr(exc, "body", None))
    if formatted:
        return formatted

    message = str(exc)

    # Fall back to the error body embedded in the message text (common in API
    # errors). A block may belong to prose such as "{model}", so try each
    # top-level block in turn.
    for block in _iter_brace_blocks(message):
        error_data = _parse_error_payload(block)
        if isinstance(error_data, Mapping) and "error" in error_data:
            formatted = _format_error_info(error_data["error"])
            if formatted:
                return formatted

    # Return original message if parsing fails
    return message

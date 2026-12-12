#!/usr/bin/env python
"""
Error Utilities - Error formatting and handling utilities
"""

import ast
import json
from typing import Any, Optional


def _find_json_block(message: str, start: int = 0) -> Optional[str]:
    """Extract a brace-balanced block from *message*, beginning at the first
    ``{`` at or after *start*."""
    start_idx = message.find("{", start)
    if start_idx == -1:
        return None

    brace_count = 0
    quote: Optional[str] = None
    escape_next = False

    for char_idx in range(start_idx, len(message)):
        char = message[char_idx]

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
                brace_count += 1
            elif char == "}":
                brace_count -= 1
                if brace_count == 0:
                    return message[start_idx : char_idx + 1]

    return None


def _parse_error_payload(block: str) -> Any:
    """Parse a JSON object, or the Python dict repr that SDK errors use."""
    try:
        return json.loads(block)
    except json.JSONDecodeError:
        pass
    try:
        return ast.literal_eval(block)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None


def format_exception_message(exc: Exception) -> str:
    """
    Format exception message for better readability

    Args:
        exc: The exception to format

    Returns:
        Formatted error message
    """
    message = str(exc)

    # Try to parse JSON error messages (common in API errors). The first brace
    # may belong to prose such as "{model}", so try each candidate block.
    brace = message.find("{")
    while brace != -1:
        potential_json = _find_json_block(message, brace)
        brace = message.find("{", brace + 1)
        if potential_json is None:
            continue
        error_data = _parse_error_payload(potential_json)

        # Standard extraction logic
        if isinstance(error_data, dict) and "error" in error_data:
            error_info = error_data["error"]
            if isinstance(error_info, dict):
                parts = []
                if "message" in error_info:
                    parts.append(f"Message: {error_info['message']}")
                if "type" in error_info:
                    parts.append(f"Type: {error_info['type']}")
                if "code" in error_info:
                    parts.append(f"Code: {error_info['code']}")
                if parts:
                    return " | ".join(parts)

    # Return original message if parsing fails
    return message

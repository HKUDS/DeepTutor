"""Conservative objective grading; prose and qualitative work uses self-assessment."""

from __future__ import annotations

import json
import re

from deeptutor.learning.grading import numeric_equivalent


def _true_false(value: object) -> bool | None:
    text = str(value).strip().casefold()
    if text in {"true", "t", "对", "正确", "yes", "y", "1"}:
        return True
    if text in {"false", "f", "错", "错误", "no", "n", "0"}:
        return False
    return None


def check_answer(entry: dict, answer: str) -> bool | None:
    kind = entry.get("question_type", "")
    options = entry.get("options") or json.loads(entry.get("options_json") or "{}")
    if kind in {"concept", "true_false"} and not options:
        expected_bool = _true_false(entry.get("correct_answer"))
        if expected_bool is None:
            return None
        return _true_false(answer) is expected_bool
    expected = str(entry.get("correct_answer") or "").strip()
    if not options and kind in {"fill_blank", "fill_in_blank", "short_answer"}:
        numeric = numeric_equivalent(answer, expected)
        # Only an unambiguous numeric pair is objective; text stays self-assessed.
        return numeric.correct if numeric.comparable and not numeric.ambiguous else None
    if (
        not options
        or not expected
        or kind in {"qualitative", "short_answer", "essay", "free_response"}
    ):
        return None

    def folded(text: str) -> str:
        return " ".join(text.strip().upper().split())

    def keys(value: str) -> set[str]:
        if kind in {"multi_choice", "multiple_select"}:
            # A key list ("A,C" / "C,A" / "CA") is graded as a key set
            # before any option-text matching, so an option whose text
            # happens to read "A,C" cannot hijack the expected answer.
            parts = {
                part.strip().upper() for part in re.split(r"[,;，、；\s]+", value) if part.strip()
            }
            if parts and parts <= options.keys():
                return parts
            compact = value.strip().upper()
            if len(compact) > 1 and set(compact) <= options.keys():
                return set(compact)
        if folded(value) in {folded(key) for key in options}:
            return {key for key in options if folded(key) == folded(value)}
        for key, text in options.items():
            if folded(value) in {
                folded(key),
                folded(text),
                folded(f"{key}. {text}"),
                folded(f"{key}) {text}"),
            }:
                return {key}
        parts = {part.strip().upper() for part in re.split(r"[,;，；\s]+", value) if part.strip()}
        if (
            kind in {"multi_choice", "multiple_select"}
            and len(parts) == 1
            and not parts <= options.keys()
        ):
            parts = set(value.strip().upper())
        return parts

    expected_keys, actual_keys = keys(expected), keys(answer)
    if not expected_keys or not expected_keys <= options.keys():
        return None  # A malformed legacy answer key must never invent a grade.
    return bool(actual_keys) and actual_keys == expected_keys

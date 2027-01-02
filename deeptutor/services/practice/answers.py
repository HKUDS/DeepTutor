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

    multi = kind in {"multi_choice", "multiple_select"}
    labels = {key.upper(): key for key in options}
    if len(labels) != len(options):
        return None

    def keys(value: str) -> set[str] | None:
        # Practice submits keys. Resolve them globally before inspecting any
        # option body: in {"B": "C", "C": "O"}, clicking C always means O.
        value = " ".join(value.split())
        label = value.upper()
        if label in labels:
            return {labels[label]}
        if multi:
            parts = [part for part in re.split(r"[,;，、；\s]+", label) if part]
            if parts and all(part in labels for part in parts):
                return {labels[part] for part in parts}
            if len(label) > 1 and len(set(label)) == len(label) and set(label) <= labels.keys():
                return {labels[part] for part in label}

        # Legacy rows may contain a body or a labelled answer. Prefer the
        # original spelling and never choose between duplicates by row order.
        matches: set[str] = set()
        folded: set[str] = set()
        for key, text in options.items():
            body = " ".join(text.split())
            forms = (body, f"{key}. {body}", f"{key}) {body}")
            if value in forms:
                matches.add(key)
            if any(label == form.upper() for form in forms):
                folded.add(key)
        candidates = matches or folded
        return candidates if len(candidates) <= 1 else None

    expected_keys, actual_keys = keys(expected), keys(answer)
    if not expected_keys or actual_keys is None:
        return None  # An ambiguous legacy answer must never invent a grade.
    return actual_keys == expected_keys

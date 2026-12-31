"""Choice resolution for Question Bank authoring and review."""

import json
import re

from deeptutor.core.assessment import ASSESSMENT_SOURCES, QUESTION_ORIGIN_TYPES

from . import answers

MULTI_TYPES = {"multi_choice", "multiple_select"}
CHOICE_TYPES = MULTI_TYPES | {
    "choice",
    "single_choice",
    "multiple_choice",
    "mcq",
    "concept",
    "true_false",
}


def _fold(value: str) -> str:
    return " ".join(value.upper().split())


def multi_select_labels(value: str, labels: dict[str, str]) -> set[str]:
    """Resolve a complete sequence against unambiguous labels."""
    parts = re.split(r"[,;，；\s]+", _fold(value))
    if len(parts) == 1:
        parts = list(parts[0])
    if 1 < len(parts) <= len(labels) and all(part in labels for part in parts):
        return {labels[part] for part in parts}
    return set()


def _choice_keys(
    value: str, options: dict[str, str], *, explicit_multi: bool, allow_multiple: bool
) -> set[str]:
    needle = _fold(value)
    if not needle:
        return set()
    choices = [(key, _fold(key), _fold(text)) for key, text in options.items()]
    direct = {key for key, label, _ in choices if needle == label}
    if direct:
        return direct if len(direct) == 1 else set()
    labels = {
        label: key
        for key, label, _ in choices
        if sum(other == label for _, other, _ in choices) == 1
    }
    if explicit_multi:
        sequence = multi_select_labels(needle, labels)
        if sequence:
            return sequence
    combined = {
        key
        for key, label, body in choices
        if body and needle in {f"{label}. {body}", f"{label}) {body}"}
    }
    if combined:
        return combined if len(combined) == 1 else set()
    texts = {key for key, _, body in choices if needle == body}
    if texts:
        return texts if len(texts) == 1 else set()
    return multi_select_labels(needle, labels) if allow_multiple else set()


def check_bank_answer(entry: dict, answer: str) -> bool | None:
    """Use bank choice semantics for visible notebook choices, and the usual grader otherwise."""
    kind = entry.get("question_type")
    options = entry.get("options") or json.loads(entry.get("options_json") or "{}")
    if (
        not options
        or kind not in CHOICE_TYPES
        or entry.get("origin_type") not in QUESTION_ORIGIN_TYPES
        or entry.get("source") not in ASSESSMENT_SOURCES
    ):
        return answers.check_answer(entry, answer)
    explicit_multi = kind in MULTI_TYPES
    expected = _choice_keys(
        entry.get("correct_answer") or "",
        options,
        explicit_multi=explicit_multi,
        allow_multiple=True,
    )
    if not expected:
        return None
    actual = _choice_keys(
        answer,
        options,
        explicit_multi=explicit_multi,
        allow_multiple=explicit_multi or len(expected) > 1,
    )
    return actual == expected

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
    parts = re.split(r"[,;，、；\s]+", _fold(value))
    if len(parts) == 1:
        parts = list(parts[0])
    if 1 < len(parts) == len(set(parts)) <= len(labels) and all(part in labels for part in parts):
        return {labels[part] for part in parts}
    return set()


def _choice_keys(
    value: str,
    options: dict[str, str],
    *,
    explicit_multi: bool,
    allow_multiple: bool,
    submitted: bool = False,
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
    # The live UI serializes selected labels with commas, even for inferred multi-select.
    if submitted and allow_multiple and "," in needle:
        selected = [part.strip() for part in needle.split(",")]
        if all(label in labels for label in selected):
            return {labels[label] for label in selected}
    if explicit_multi:
        sequence = multi_select_labels(needle, labels)
        if sequence:
            return sequence
    texts = {key for key, _, body in choices if needle == body}
    prefixed = re.fullmatch(r"(?:\(([A-Z])\)|([A-Z])\s*[).:\-])\s*(.*)", needle)
    if prefixed:
        label = prefixed[1] or prefixed[2]
        body = prefixed[3]
        if label in labels:
            key = labels[label]
            if (body and _fold(options[key]) == body) or (not body and not texts - {key}):
                return {key}
    if texts:
        return texts if len(texts) == 1 else set()
    sequence = multi_select_labels(needle, labels) if allow_multiple else set()
    return sequence if len(sequence) > 1 else set()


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
        submitted=True,
    )
    return actual == expected

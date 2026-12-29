"""The quiz settings form promises the limits this contract enforces."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from deeptutor.runtime.request_contracts import validate_capability_config

_QUIZ_TYPES_TS = Path(__file__).resolve().parents[2] / "web" / "lib" / "quiz-types.ts"


def _web_limit(name: str) -> int:
    match = re.search(rf"export const {name} = (\d+);", _QUIZ_TYPES_TS.read_text("utf-8"))
    assert match, f"{name} is missing from {_QUIZ_TYPES_TS}"
    return int(match.group(1))


@pytest.mark.parametrize(
    ("field", "web_name"),
    [("num_questions", "QUIZ_COUNT_MAX"), ("max_questions", "QUIZ_PAPER_QUESTIONS_MAX")],
)
def test_web_limits_match_the_request_contract(field: str, web_name: str) -> None:
    limit = _web_limit(web_name)
    for accepted in (1, limit):
        assert validate_capability_config("deep_question", {field: accepted})[field] == accepted
    for refused in (0, limit + 1):
        with pytest.raises(ValueError, match=field):
            validate_capability_config("deep_question", {field: refused})

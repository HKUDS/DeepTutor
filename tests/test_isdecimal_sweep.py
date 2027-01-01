"""Superscript digits pass str.isdigit() but int() rejects them (#3777).

Numeric parsers that guard int() with isdigit() crash on inputs like "²"
instead of treating them as non-numeric. These cover the remaining sites
after the CLI fix in #3792.
"""

import pytest

from deeptutor.reading.references import _positive_integer
from deeptutor.services.calendar.recurrence import parse_rule
from deeptutor.services.fetch.providers.deepseek import _declared_content_length
from deeptutor.services.rag.pipelines.llamaindex.exercise_lookup import _number
from deeptutor.services.session._turn_runtime_shared import (
    _coerce_leaf_message_id,
    _coerce_quoted_message_id,
)


def test_superscript_digit_is_not_a_message_id():
    assert _coerce_leaf_message_id("²") is None
    assert _coerce_leaf_message_id("12") == 12
    # Opaque quoted ids survive; a superscript token is not a rowid.
    assert _coerce_quoted_message_id("²") == "²"


def test_superscript_digit_is_not_a_positive_integer():
    assert _positive_integer("²") is None
    assert _positive_integer("3") == 3


def test_superscript_content_length_is_unusable_not_a_crash():
    assert _declared_content_length({"content-length": "²"}) is None
    assert _declared_content_length({"content-length": "42"}) == 42


def test_superscript_exercise_number_falls_through():
    assert _number("²") == 0
    assert _number("2") == 2


@pytest.mark.parametrize("rule", ["FREQ=DAILY;INTERVAL=²", "FREQ=DAILY;COUNT=²"])
def test_superscript_recurrence_counts_are_validation_errors(rule):
    with pytest.raises(ValueError, match="must be between"):
        parse_rule(rule)

"""A duration written as a compound adjective ("a 30-second video") is a target."""

import pytest

from deeptutor.agents.math_animator.duration_utils import parse_target_duration_seconds


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Make a 30-second video about derivatives", 30.0),
        ("a 2-minute animation", 120.0),
        ("a 1.5-min clip", 90.0),
        ("a 45-sec intro", 45.0),
        ("a 2-minute 30-second video", 150.0),
        ("a 30\u2011second video", 30.0),
        ("a 10-15-second clip", 15.0),
    ],
)
def test_hyphenated_unit_is_read(text: str, expected: float) -> None:
    assert parse_target_duration_seconds(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "A ball falls from a 10-m tower",
        "Draw the 1-s orbital",
        "a 3-minimum spanning tree example",
        "a 5-sided polygon",
        "a 2-secant construction",
    ],
)
def test_hyphen_before_another_word_is_not_a_duration(text: str) -> None:
    assert parse_target_duration_seconds(text) is None

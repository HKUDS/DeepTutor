"""A named command used as a bare exponent or subscript is read as one word.

``x^\\pi`` used to become ``x^ pi `` before the scripts were verbalized, and the
script reader then took a single character, so it was spoken "x to the p i".
"""

import pytest

from deeptutor.services.voice.speech_text import verbalize_latex_for_speech


def _spoken(text: str) -> str:
    return " ".join(verbalize_latex_for_speech(text).split())


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"$x^\pi$", "x to the pi"),
        (r"$x_\alpha$", "x sub alpha"),
        (r"$e^\lambda t$", "e to the lambda t"),
        (r"$x^\infty$", "x to the infinity"),
        (r"$a^\theta$", "a to the theta"),
        (r"$x^ \beta$", "x to the beta"),
    ],
)
def test_unbraced_command_script_is_read_as_one_word(latex: str, expected: str) -> None:
    assert _spoken(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"$x^{\pi}$", "x to the pi"),
        (r"$90^\circ$", "90 degrees"),
        (r"$A^\top$", "A transpose"),
    ],
)
def test_braced_and_special_scripts_are_unchanged(latex: str, expected: str) -> None:
    assert _spoken(latex) == expected

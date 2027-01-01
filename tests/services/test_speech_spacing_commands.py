r"""TeX spacing commands (``\,`` ``\;`` ``\:`` ``\>`` ``\!``) are gaps, not punctuation."""

import pytest

from deeptutor.services.voice.speech_text import verbalize_latex_for_speech


def _spoken(text: str) -> str:
    return " ".join(verbalize_latex_for_speech(text).split())


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"$\int_0^1 f(x)\,dx$", "integral from 0 to 1 f(x) dx"),
        (r"$P(A)\;=\;0.5$", "P(A) = 0.5"),
        (r"$f\!(x)$", "f (x)"),
        (r"$x\;\text{if}\;y$", "x if y"),
        (r"$x\:\text{if}\:y$", "x if y"),
        (r"$x\>\text{if}\>y$", "x if y"),
        (r"$5\,\text{kg}$", "5 kg"),
        (r"$a\,10$", "a 10"),
    ],
)
def test_spacing_commands_are_read_as_a_gap(latex: str, expected: str) -> None:
    assert _spoken(latex) == expected


def test_thin_space_between_digits_still_groups_thousands() -> None:
    assert _spoken(r"$1\,000\,000$") == "1,000,000"


def test_escaped_delimiters_are_still_read() -> None:
    assert _spoken(r"$\|x\|$") == "|x|"

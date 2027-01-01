"""Long arrows, ``\\mapsto`` and ``\\setminus`` must be spoken, not dropped.

A command missing from the operator table is removed without a trace, so
``x=2 \\Longrightarrow y=3`` used to be read "x = 2 y = 3".
"""

import pytest

from deeptutor.services.voice.speech_text import verbalize_latex_for_speech


def _spoken(text: str, language: str | None = None) -> str:
    return " ".join(verbalize_latex_for_speech(text, language=language).split())


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"$x=2 \Longrightarrow y=3$", "x = 2 implies y = 3"),
        (r"$p \Longleftarrow q$", "p implied by q"),
        (r"$p \impliedby q$", "p implied by q"),
        (r"$p \Longleftrightarrow q$", "p if and only if q"),
        (r"$p \longleftrightarrow q$", "p if and only if q"),
        (r"$a \longleftarrow b$", "a from b"),
        (r"$x \mapsto x^2$", "x maps to x squared"),
        (r"$x \longmapsto x^2$", "x maps to x squared"),
        (r"$A \setminus B$", "A set minus B"),
        (r"$A \smallsetminus B$", "A set minus B"),
    ],
)
def test_operator_is_spoken(latex: str, expected: str) -> None:
    assert _spoken(latex) == expected


def test_operator_is_spoken_in_chinese() -> None:
    assert _spoken(r"$x=2 \Longrightarrow y=3$", "zh") == "x等于2 implies y等于3"


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"$x \to 0$", "x to 0"),
        (r"$A^\top$", "A transpose"),
        (r"$a \rightarrow b$", "a to b"),
        (r"$a \longrightarrow b$", "a to b"),
        (r"$p \Rightarrow q$", "p implies q"),
        (r"$p \implies q$", "p implies q"),
        (r"$p \iff q$", "p if and only if q"),
    ],
)
def test_similar_commands_are_unchanged(latex: str, expected: str) -> None:
    assert _spoken(latex) == expected

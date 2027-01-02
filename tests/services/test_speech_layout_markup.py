"""TeX layout markup is not read aloud: only the math between it is."""

from __future__ import annotations

import pytest

from deeptutor.services.voice.speech_text import verbalize_latex_for_speech


def _say(text: str, language: str | None = None) -> str:
    return " ".join(verbalize_latex_for_speech(text, language=language).split())


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        (r"$$\begin{aligned} a &= b \\ c &= d \end{aligned}$$", "a = b , c = d"),
        (r"$f = \begin{cases}1 & x = 0\\0 & x = 1\end{cases}$", "f = 1 x = 0, 0 x = 1"),
        (r"\[\begin{pmatrix}1 & 2\end{pmatrix}\]", "1 2"),
        (r"$$\begin{array}{c|c}1 & 2\end{array}$$", "1 2"),
        (r"$$\begin{array}[t]{@{}cc}1 & 2\end{array}$$", "1 2"),
        (r"\begin{array}{cc}1 & 2\end{array}", "1 2"),
        (r"\begin{align}a &= b\end{align}", "a = b"),
    ],
)
def test_environment_markers_are_silent(text: str, spoken: str) -> None:
    assert _say(text) == spoken


@pytest.mark.parametrize(
    "text",
    [
        r"\begin{equation}E = m\label{eq:energy}\end{equation}",
        r"$$E = m \tag{1}$$",
        r"$$E = m \tag*{(a)}$$",
        r"$$E = \hspace{1cm}m$$",
        r"$$E = m\phantom{x^{2}}$$",
    ],
)
def test_labels_numbers_and_spacing_are_silent(text: str) -> None:
    assert _say(text) == "E = m"


def test_environment_markers_are_silent_in_chinese() -> None:
    assert _say(r"$$\begin{cases}x + y = 3\\x - y = 1\end{cases}$$", "zh") == (
        "x 加 y 等于 3, x 减 y 等于 1"
    )

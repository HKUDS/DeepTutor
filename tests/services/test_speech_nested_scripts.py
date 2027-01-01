"""An exponent or subscript inside another one is spoken, not left as raw TeX.

``e^{-x^2}`` used to be spoken "e to the -x^2": the script reader copied the
inner text as it was, so the caret and underscore reached the voice model.
"""

import pytest

from deeptutor.services.voice.speech_text import verbalize_latex_for_speech


def _spoken(text: str, language: str | None = None) -> str:
    return " ".join(verbalize_latex_for_speech(text, language=language).split())


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"$e^{-x^2}$", "e to the -x squared"),
        (r"$x^{a_1}$", "x to the a sub 1"),
        (r"$x_{n^2}$", "x sub n squared"),
        (r"$x_{n_k}$", "x sub n sub k"),
        (r"$e^{x_1y_2}$", "e to the x sub 1 y sub 2"),
        (r"$2^{2^{n+1}}$", "2 to the 2 to the n + 1"),
        (r"$x^{y^{z^2}}$", "x to the y to the z squared"),
        (r"$x^{A^\top}$", "x to the A transpose"),
        (r"$\alpha^{\beta^{\gamma}}$", "alpha to the beta to the gamma"),
    ],
)
def test_nested_script_is_spoken(latex: str, expected: str) -> None:
    assert _spoken(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"$e^{x^2}$", "e to the x 的平方"),
        (r"$x_{n_k}$", "x 下标 n 下标 k"),
        (r"$\sqrt{e^{x^2}}$", "square root of 左括号e to the x 的平方 右括号"),
        (r"$\sqrt{x^{a_1}}$", "square root of 左括号x to the a 下标 1 右括号"),
        (r"$\binom{e^{x^2}}{2}$", "左括号e to the x 的平方 右括号 choose 2"),
        (r"$\sum_{i=1}^{e^{x^2}} i$", "sum from i 等于 1 to e to the x 的平方 i"),
    ],
)
def test_nested_script_keeps_the_chinese_wording(latex: str, expected: str) -> None:
    assert _spoken(latex, language="zh") == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        (r"$x^{-1}$", "x inverse"),
        (r"$x^{n+1}$", "x to the n + 1"),
        (r"$x_{ab}$", "x sub ab"),
        (r"$2^{___}$", "2 to the ___"),
        (r"$2^{_} = 8$", "2 to the _ = 8"),
        (r"$2^_ = 8$", "2 to the _ = 8"),
        (r"$2^{n+_}$", "2 to the n + _"),
        (r"$2^{(_)}$", "2 to the (_)"),
        (r"$W_{\text{d_model}}$", "W sub d_model"),
        (r"$W_{d_model}$", "W sub d_model"),
        (r"$x_{\text{max_len}}$", "x sub max_len"),
        (r"$x_{a\;2^{n+_}}$", "x sub a 2 to the n + _"),
        (r"$x_{i\,W^{d_model}}$", "x sub i W to the d_model"),
        (r"$X_{ab_1^\top}$", "X sub ab sub 1 transpose"),
    ],
)
def test_flat_scripts_blanks_and_names_are_unchanged(latex: str, expected: str) -> None:
    assert _spoken(latex) == expected

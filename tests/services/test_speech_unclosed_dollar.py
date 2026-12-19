"""A lone ``$`` with no closing delimiter must not turn the rest of the line into math."""

from deeptutor.services.voice.speech_text import verbalize_latex_for_speech


def _spoken(text: str) -> str:
    return " ".join(verbalize_latex_for_speech(text).split())


def test_unclosed_dollar_keeps_following_prose() -> None:
    assert _spoken("Set $HOME and edit file_name today.") == "Set HOME and edit file_name today."


def test_closed_dollar_is_still_math() -> None:
    assert _spoken("Let $x_1$ be file_name.") == "Let x sub 1 be file_name."

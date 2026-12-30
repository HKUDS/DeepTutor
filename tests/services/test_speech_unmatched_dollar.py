"""A ``$`` with no partner on its line is a price, not the start of a formula."""

import pytest

from deeptutor.services.voice.base import strip_markdown_for_speech


@pytest.mark.parametrize("math_speak", [True, False])
def test_text_after_a_price_is_read_as_prose(math_speak: bool) -> None:
    spoken = strip_markdown_for_speech(
        "The book costs $20, so open my_notes_file and read **chapter two**.",
        math_speak=math_speak,
    )
    assert spoken == "The book costs 20, so open my_notes_file and read chapter two."


def test_a_price_reads_the_same_with_and_without_a_following_line() -> None:
    line = "It costs $5. Then run_me."
    assert (
        strip_markdown_for_speech(f"{line}\nDone.") == f"{strip_markdown_for_speech(line)}\nDone."
    )


def test_commands_after_an_unmatched_dollar_are_still_spoken() -> None:
    assert strip_markdown_for_speech(r"Let $\alpha be small.") == "Let alpha be small."


def test_a_formula_that_closes_at_the_end_is_still_math() -> None:
    assert strip_markdown_for_speech("It costs 5 and $x_i$") == "It costs 5 and x sub i"


def test_a_chinese_price_does_not_turn_the_sentence_into_math() -> None:
    spoken = strip_markdown_for_speech("价格是$5，请打开 my_notes_file", language="zh")
    assert spoken == "价格是5，请打开 my_notes_file"


def test_a_formula_that_never_closes_is_left_as_written() -> None:
    # The same as on any other line: without a partner it cannot be told from a price.
    assert strip_markdown_for_speech("Let $x_i + y_j") == "Let x_i + y_j"

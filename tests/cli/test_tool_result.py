"""A trailing newline is not a hidden line in the inline tool-result preview.

Tool output usually ends with ``\\n``. ``body.split("\\n")`` counted the empty string
after it as a line, so output that exactly fit the preview printed "+1 more line" with
nothing left to expand.
"""

from deeptutor_cli._tool_result import ToolResultBuffer, truncate_for_display


def test_output_that_fits_hides_nothing_even_with_a_trailing_newline() -> None:
    body = "".join(f"line {n}\n" for n in range(10))

    visible, hidden = truncate_for_display(body, head_lines=10)

    assert hidden == 0
    assert visible.splitlines() == [f"line {n}" for n in range(10)]


def test_hidden_count_ignores_a_trailing_newline() -> None:
    body = "".join(f"line {n}\n" for n in range(12))

    assert truncate_for_display(body, head_lines=10)[1] == 2
    assert truncate_for_display(body.rstrip("\n"), head_lines=10)[1] == 2


def test_collapsed_preview_counts_lines_the_same_way() -> None:
    assert truncate_for_display("a\nb\n", head_lines=0) == ("", 2)
    assert truncate_for_display("a\nb", head_lines=0) == ("", 2)


def test_a_real_blank_last_line_still_counts() -> None:
    assert truncate_for_display("a\n\n", head_lines=0) == ("", 2)


def test_superscript_selector_does_not_raise() -> None:
    buffer = ToolResultBuffer()
    entry = buffer.remember("search", "result")
    assert buffer.get("²") is None
    assert buffer.get("1") == entry
    assert buffer.get("search") == entry

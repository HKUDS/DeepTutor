"""Tests for learner-facing unicode escape decoding (#973)."""

from __future__ import annotations

import json

from deeptutor.utils.text_display import (
    decode_escaped_fenced_code_for_display,
    decode_escaped_unicode_for_display,
    inline_formatting_markers,
)


def _strip(text: str) -> str:
    """Drop every character a marker points at, as the delivery check does."""
    chars = list(text)
    for start, end in inline_formatting_markers(text).items():
        for index in range(start, end):
            chars[index] = ""
    return "".join(chars)


def test_decodes_dense_non_ascii_runs() -> None:
    escaped = "\\u300c\\u6570\\u5236\\u8f6c\\u6362\\u300d"
    assert decode_escaped_unicode_for_display(escaped) == "「数制转换」"


def test_leaves_short_ascii_runs_alone() -> None:
    text = "A JSON string can encode A as \\u0041."
    assert decode_escaped_unicode_for_display(text) == text


def test_empty_and_plain_text_passthrough() -> None:
    assert decode_escaped_unicode_for_display("") == ""
    assert decode_escaped_unicode_for_display("hello") == "hello"


def test_joins_surrogate_pairs_into_one_character() -> None:
    # ``json.dumps`` escapes characters outside the BMP as surrogate pairs.
    escaped = "\\u597d\\u7684\\ud83d\\udc4d"
    decoded = decode_escaped_unicode_for_display(escaped)
    assert decoded == "好的👍"


def test_leaves_runs_with_unpaired_surrogates_escaped() -> None:
    text = "\\u4f60\\u597d\\ud83d"
    assert decode_escaped_unicode_for_display(text) == text


def test_decodes_only_a_complete_serialized_fence() -> None:
    prompt = '解释这段代码：\n\n````python\r\n    print("👍")\r\n````\n'
    escaped = json.dumps(prompt)[1:-1]
    assert decode_escaped_fenced_code_for_display(escaped) == prompt

    not_serialized_fences = [
        prompt,
        r"print(a\nb) and C:\new\test",
        r"```python\nprint(1)",
        r"````python\nprint(1)\n```",
        r"```python\n\d\n```",
        r"```python\n\ud800\n```",
        r"```python\n\u001b\n```",
    ]
    for text in not_serialized_fences:
        assert decode_escaped_fenced_code_for_display(text) == text


def test_decodes_closed_fences_with_bare_quotes_or_hash_in_language() -> None:
    prompt = 'What prints?\n\n```python\nprint("hello")\n```'
    assert decode_escaped_fenced_code_for_display(prompt.replace("\n", r"\n")) == prompt

    csharp = "What prints?\n```c#\nConsole.WriteLine(1);\n```"
    assert decode_escaped_fenced_code_for_display(csharp.replace("\n", r"\n")) == csharp


def test_ambiguous_escapes_inside_bare_quotes_are_not_reinterpreted() -> None:
    ambiguous = r'```python\nprint("a\nb")\n```'
    assert decode_escaped_fenced_code_for_display(ambiguous) == ambiguous


def test_delimiters_in_two_snippets_are_not_one_bold_span() -> None:
    """Each snippet's ``**`` is code, and they must not pair across the gap.

    The two snippets used to be read as a single bold span, so removing the
    markers turned ``a`` and ``b`` into the whole visible text (#3263).
    """
    assert _strip("use `**a` and `b**` here") == "use **a and b** here"


def test_delimiters_inside_one_snippet_are_code_not_emphasis() -> None:
    assert _strip("see `**bold**` in code") == "see **bold** in code"


def test_emphasis_outside_code_still_strips() -> None:
    assert _strip("this is **bold** text") == "this is bold text"


def test_emphasis_between_snippets_still_strips() -> None:
    assert _strip("use `x` **and** `y`") == "use x and y"


def test_doubled_operator_is_not_emphasis() -> None:
    assert _strip("compute 2**3 now") == "compute 2**3 now"


def test_code_span_keeps_an_operator_that_sits_beside_real_emphasis() -> None:
    assert _strip("求解 `2**3`，并说明 **幂**") == "求解 2**3，并说明 幂"


def test_operator_glued_to_a_code_span_is_not_eaten_by_later_emphasis() -> None:
    assert _strip("the power is `n`**2, and **bold**") == "the power is n**2, and bold"


def test_emphasis_does_not_pair_through_a_code_span() -> None:
    assert _strip("left **right `code` **more**") == "left **right code more"


def test_bold_wrapper_may_contain_an_inline_code_span() -> None:
    assert _strip("**bold `code` text**") == "bold code text"


def test_double_backtick_span_keeps_an_inner_backtick() -> None:
    assert _strip("``foo ` bar``") == "foo ` bar"


def test_math_delimiters_inside_inline_code_still_strip() -> None:
    assert _strip("Gradient： `$loss$`") == "Gradient： loss"
    assert _strip("求解 `2**3`") == "求解 2**3"

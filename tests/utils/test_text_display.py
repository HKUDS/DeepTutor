"""Tests for learner-facing unicode escape decoding (#973)."""

from __future__ import annotations

import json

from deeptutor.utils.text_display import (
    decode_escaped_fenced_code_for_display,
    decode_escaped_unicode_for_display,
)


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

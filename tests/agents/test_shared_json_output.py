from __future__ import annotations

import json

import pytest

from deeptutor.agents._shared.json_output import extract_json_object


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", {}),
        ('{"value": 1}', {"value": 1}),
        ('Result:\n```json\n{"value": 2}\n```', {"value": 2}),
        ('Model preface\n{"value": 3}', {"value": 3}),
        ('{"value": 4}\nTrailing explanation', {"value": 4}),
    ],
)
def test_extract_json_object(text: str, expected: dict[str, int]) -> None:
    assert extract_json_object(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        'For the set {1, 2, 3}, return {"value": 3}',
        'For the set {x | x > 0}, return {"value": 3}',
        'For the set {x : x > 0}, return {"value": 3}',
        'Piecewise $f(x)=\\left\\{ x \\right.$ Result: {"value": 3}',
        'Length {12" board} then {"value": 3}',
    ],
    ids=[
        "set-notation",
        "set-builder-notation",
        "set-builder-colon-notation",
        "unclosed-latex",
        "prose-quote",
    ],
)
def test_extract_json_object_skips_brace_prose(text: str) -> None:
    assert extract_json_object(text) == {"value": 3}


def test_extract_json_object_skips_identifier_brace_prose_before_answer() -> None:
    assert extract_json_object('Notation {value in R}. Answer: {"value": 3}') == {"value": 3}


@pytest.mark.parametrize(
    "text",
    [
        'Template {example = {"value": "{"}}. Result: {"value": 3}',
        'Template {example = {"value": 0}}. Result: {"value": 3}',
        'Template {example = {"value": "}"}}. Result: {"value": 3}',
    ],
    ids=["nested-opening-brace-string", "nested-number", "nested-closing-brace-string"],
)
def test_extract_json_object_skips_nested_json_in_brace_prose(text: str) -> None:
    assert extract_json_object(text) == {"value": 3}


@pytest.mark.parametrize(
    "text",
    [
        'Template {12" board, example = {"value": 0}}. Result: {"value": 3}',
        'Use {"left", "right"} as labels. Result: {"value": 3}',
        'For {x : 0 < x, x < 5}, return {"value": 3}',
        'Pass options like {width: 100, height: 50}. Result: {"value": 3}',
        'Let S = {n: n in {1, 2}}. Result: {"value": 3}',
        'Meeting {12:30, 13:00}. Result: {"value": 3}',
    ],
    ids=[
        "inch-mark-before-nested-example",
        "quoted-label-set",
        "set-builder-with-comma",
        "bare-key-options-in-prose",
        "nested-set-in-bare-key-prose",
        "numeric-key-times-in-prose",
    ],
)
def test_extract_json_object_reviewer_brace_prose_regressions(text: str) -> None:
    assert extract_json_object(text) == {"value": 3}


@pytest.mark.parametrize(
    "text",
    [
        'Template {example = {"value": 0}',
        'Template {example = {"value": 0}. Result: {"value": 3}',
        'Template {example = {"value": 0}, example 2 = {"value": 1}',
        'Template {example = {"value": 0}, example 2 = {"value": 1}. Result: {"value": 3}',
        '{-1: broken, nested: {"k": 1}',
        '{1.5: broken, nested: {"k": 1}',
    ],
    ids=[
        "truncated-template",
        "unclosed-template-before-answer",
        "unclosed-template-with-second-example",
        "unclosed-template-with-second-example-before-answer",
        "negative-key",
        "decimal-key",
    ],
)
def test_extract_json_object_rejects_reviewer_malformed_groups(text: str) -> None:
    with pytest.raises(json.JSONDecodeError, match="No JSON object found"):
        extract_json_object(text)


def test_extract_json_object_rejects_output_without_an_object() -> None:
    with pytest.raises(json.JSONDecodeError, match="No JSON object found"):
        extract_json_object("No structured output")


@pytest.mark.parametrize(
    "text",
    [
        'Formula f(x)={x+1}. Result: {"value": 3}',
        'We use $\\frac{1}{2}$ here.\n{"value": 3}',
        'For the set {1, 2}, return {"value": 3}',
    ],
    ids=["formula", "latex-fraction", "set-notation"],
)
def test_extract_json_object_skips_brace_prose_before_answer(text: str) -> None:
    assert extract_json_object(text) == {"value": 3}


@pytest.mark.parametrize(
    "text",
    [
        'Template {example = {"draft": 1}}. Result: {"value": 3}',
        'Template {example = {"nested": {"draft": 1}}}. Result: {"value": 3}',
    ],
    ids=["valid-json-in-prose", "valid-json-deep-in-prose"],
)
def test_extract_json_object_skips_valid_json_nested_in_brace_prose(text: str) -> None:
    assert extract_json_object(text) == {"value": 3}


@pytest.mark.parametrize(
    "reasoning",
    [
        "<think>Deriving \\frac{1}{2} and PE_{pos, 2i}.\n</think>",
        '<think>Consider {"draft": true} first.</think>',
        '<think>Draft:\n```json\n{"draft": true}\n```\n</think>',
        '<THINK>Formula {2i/d_model}</THINK>\n<think>{"draft": true}</think>\n',
    ],
    ids=["latex", "draft-object", "fenced-draft", "multiple-mixed-case-blocks"],
)
@pytest.mark.parametrize(
    "payload",
    [
        '{"value": 42}',
        '```json\n{"value": 42}\n```',
        '{"value": 42}\nTrailing explanation',
    ],
    ids=["bare", "fenced", "trailing-prose"],
)
def test_extract_json_object_ignores_leading_reasoning(reasoning: str, payload: str) -> None:
    assert extract_json_object(f" \n{reasoning}{payload}") == {"value": 42}


@pytest.mark.parametrize(
    "wrapper",
    [
        "{payload}",
        "```json\n{payload}\n```",
        "<think>Prepare the answer.</think>{payload}",
        "<think>Prepare the answer.</think>```json\n{payload}\n```",
    ],
    ids=["bare", "fenced", "after-reasoning", "fenced-after-reasoning"],
)
def test_extract_json_object_preserves_literal_think_tags(wrapper: str) -> None:
    expected = {"text": "a <think>b</think> c"}
    raw = wrapper.format(payload=json.dumps(expected))

    assert extract_json_object(raw) == expected


def test_extract_json_object_preserves_fenced_example_inside_valid_json() -> None:
    expected = {"example": "```json {} ```", "text": "<think>literal</think>"}

    assert extract_json_object(json.dumps(expected)) == expected


@pytest.mark.parametrize(
    "text",
    [
        '{value: broken, nested: {"k": 1}',
        '{ key_1 : broken, nested: {"k": 1}',
        '{名前: broken, nested: {"k": 1}',
        '{1: broken, nested: {"k": 1}',
    ],
    ids=["reviewer-example", "spaced-bare-key", "non-ascii-bare-key", "numeric-bare-key"],
)
def test_extract_json_object_rejects_malformed_bare_key_answer(text: str) -> None:
    with pytest.raises(json.JSONDecodeError, match="No JSON object found"):
        extract_json_object(text)


@pytest.mark.parametrize(
    "text",
    [
        '<think>{"draft": true}</think>',
        '<think>```json\n{"draft": true}\n```</think>Not a JSON answer',
        '<think>{"draft": true}</think>{"value": broken}',
        '{"value": broken}\nThe format should look like {"value": 1}',
        '{"value: 3} Example: {"value": 1}',
        '{"value" 3} Example: {"value": 1}',
        '{value: broken}\nThe format should look like {"value": 1}',
        '{answer: 3}. Example: {"answer": 1}',
        "{'text': '}', 'nested': {\"a\": 1}}",
        '{"a": "x"y", "b": "}", "nested": {"k": 1}}',
        '{"value": broken, "nested": {"a": 1}}',
        r'{"value": broken, "text": "\"}", "nested": {"a": 1}}',
        '{"value": broken, "nested": {"a": 1}',
        '{"code": "x", "meta": {"k": 1}, "expl',
        '<think>Still drafting {"draft": true}',
        '<THINK>Draft:\n```json\n{"draft": true}\n```',
    ],
    ids=[
        "reasoning-only",
        "non-json-answer",
        "invalid-json-answer",
        "broken-answer-before-example",
        "unterminated-quoted-key-before-example",
        "quoted-key-without-colon-before-example",
        "bare-key-answer-before-example",
        "closed-bare-key-answer-before-example",
        "python-dict-style-answer",
        "unescaped-quote-before-nested-object",
        "nested-fragment",
        "nested-fragment-after-escaped-string-brace",
        "truncated-nested-fragment",
        "truncated-after-nested-object",
        "unfinished",
        "unfinished-fenced",
    ],
)
def test_extract_json_object_does_not_fall_back_to_reasoning(text: str) -> None:
    with pytest.raises(json.JSONDecodeError, match="No JSON object found"):
        extract_json_object(text)

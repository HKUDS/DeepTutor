"""Unit tests for shared CLI helpers."""

from __future__ import annotations

import pytest

from deeptutor_cli.common import _resolve_answer, parse_json_object


def test_parse_json_object_whitespace_is_empty_dict() -> None:
    assert parse_json_object("   ") == {}


def test_parse_json_object_invalid_json_still_errors() -> None:
    with pytest.raises(ValueError, match="Invalid JSON config"):
        parse_json_object("{")


def test_superscript_answer_remains_free_text() -> None:
    assert _resolve_answer("²", ["first", "second"], False) == "²"
    assert _resolve_answer("1, ²", ["first", "second"], True) == "first, ²"

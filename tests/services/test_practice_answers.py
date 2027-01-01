"""Objective true/false checks must not fall back to qualitative self-assessment."""

import pytest

from deeptutor.services.practice.answers import check_answer


@pytest.mark.parametrize("kind", ["concept", "true_false"])
@pytest.mark.parametrize(
    ("expected", "answer", "correct"),
    [
        ("true", " TRUE ", True),
        ("false", "false", True),
        ("true", "false", False),
        ("false", "true", False),
        ("正确", "对", True),
        ("错误", "错", True),
        (False, "错误", True),
        (True, "正确", True),
        ("yes", "1", True),
        ("no", "f", True),
        ("t", "y", True),
        ("0", "n", True),
        ("false", "not true", False),
        ("true", "", False),
    ],
)
def test_true_false_without_options_has_an_objective_verdict(kind, expected, answer, correct):
    entry = {"question_type": kind, "options_json": "{}", "correct_answer": expected}
    assert check_answer(entry, answer) is correct


@pytest.mark.parametrize("expected", ["", None, "maybe", "A", []])
def test_invalid_true_false_reference_remains_ungraded(expected):
    entry = {"question_type": "concept", "options": {}, "correct_answer": expected}
    assert check_answer(entry, "true") is None


@pytest.mark.parametrize("kind", ["qualitative", "short_answer", "essay", "free_response"])
def test_qualitative_answers_keep_self_assessment(kind):
    assert check_answer({"question_type": kind, "correct_answer": "true"}, "true") is None


def test_existing_option_grading_and_legacy_concept_options_are_unchanged():
    options = {"A": "false", "B": "true"}
    for kind in ["single_choice", "concept", "true_false"]:
        entry = {"question_type": kind, "options": options, "correct_answer": "B"}
        assert check_answer(entry, "B") is True
        assert check_answer(entry, "false") is False
    entry = {
        "question_type": "multi_choice",
        "options": {"A": "2", "B": "4", "C": "3"},
        "correct_answer": "A,C",
    }
    assert check_answer(entry, "CA") is True
    assert check_answer(entry, "A") is False


@pytest.mark.parametrize("kind", ["fill_blank", "fill_in_blank", "short_answer"])
@pytest.mark.parametrize(
    ("answer", "correct"),
    [("1.234,57", True), ("1234.57 €", True), ("1234.67", False), ("-1300", False)],
)
def test_numeric_text_answers_are_graded(kind, answer, correct):
    entry = {"question_type": kind, "options_json": "{}", "correct_answer": "1234,57"}
    assert check_answer(entry, answer) is correct


@pytest.mark.parametrize(
    ("kind", "expected", "answer"),
    [
        ("fill_in_blank", "photosynthesis", "photosynthesis"),
        ("fill_in_blank", "125.000", "125000"),
        ("fill_in_blank", "12.500 €", "12.5"),
        ("fill_in_blank", "3,4833", "3,48"),
        ("fill_in_blank", "1234,57", "-1234.57"),
        ("fill_in_blank", "417", "416,67"),
        ("fill_in_blank", "1250", "about 1250"),
        ("fill_in_blank", "1.250", "1.250.000"),  # the key may be in TEUR
        ("fill_in_blank", "x=3; y=4", "y=3; 4"),  # partial named assignment
        ("fill_in_blank", "x1=3; x2=4", "x2=3; 4"),  # prompt order/label policy unknown
        ("essay", "1250", "1250"),
    ],
)
def test_non_numeric_or_ambiguous_text_stays_self_assessed(kind, expected, answer):
    entry = {"question_type": kind, "options_json": "{}", "correct_answer": expected}
    assert check_answer(entry, answer) is None


@pytest.mark.parametrize("reverse", [False, True])
def test_choice_label_beats_another_options_body(reverse):
    options = {"A": "H", "B": "C", "C": "O", "D": "N"}
    if reverse:
        options = dict(reversed(list(options.items())))
    entry = {"question_type": "single_choice", "options": options, "correct_answer": "C"}
    assert [key for key in options if check_answer(entry, key)] == ["C"]
    assert check_answer(entry, "c") is True
    assert check_answer(entry, "B. C") is False
    assert check_answer(entry, "C) O") is True


def test_multi_choice_keys_take_precedence_over_body():
    entry = {
        "question_type": "multi_choice",
        "options": {"A": "AB", "B": "CD", "C": "A,B", "D": "B"},
        "correct_answer": "AB",
    }
    assert check_answer(entry, "A,B") is True
    assert check_answer(entry, "BA") is True
    assert check_answer(entry, "A") is False
    assert check_answer(entry, "C") is False


def test_legacy_choice_body_must_resolve_uniquely():
    entry = {
        "question_type": "single_choice",
        "options": {"A": "Paris", "B": "Paris", "C": "Lyon"},
        "correct_answer": "Paris",
    }
    assert check_answer(entry, "A") is None
    entry["correct_answer"] = "lyon"
    assert check_answer(entry, "C") is True
    assert check_answer(entry, "Paris") is None


def test_multi_choice_keys_allow_chinese_separators() -> None:
    row = {
        "question_type": "multiple_select",
        "options": {"A": "x", "B": "y", "C": "z"},
        "correct_answer": "AB",
    }
    assert check_answer(row, "b、a") is True

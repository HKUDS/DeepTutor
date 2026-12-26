from __future__ import annotations

import pytest

from deeptutor.coco.grading import blanks, grade_fill_blank
from deeptutor.services.practice.answers import check_answer


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("36", ["36"]),
        ("45千米/时．", ["45千米/时"]),
        ("男生12人；女生30人", ["男生12人", "女生30人"]),
        ("升高;2.5分", ["升高", "2.5分"]),
        ("（1）甲 5 千米/时\n（2）乙 3 千米/时", ["甲 5 千米/时", "乙 3 千米/时"]),
        ("1. 5\n2、8", ["5", "8"]),
        ("2.5", ["2.5"]),  # a decimal is not a "2." enumerator
        ("", []),
    ],
)
def test_reference_splits_into_blanks(reference: str, expected: list[str]) -> None:
    assert blanks(reference) == expected


@pytest.mark.parametrize(
    ("reference", "answer", "expected"),
    [
        ("36", "36", True),
        ("36", "36千米/时", True),
        ("36", "３６", True),  # full-width digits
        ("36 千米/时", "36", True),
        ("2880（米）", "2880米", True),
        ("2.5", "2.50", True),
        ("3/4", "0.75", True),
        ("-4", "-4", True),
        ("1,200", "1200", True),
        ("17", "15", False),
        ("36", "18", False),
        ("36", "90÷(3+2)", False),  # an expression is not a result
        ("36", "180÷5=36", False),  # the box is for the result only
        ("36", "90÷30=3\n90÷45=2\n90÷（3+2）=18", False),  # working typed into the box
        ("17", "不会", False),
        ("男生12人；女生30人", "12；30", True),
        ("男生12人；女生30人", "12；29", False),
        ("男生12人；女生30人", "12；", False),  # one blank left empty
        ("升高；2.5分", "升高；2.5", True),
        ("升高；2.5分", "上升；2.5", None),  # wording: she compares herself
        ("升高；2.5分", "上升；1.5", False),  # a wrong number is wrong anyway
        ("相等。", " 相等 ", True),
        ("相等", "一样", None),
        ("12和8", "12和8", True),
    ],
)
def test_blanks_are_graded(reference: str, answer: str, expected: bool | None) -> None:
    assert grade_fill_blank(reference, answer) is expected


@pytest.mark.parametrize(
    ("reference", "answer"),
    [
        ("36", ""),
        ("36", "   "),
        ("", "36"),
        ("男生12人；女生30人", "12"),  # not answered blank by blank
    ],
)
def test_ungradable_answers_stay_self_assessed(reference: str, answer: str) -> None:
    assert grade_fill_blank(reference, answer) is None


def test_check_answer_grades_fill_blank() -> None:
    entry = {"question_type": "fill_blank", "correct_answer": "36", "options_json": "{}"}
    assert check_answer(entry, "18") is False
    assert check_answer(entry, "36千米/时") is True
    # Upstream (1.7.5+) grades purely numeric short answers by value too.
    assert check_answer({**entry, "question_type": "short_answer"}, "36") is True

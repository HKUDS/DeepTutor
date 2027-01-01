from deeptutor.book.inputs import _format_quiz_entry


def _entry(**overrides):
    item = {
        "question": "Which city is the capital of France?",
        "correct_answer": "Capital of France",
        "user_answer": "B",
        "is_correct": False,
    }
    item.update(overrides)
    return item


def test_ungraded_attempt_is_not_rendered_as_wrong() -> None:
    line = _format_quiz_entry(_entry(result="ungraded"))
    assert line.startswith("- [?]")
    assert "✗" not in line


def test_voided_attempt_is_not_rendered_as_wrong() -> None:
    assert _format_quiz_entry(_entry(result="voided")).startswith("- [?]")


def test_graded_attempts_keep_their_mark() -> None:
    assert _format_quiz_entry(_entry(result="incorrect")).startswith("- [✗]")
    assert _format_quiz_entry(_entry(result="correct", is_correct=True)).startswith("- [✓]")
    assert _format_quiz_entry(_entry()).startswith("- [✗]")

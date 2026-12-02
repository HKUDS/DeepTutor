"""CoCo: grade fill-in-the-blank answers blank by blank.

Upstream grades only choice and true/false questions; a fill-in-the-blank
answer is "compared with the reference" by the learner herself, and a child
taps "Easy" just as readily on a wrong answer.

The practice page therefore asks for each blank's final result in its own box
(working goes in a separate, ungraded box) and sends the results joined with
``；``. The reference splits the same way (``男生14人；女生28人`` is two blanks,
see :func:`blanks`). Each blank is then graded on its own:

* a reference with one number (``36``, ``165厘米``, ``男生14人``): her box must
  hold exactly one number, and it must be equal (``0.75`` equals ``3/4``);
  units and words around it do not matter. A box with no number or with a
  whole expression (``90÷5``) is wrong: the box is for the result.
* any other reference (``降低``, ``12和8``): an exact match is correct;
  otherwise she compares it herself, so a synonym is never marked wrong.

The question is wrong if any blank is wrong, correct if every blank is
correct, and self-assessed otherwise.
"""

from __future__ import annotations

from fractions import Fraction
import re

BLANK_SEPARATOR = "；"
# Full-width ASCII (０-９, ．, ／, －, （ ...) to half-width; superscripts stay.
_HALF_WIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))", re.ASCII)
_NUMBER = re.compile(r"(?:(?<![\d)])-)?\d+(?:\.\d+)?(?:/\d+)?", re.ASCII)
_SPLIT = re.compile(r"[;\n]")
# "(1)", "1.", "1、" numbering in front of a blank's reference.
_ENUMERATOR = re.compile(r"^\s*(?:\(\d+\)|\d+、|\d+\.(?!\d))\s*", re.ASCII)
_PUNCTUATION = " \t\r\n.。,，:：!！?？、"


def _normalize(text: str) -> str:
    return _THOUSANDS.sub("", str(text or "").translate(_HALF_WIDTH)).strip()


def blanks(reference: str | None) -> list[str]:
    """The reference answer split into its blanks (mirrored by the practice page)."""
    parts = (_ENUMERATOR.sub("", part) for part in _SPLIT.split(_normalize(reference or "")))
    return [part.strip(_PUNCTUATION) for part in parts if part.strip(_PUNCTUATION)]


def _value(number: str) -> Fraction | None:
    try:
        return Fraction(number)
    except (ValueError, ZeroDivisionError):
        return None


def grade_blank(reference: str, given: str) -> bool | None:
    expected_numbers = _NUMBER.findall(reference)
    given = _normalize(given).strip(_PUNCTUATION)
    if not given:
        return False
    if len(expected_numbers) == 1:
        found = _NUMBER.findall(given)
        if len(found) != 1:
            return False
        expected = _value(expected_numbers[0])
        return expected is not None and _value(found[0]) == expected
    return True if given == reference else None


def grade_fill_blank(reference: str | None, answer: str | None) -> bool | None:
    """True/False when every blank can be checked, else None (self-assessed)."""
    expected = blanks(reference)
    text = _normalize(answer or "")
    # One blank is one box: a multi-line answer is still a single answer.
    given = [text] if len(expected) == 1 else _SPLIT.split(text)
    if not expected or not any(part.strip() for part in given):
        return None
    if len(given) != len(expected):
        return None  # not answered blank by blank: she compares herself
    results = [grade_blank(ref, part) for ref, part in zip(expected, given)]
    if False in results:
        return False
    return True if all(results) else None

"""Deterministic answer grading + coarse error classification for Mastery Path."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from fractions import Fraction
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from deeptutor.learning.models import ErrorType


def _signed_digits(text: str) -> list[str]:
    # Keep unary signs before numbers (including -.5 and -$10), but skip
    # hyphens inside identifiers such as COVID-19.
    return re.findall(r"\d|(?<!\w)-(?=\s*(?:[$€£]\s*)?[.,]?\d)", text.translate(_TEXT_FOLD))


def grade_answer(user_answer: str, expected_answer: str, question_type: str = "short") -> bool:
    """Grade user answer against expected answer.

    Args:
        user_answer: The user's submitted answer.
        expected_answer: The stored expected answer.
        question_type: One of "choice", "short", "open".

    Returns:
        True if answer is correct.
    """
    user = user_answer.strip()
    expected = expected_answer.strip()

    if not expected:
        return False

    if question_type == "choice":
        user_norm = user.replace(" ", "")
        expected_norm = expected.replace(" ", "")
        return user_norm.lower() == expected_norm.lower()

    if question_type == "short":
        if same_answer_text(user, expected):
            return True
        # A numeric key is never fuzzy-matched: "1250.60" is not "1250.50".
        # Without a verdict, ambiguous readings fail closed like every miss.
        if _numeric_parts(expected) is not None:
            return numeric_equivalent(user, expected).correct
        # Compact quantities like 2MHz are outside the number grammar.
        # A case-only change, even with altered spacing, is not a typo.
        compact_user, compact_key = "".join(user.split()), "".join(expected.split())
        if compact_user != compact_key and compact_user.casefold() == compact_key.casefold():
            return False
        # A changed digit or minus sign is never a typo, even with complex units.
        if _signed_digits(user) != _signed_digits(expected):
            return False
        if len(expected) <= 30:
            return SequenceMatcher(None, user.lower(), expected.lower()).ratio() >= 0.85
        return False

    if question_type == "open":
        if user.casefold() == expected.casefold() and numeric_equivalent(user, expected).correct:
            return True
        keywords = [k.strip() for k in re.split(r"[,;，；。\n]+", expected) if k.strip()]
        if not keywords:
            return False

        # Inspect the actual matched spelling, even in a longer response.
        def contains(keyword: str) -> bool:
            return keyword in user or any(
                same_answer_text(match[0], keyword)
                for match in re.finditer(re.escape(keyword), user, re.IGNORECASE)
            )

        matched = sum(1 for kw in keywords if contains(kw))
        return matched / len(keywords) >= 0.6

    return False


_PLAIN_WORD = re.compile(r"[A-Za-z][a-z]{3,}")


def same_answer_text(user: str, expected: str) -> bool:
    """Compare stripped answers without assuming symbols are ordinary prose."""
    if user == expected:
        return True
    # Tolerate capitalization of ordinary words (Photosynthesis). Short
    # tokens, mixed case and formulas require an exact match or review.
    if user.lower() != expected.lower() or re.search(r"[0-9]", user):
        return False
    return all(
        a == b or (_PLAIN_WORD.fullmatch(a) is not None and _PLAIN_WORD.fullmatch(b) is not None)
        for a, b in zip(user.split(" "), expected.split(" "), strict=True)
    )


# Numeric answer equivalence. Shared vectors with the web port
# (web/lib/numeric-answer.ts) live in tests/fixtures/numeric_answers.json.
_TEXT_FOLD = str.maketrans(
    {"\u2212": "-", "\u2013": "-", "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\u2019": "'"}
    # Arabic-Indic and Persian digits: a keyboard in those layouts types them,
    # and [0-9] below would reject them. U+066B/U+066C stay as they are: they
    # name the decimal and thousands mark outright (see _arabic_marks).
    | {chr(0x0660 + i): str(i) for i in range(10)}
    | {chr(0x06F0 + i): str(i) for i in range(10)}
)
# Digit folding for ordinal-marker recognition only: it is 1:1 in length, so
# match offsets stay valid on the raw text ("١)" is read as "1)").
_DIGIT_FOLD = str.maketrans(
    {chr(0x0660 + i): str(i) for i in range(10)} | {chr(0x06F0 + i): str(i) for i in range(10)}
)
_LABEL = re.compile(
    r"(?<![^\s,;])\s*(?:\(?(?P<item>[a-z]{1,3}|[0-9]{1,2})\)|(?P<name>[^\W\d_][\w'\[\]]{0,15})\s*[=:])",
    re.IGNORECASE,
)
_NUMBER = re.compile(
    r"(?P<pre>[^0-9]*?)(?P<num>[0-9](?:[0-9.,' \u066b\u066c]*[0-9])?)"
    r"(?:\s*/\s*(?P<den>[0-9]{1,15})|[eE](?P<exp>[+-]?[0-9]{1,2}))?(?P<post>.*)",
    re.DOTALL,
)
_PREFIX = re.compile(
    r"(?:≈|~|ca\.?|approx\.?)?\s*[+-]?\s*(?:€|\$|£|eur|usd|gbp|chf)?\s*[+-]?", re.I
)
_CURRENCY = {"€": "eur", "euro": "eur", "$": "usd", "£": "gbp", "eur": "eur", "usd": "usd"}
_CURRENCY |= {"gbp": "gbp", "chf": "chf"}
# Words that change the magnitude or meaning and so may never be dropped.
_FIXED_UNITS = {"tsd", "teur", "mio", "mrd", "bn", "pi", "dozen", "dutzend"}
_FIXED_UNITS |= {"hundred", "hundert", "thousand", "tausend", "million", "millionen"}
_FIXED_UNITS |= {"milliarde", "milliarden", "billion", "billionen"}
# Only known words may lose their case. Symbol prefixes are significant.
_UNIT_WORDS = _FIXED_UNITS | {"unit", "units", "stk", "stück"}
# A part outcome that matches only once the key is rounded to the answer's
# coarser precision: never a final verdict in either direction.
_ROUNDED = "rounded"
_MAX_DIGITS = 30


@dataclass(frozen=True)
class _Number:
    readings: dict[str, tuple[Fraction, int | None]]  # decimal mark -> (value, decimals)
    implied: str | None  # decimal mark this token proves, if any
    percent: bool
    currency: str
    unit: str
    text: str


@dataclass(frozen=True)
class NumericPart:
    label: str | None
    expected: str
    given: str
    correct: bool


@dataclass(frozen=True)
class NumericResult:
    """``comparable`` is False when either side is not a plain numeric answer.

    ``ambiguous`` marks an answer that matches under some reading but not
    under the decisive one (separator, rounding or percent); callers issuing
    final verdicts must treat it as neither correct nor incorrect.
    """

    comparable: bool
    correct: bool
    ambiguous: bool = False
    parts: tuple[NumericPart, ...] = ()


def _is_unit(word: str) -> bool:
    """Letters with an optional abbreviation dot and one ``/``: ``Stk.``, ``m/s``."""
    shape = re.fullmatch(r"[^\W\d_]+\.?(?:/[^\W\d_]+)?", word)
    return bool(shape) and word.replace(".", "").replace("/", "").isalpha()  # no "²"


def _value(groups: list[str], frac: str) -> tuple[Fraction, int]:
    if len(groups) > 1 and not (len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:])):
        raise ValueError("invalid digit grouping")
    if sum(map(len, groups)) + len(frac) > _MAX_DIGITS:
        raise ValueError("not an answer-sized number")
    return Fraction(int("".join(groups) + frac), 10 ** len(frac)), len(frac)


def _arabic_marks(raw: str) -> tuple[dict[str, tuple[Fraction, int]], None]:
    """U+066C is always grouping and U+066B always the decimal mark.

    Unlike "," and ".", they carry no locale ambiguity, so "١٬٢٥٠" is 1250 and never 1.250.
    """
    if re.search(r"[.,]", raw):
        raise ValueError("mixed separators")
    whole, _, frac = raw.partition("\u066b")
    if not re.fullmatch(r"[0-9]*", frac):
        raise ValueError("invalid decimal part")
    value = _value(re.split(r"[\u066c' ]", whole), frac)
    # Both marks map to the one explicit reading; no convention is implied, since
    # Arabic marks say nothing about how a separate Latin token is written
    return {".": value, ",": value}, None


def _readings(raw: str) -> tuple[dict[str, tuple[Fraction, int]], str | None]:
    if re.search(r"[\u066b\u066c]", raw):
        return _arabic_marks(raw)
    seps, groups = re.findall(r"[.,' ]", raw), re.split(r"[.,' ]", raw)
    other = {".": ",", ",": "."}
    if seps and seps[-1] in other and seps.count(seps[-1]) == 1:
        mark, head = seps[-1], groups[0]
        if len(seps) == 1 and len(groups[1]) == 3 and len(head) <= 3 and head[0] != "0":
            # "125.000" / "1,250": decimal under one convention, grouping under the other.
            return {mark: _value(groups[:1], groups[1]), other[mark]: _value(groups, "")}, None
        if len(set(seps[:-1])) > 1:
            raise ValueError("mixed grouping")
        value = _value(groups[:-1], groups[-1])
        return {".": value, ",": value}, mark
    if len(set(seps)) > 1:
        raise ValueError("mixed separators")
    value = _value(groups, "")
    return {".": value, ",": value}, other.get(seps[0]) if seps else None


def _parse_number(text: str) -> _Number | None:
    match = _NUMBER.fullmatch(text.translate(_TEXT_FOLD).strip())
    if not match or _PREFIX.fullmatch(match["pre"].strip()) is None:
        return None
    if len(re.findall(r"[+-]", match["pre"])) > 1 or match["post"][:1].isalpha():
        return None  # "--5"; "3x" is algebra, not a unit
    post = match["post"].strip()
    percent = post.startswith("%") or post.lower().split(" ")[0] in {"prozent", "percent"}
    if percent:
        post = post[1:] if post.startswith("%") else post.partition(" ")[2]
    words = post.replace("€", " € ").split()
    currency = re.search(r"[€$£]|eur|usd|gbp|chf", match["pre"], re.IGNORECASE)
    currencies = {_CURRENCY[w.lower()] for w in words if w.lower() in _CURRENCY}
    currencies |= {_CURRENCY[currency[0].lower()]} if currency else set()
    units = [w for w in words if w.lower() not in _CURRENCY]
    if len(currencies) > 1 or len(units) > 1 or not all(_is_unit(w) for w in units):
        return None  # prose such as "5 or six", or symbols such as "3²"
    try:
        readings, implied = _readings(match["num"])
    except ValueError:
        return None
    if match["den"] is not None:
        if int(match["den"]) == 0:
            return None
        readings = {k: (v / int(match["den"]), None) for k, (v, _) in readings.items()}
    if match["exp"] is not None:
        e = int(match["exp"])
        readings = {
            k: (v * Fraction(10) ** e, None if d is None else max(0, d - e))
            for k, (v, d) in readings.items()
        }
    sign = -1 if "-" in match["pre"] else 1
    scale = Fraction(1, 100) if percent else 1
    readings = {k: (sign * v * scale, d) for k, (v, d) in readings.items()}
    unit = "".join(units).rstrip(".")  # "Mio." is "Mio"
    if unit.lower() in _UNIT_WORDS:
        unit = unit.lower()
    return _Number(readings, implied, percent, "".join(currencies), unit, text.strip())


def _numeric_parts(text: str) -> list[tuple[str | None, str | None, _Number]] | None:
    """Split an answer into ``(label, kind, number)`` parts, or None if not numeric.

    ``kind`` is ``"item"`` for ordinal part markers (``a)``, ``(1)``),
    ``"name"`` for variable assignments (``x=``, ``Goodwill:``), or ``None``.
    """
    parts: list[tuple[str | None, str | None, _Number]] = []
    for chunk in re.split(r"[;\n]+", str(text or "")):
        # Markers are matched on a digit-folded copy; bodies are sliced from the
        # raw chunk so U+066B/U+066C keep their explicit meaning.
        labels = list(_LABEL.finditer(chunk.translate(_DIGIT_FOLD)))
        if labels and chunk[: labels[0].start()].strip():
            return None
        bodies: list[tuple[str | None, str | None, str]] = (
            [(None, None, chunk)]
            if not labels
            else [
                (
                    (m["item"] or m["name"]).lower(),
                    "item" if m["item"] else "name",
                    chunk[m.end() : n.start() if n else None],
                )
                for m, n in zip(labels, [*labels[1:], None])
            ]
        )
        for label, kind, body in bodies:
            body = body.strip().rstrip(",").strip()
            if not body and label is None:
                continue
            number = _parse_number(body)
            if number is None:
                return None
            parts.append((label, kind, number))
    return parts or None


def _convention(numbers: list[_Number]) -> str | None:
    implied = {n.implied for n in numbers} - {None}
    return implied.pop() if len(implied) == 1 else None


def _rounds_to(value: Fraction, target: Fraction, decimals: int) -> bool:
    """Whether ``value`` rounded half away from zero to ``decimals`` places is ``target``."""
    half, diff = Fraction(1, 2 * 10**decimals), abs(value - target)
    return diff < half or (diff == half and abs(value) < abs(target))


def _shift(decimals: int | None, by: int) -> int | None:
    return None if decimals is None else max(0, decimals + by)


def _close(value: Fraction, key: Fraction, decimals: int | None, key_decimals: int | None):
    if value == key:
        return True
    # A key with two or more places accepts answers that round to it; a
    # fraction key must round to the answer's two or more places ("0,13" for 1/8).
    if key_decimals is None:
        if decimals is not None and decimals >= 2 and _rounds_to(key, value, decimals):
            return True
    elif key_decimals >= 2 and _rounds_to(value, key, key_decimals):
        return True
    # "3,48" for "3,4833": the question may ask for two decimals. A key with
    # fewer than two places ("12.5" stored from 12.50, "417") cannot settle a
    # finer answer that rounds to it.
    coarser = decimals is not None and (key_decimals is None or decimals < key_decimals)
    finer = decimals is not None and key_decimals is not None and decimals > key_decimals
    if (coarser and _rounds_to(key, value, decimals)) or (
        finer and _rounds_to(value, key, key_decimals)
    ):
        return _ROUNDED
    # "1250" for "-1250": the question may ask for the amount of a loss.
    if value and (value < 0) != (key < 0) and _close(-value, key, decimals, key_decimals):
        return _ROUNDED
    return False


def _matches(given: _Number, key: _Number, mark_given: str, mark_key: str):
    lone = given.unit or key.unit
    if (given.currency and key.currency and given.currency != key.currency) or (
        given.unit != key.unit
        and (
            (given.unit and key.unit)
            or len(lone) < 2
            or lone in _FIXED_UNITS
            or given.currency
            or key.currency
        )
    ):
        return None
    key_value, key_decimals = key.readings[mark_key]
    value, decimals = given.readings[mark_given]
    # Compare in the key's written units; a bare "12.5" answers a "12.5%" key.
    scale = 100 if key.percent else 1
    shifted = _shift(decimals, 2 * given.percent - 2 * key.percent)
    outcome = _close(value * scale, key_value * scale, shifted, key_decimals)
    if outcome is not False:
        return outcome
    if key.percent and not given.percent:
        outcome = _close(value, key_value * scale, decimals, key_decimals)
        # "0.5" for "0.5%" may also be the rate written as a fraction (50 %).
        return _ROUNDED if outcome and abs(value) < 1 else outcome
    if given.percent and not key.percent and _close(value * 100, key_value, decimals, key_decimals):
        return None  # "50%" for "50" may be right; leave it to the caller
    # "42" for "0,42" (or the reverse) may be the same rate in percent points.
    if not (given.percent or key.percent) and (
        (
            0 < abs(key_value) < 1
            and _close(value, key_value * 100, decimals, _shift(key_decimals, -2))
        )
        or (
            0 < abs(value) < 1
            and _close(value * 100, key_value, _shift(decimals, -2), key_decimals)
        )
    ):
        return _ROUNDED
    # "1.250.000" for "1.250": the question may state the key in TEUR or Mio.
    if not (given.percent or key.percent or given.unit or key.unit) and any(
        value and (value == key_value * 1000**k or key_value == value * 1000**k) for k in (1, 2, 3)
    ):
        return _ROUNDED
    return False


def _conventions(given: list[_Number], keys: list[_Number]):
    """Decisive (given, key) decimal marks, then every other reading.

    Only the key's own notation fixes how the key is read. The answer borrows
    the key's convention, never the reverse: "12.5" must not turn a German
    "12.500 €" into 12.5.
    """
    own_given, own_key = _convention(given), _convention(keys)
    marks_given = [own_given] if own_given else [".", ","]
    marks_key = [own_key] if own_key else [".", ","]
    decisive = [(own_given or mark, mark) for mark in marks_key]
    others = [(g, k) for g in marks_given for k in marks_key if (g, k) not in decisive]
    return decisive, decisive + others


def numeric_equivalent(user_answer: str, expected_answer: str) -> NumericResult:
    """Compare numeric answers deterministically.

    - Formats: ``1250.5``, ``1250,5``, ``1.250,50``, ``1,250.50``, ``1 250,50``,
      ``1'250.50``, one sign, ``≈``/``~``/``ca.``, currencies, ``%``, ``a/b``,
      ``1e3``. Prose, ``3x`` or ``3²`` are not comparable.
    - A single ``.``/``,`` before exactly three digits (``12.500``) is read in
      the convention the key proves (``1.234,57``); without proof the answer
      must match under both readings. The answer may borrow the key's
      convention, never the reverse.
    - A key with two or more places sets the precision, rounding half away
      from zero (``3.48`` accepts ``[3.475, 3.485)``). Keys with fewer places
      are correct only when equal; a fraction key accepts its own rounding to
      the answer's two or more places (``0.13`` for ``1/8``).
    - ``12.5%`` equals ``0.125``; a bare ``12.5`` answers a ``12.5%`` key.
    - One trailing unit word may be dropped if the other side has none, except
      single letters, magnitude words (``Mio.``, ``TEUR``) or next to a currency.
    - Multi-part answers (``a) 12; b) 3,5``, ``x=3, y=4``) compare by label or
      position and are correct only if every part is. Partially labelled
      answers do not fall back to positional matching; ordinal part markers
      (``a)``) remain positional against named variable keys (``b=3; a=4``).

    ``ambiguous`` is set when some other reading would match: a separator, a
    rounding the key cannot settle (``3,48`` for ``3,4833``, ``416,67`` for
    ``417``), only the sign (``1250`` for ``-1250``), a rate in the other
    unit (``0.5`` for ``0.5%``, ``42`` for ``0,42``), or exactly a factor of
    1000, 1000² or 1000³ (``1.250.000`` for a ``1.250`` key in TEUR).
    """
    keys, given = _numeric_parts(expected_answer), _numeric_parts(user_answer)
    if keys is None or given is None:
        return NumericResult(False, False)
    if len(keys) != len(given):
        return NumericResult(True, False)
    key_labels = [label for label, _, _ in keys]
    key_kinds = {kind for _, kind, _ in keys if kind is not None}
    # Part markers ("a) 3; 4") order a prompt's sub-questions rather than
    # naming variables, so they stay positional against named keys ("b=3; a=4").
    given_labels = [
        None if kind == "item" and key_kinds == {"name"} else label for label, kind, _ in given
    ]
    unique_key_labels = None not in key_labels and len(set(key_labels)) == len(keys)
    labelled = unique_key_labels and any(label is not None for label in given_labels)
    if labelled and (None in given_labels or set(key_labels) != set(given_labels)):
        return NumericResult(False, False)
    by_label = dict(zip(given_labels, (number for _, _, number in given)))
    pairs = [
        (label or given_labels[i], by_label[label] if labelled else given[i][2], key)
        for i, (label, _, key) in enumerate(keys)
    ]
    decisive, options = _conventions([g for _, g, _ in pairs], [k for _, _, k in pairs])
    outcomes = []
    for mg, mk in options:
        outcome = tuple(_matches(g, k, mg, mk) for _, g, k in pairs)
        if None in outcome:
            return NumericResult(False, False)
        outcomes.append(outcome)
    part_ok = [all(o is True for o in column) for column in zip(*outcomes[: len(decisive)])]
    correct = all(part_ok)
    ambiguous = not correct and any(all(outcome) for outcome in outcomes)
    parts = tuple(
        NumericPart(label, k.text, g.text, ok) for (label, g, k), ok in zip(pairs, part_ok)
    )
    return NumericResult(True, correct, ambiguous, parts)


def classify_error(user_answer: str) -> ErrorType:
    """Coarse error classification for a wrong answer.

    A blank answer signals the student did not know (metacognitive); anything
    else is treated as a wrong application. The richer four-type taxonomy is
    assigned later by the LLM in the error-diagnosis stage.
    """
    from deeptutor.learning.models import ErrorType

    return ErrorType.METACOGNITIVE if not user_answer.strip() else ErrorType.APPLICATION_ERROR


__all__ = [
    "NumericPart",
    "NumericResult",
    "classify_error",
    "grade_answer",
    "numeric_equivalent",
    "same_answer_text",
]

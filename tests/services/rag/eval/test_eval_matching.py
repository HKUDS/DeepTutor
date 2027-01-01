"""Tests for gold-passage matching."""

from __future__ import annotations

import pytest

from deeptutor.services.rag.eval import (
    MatchPolicy,
    MatchResult,
    RelevanceMatcher,
    normalize_text,
    source_text,
)
from deeptutor.services.rag.eval.matching import tokenize

GOLD = "Transformers stack self-attention layers to model long-range dependencies in sequences."
GOLD_TOKENS = "alpha beta gamma delta epsilon zeta eta theta"


def test_a_chunk_holding_the_gold_verbatim_matches() -> None:
    chunk = f"Introduction. {GOLD} The section then moves on."
    result = RelevanceMatcher([GOLD]).match(chunk)

    assert result
    assert result.indices == (0,)
    assert result.ratio == 1.0


def test_case_and_whitespace_differences_do_not_break_containment() -> None:
    chunk = (
        "TRANSFORMERS   STACK SELF-ATTENTION LAYERS TO MODEL LONG-RANGE DEPENDENCIES IN SEQUENCES."
    )
    assert RelevanceMatcher([GOLD]).match(chunk).indices == (0,)


def test_a_truncated_citation_inside_a_longer_gold_still_matches() -> None:
    """LlamaIndex and GraphRAG cap ``content`` at 200 characters."""
    truncated = GOLD[:60]
    assert len(tokenize(truncated)) >= 4

    result = RelevanceMatcher([GOLD]).match(truncated)

    assert result.indices == (0,)
    assert result.ratio == 1.0


def test_an_unrelated_chunk_does_not_match() -> None:
    result = RelevanceMatcher([GOLD]).match("Boiling pasta needs salted water and fresh tomatoes.")

    assert not result
    assert result.indices == ()
    assert result.ratio == 0.0


def test_partial_token_overlap_above_the_ratio_matches() -> None:
    chunk = "alpha beta gamma delta zeta eta theta iota"
    result = RelevanceMatcher([GOLD_TOKENS]).match(chunk)

    assert result.indices == (0,)
    assert result.ratio == pytest.approx(0.875)


def test_a_short_overlap_below_the_token_floor_is_rejected() -> None:
    """``alpha beta gamma iota`` covers 3 of 4 own tokens but only 3 shared ones."""
    matcher = RelevanceMatcher([GOLD_TOKENS])

    assert not matcher.match("alpha beta gamma iota")


def test_the_token_floor_can_be_lowered_for_a_smaller_corpus() -> None:
    matcher = RelevanceMatcher([GOLD_TOKENS], MatchPolicy(min_ratio=0.5, min_tokens=3))

    assert matcher.match("gamma delta epsilon").indices == (0,)


def test_the_ratio_floor_can_reject_a_loose_overlap() -> None:
    """Half of a four-token chunk overlapping is below a stricter ratio."""
    strict = RelevanceMatcher([GOLD_TOKENS], MatchPolicy(min_ratio=0.9, min_tokens=2))

    assert not strict.match("alpha beta iota kappa")


def test_each_gold_passage_is_matched_independently() -> None:
    matcher = RelevanceMatcher([GOLD, GOLD_TOKENS])

    result = matcher.match("alpha beta gamma delta zeta eta theta iota")

    assert result.indices == (1,)
    assert matcher.gold_count == 2


def test_one_chunk_can_cover_two_gold_passages() -> None:
    matcher = RelevanceMatcher(["alpha beta gamma", "delta epsilon zeta"])

    assert matcher.match("alpha beta gamma delta epsilon zeta").indices == (0, 1)


def test_cjk_text_is_compared_character_by_character() -> None:
    gold = "注意力机制让模型对每个词加权"
    matcher = RelevanceMatcher([gold])

    assert len(tokenize("注意力机制")) == 5
    assert matcher.match(f"{gold}，这是核心思想。").indices == (0,)


def test_cyrillic_overlap_and_truncated_citations_match() -> None:
    gold = "Механизм внимания масштабирует скалярное произведение на корень из размерности ключей."
    matcher = RelevanceMatcher([gold])

    # Truncated citation relies on chunk_count >= min_tokens for reverse containment.
    truncated = "Механизм внимания масштабирует скалярное произведение"
    assert len(tokenize(truncated)) == 5
    assert matcher.match(truncated).indices == (0,)

    # Paraphrased citation relies on non-ASCII word overlap.
    paraphrase = "В трансформере механизм внимания масштабирует скалярное произведение."
    result = matcher.match(paraphrase)
    assert result.indices == (0,)
    assert result.ratio >= 0.5


def test_accented_latin_words_stay_intact_and_normalize_across_nfc_and_nfd() -> None:
    gold_nfc = "La atención escalada evita gradientes pequeños en recepción."
    gold_nfd = "La atencio\u0301n escalada evita gradientes pequen\u0303os en recepcio\u0301n."

    assert tokenize(gold_nfc) == [
        "la",
        "atención",
        "escalada",
        "evita",
        "gradientes",
        "pequeños",
        "en",
        "recepción",
    ]
    assert tokenize(gold_nfd) == tokenize(gold_nfc)
    assert normalize_text(gold_nfd) == normalize_text(gold_nfc)
    assert RelevanceMatcher([gold_nfc]).match(gold_nfd).ratio == 1.0


def test_german_casefold_and_greek_math_tokens_are_preserved() -> None:
    assert normalize_text("Große Maßstäbe") == normalize_text("GROSSE MASSSTÄBE")
    assert tokenize("Ο μετασχηματιστής χρησιμοποιεί α, β, γ και δ.") == [
        "ο",
        "μετασχηματιστήσ",
        "χρησιμοποιεί",
        "α",
        "β",
        "γ",
        "και",
        "δ",
    ]
    matcher = RelevanceMatcher(["α β γ δ ε ζ"])
    assert matcher.match("α β γ δ η").indices == (0,)


def test_arabic_and_devanagari_words_preserve_combining_marks() -> None:
    ar_gold = "آلية الانتباه تسمح للنموذج بترجيح كل كلمة"
    ar_paraphrase = "تسمح آلية الانتباه للنموذج بترجيح الكلمات المهمة"
    assert RelevanceMatcher([ar_gold]).match(ar_paraphrase).indices == (0,)

    hi_gold = "ध्यान तंत्र मॉडल को हर शब्द पर वजन देने देता है।"
    assert tokenize("ध्यान तंत्र मॉडल") == ["ध्यान", "तंत्र", "मॉडल"]
    hi_paraphrase = "यह ध्यान तंत्र मॉडल को शब्द वजन देता है।"
    assert RelevanceMatcher([hi_gold]).match(hi_paraphrase).indices == (0,)


def test_thai_unspaced_script_supports_truncated_and_overlap_matching() -> None:
    gold = "กลไกความสนใจช่วยให้โมเดลให้น้ำหนักกับแต่ละคำ"
    tokens = tokenize(gold)
    assert len(tokens) > 10
    assert "น้" in tokens

    truncated = "กลไกความสนใจช่วยให้โมเดล"
    assert RelevanceMatcher([gold]).match(truncated).indices == (0,)

    paraphrase = "กลไกความสนใจช่วยให้โมเดลปรับน้ำหนักคำ"
    assert RelevanceMatcher([gold]).match(paraphrase).indices == (0,)


def test_underscores_still_split_and_stray_combining_marks_are_ignored() -> None:
    assert tokenize("foo_bar_2026 \u0301 !!\u0308") == ["foo", "bar", "2026"]


def test_blank_input_never_matches() -> None:
    matcher = RelevanceMatcher([GOLD])

    assert not matcher.match("")
    assert not matcher.match("   ")


def test_a_matcher_without_usable_gold_never_matches() -> None:
    matcher = RelevanceMatcher(["", "   "])

    assert matcher.gold_count == 0
    assert not matcher.match(GOLD)


def test_normalize_collapses_whitespace_and_case() -> None:
    assert normalize_text("  Mixed\nCASE   text ") == "mixed case text"


def test_match_policy_rejects_impossible_thresholds() -> None:
    with pytest.raises(ValueError):
        MatchPolicy(min_ratio=0.0)
    with pytest.raises(ValueError):
        MatchPolicy(min_ratio=1.5)
    with pytest.raises(ValueError):
        MatchPolicy(min_tokens=0)


def test_match_result_truthiness_follows_the_matched_indices() -> None:
    assert MatchResult((0,), 1.0)
    assert not MatchResult()


def test_source_text_reads_the_engines_citation_shape() -> None:
    assert source_text({"content": "excerpt"}) == "excerpt"
    assert source_text({"content": "   ", "text": "fallback"}) == "fallback"
    assert source_text({"content": "", "snippet": "snippet wins"}) == "snippet wins"
    assert source_text({"summary": "community report"}) == "community report"
    assert source_text({}) == ""
    assert source_text("not a mapping") == ""
    assert source_text(None) == ""

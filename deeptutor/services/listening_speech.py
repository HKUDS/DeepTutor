"""American English connected-speech analysis for listening captions."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from deeptutor.services.llm import complete
from deeptutor.services.llm.structured_retry import json_with_reasoning_retry

logger = logging.getLogger(__name__)

SpeechPhenomenonKind = Literal["stress", "linking", "weak_form", "elision_change"]
_VALID_KINDS: frozenset[str] = frozenset({"stress", "linking", "weak_form", "elision_change"})
_WHITESPACE_RE = re.compile(r"\s+")


class SpeechAnalysisItem(BaseModel):
    kind: SpeechPhenomenonKind
    target: str = Field(min_length=1, max_length=120)
    pronunciation: str = Field(default="", max_length=120)
    explanation: str = Field(min_length=1, max_length=300)


class ListeningSpeechAnalysis(BaseModel):
    sentence: str = Field(min_length=1, max_length=1000)
    annotated_text: str = Field(min_length=1, max_length=1400)
    items: list[SpeechAnalysisItem] = Field(default_factory=list)
    note: str = Field(default="", max_length=300)
    accent: Literal["en-US"] = "en-US"
    language: str = Field(default="zh", max_length=32)
    analyzed_at: str = ""


def normalize_speech_sentence(sentence: str) -> str:
    """Normalize a caption sentence into a stable cache key."""
    return _WHITESPACE_RE.sub(" ", sentence).strip()


def _language_instruction(language: str) -> str:
    normalized = (language or "").strip().lower()
    if normalized.startswith("zh"):
        return "Simplified Chinese (简体中文)"
    if normalized.startswith("en"):
        return "English"
    if normalized:
        return language.strip()
    return "Simplified Chinese (简体中文)"


def _build_system_prompt(language: str) -> str:
    explanation_language = _language_instruction(language)
    return (
        "You are an expert American English (General American) phonetics and listening coach.\n"
        "Analyze how a native American English speaker naturally pronounces the target sentence "
        "in connected speech.\n\n"
        "Focus ONLY on 4 phonetic categories:\n"
        '1. "stress" — Sentence-level content words spoken clearly with prominence.\n'
        '2. "linking" — Words flowing together across boundaries (consonant-to-vowel, r-linking, palatalization like did you -> /dɪdʒu/).\n'
        '3. "weak_form" — Reduced function words or casual contractions (e.g., to, of, for, a, can, gonna, wanna).\n'
        '4. "elision_change" — Dropped consonants/stops (e.g., next day -> nex(t) day) or American sound changes (e.g., flapping t -> light d in water / get it).\n\n'
        "Symbol markup rules for `annotated_text`:\n"
        "- Preserve ALL original English words and punctuation in order. Do NOT add translations or rewrite words.\n"
        "- Insert ONLY these phonetic symbols directly into the sentence:\n"
        "  • ˈ right before a stressed word (e.g., ˈcoffee, ˈget)\n"
        "  • ‿ between two linked words with no extra spaces around ‿ (e.g., get‿a, cup‿of)\n"
        "  • ˘ right before a weak/reduced word (e.g., ˘a, ˘of, ˘gonna)\n"
        "  • (x) wrapping a dropped/elided letter (e.g., nex(t), o(f))\n"
        "  • ~ right before a letter that changes sound such as a flapped t (e.g., ge~t, wa~ter)\n\n"
        "Strict quality rules:\n"
        "- Pick ONLY the 2 to 4 most helpful points that actually affect listening comprehension. Do NOT annotate every word.\n"
        "- Group the main stressed words into at most ONE `stress` item.\n"
        "- If the sentence is very short or has no notable connected-speech reductions, return an empty `items` array (or only `stress`) and put a brief note in `note`.\n"
        f"- Write every `explanation` and `note` concisely in {explanation_language}.\n"
        "- Output a single valid JSON object with keys: `annotated_text` (string), `items` (array of {kind, target, pronunciation, explanation}), `note` (string)."
    )


def _build_user_prompt(
    sentence: str,
    previous_sentences: list[str],
    next_sentences: list[str],
) -> str:
    lines: list[str] = []
    prev_clean = [
        normalize_speech_sentence(item) for item in previous_sentences if item and item.strip()
    ]
    next_clean = [
        normalize_speech_sentence(item) for item in next_sentences if item and item.strip()
    ]
    if prev_clean:
        lines.append("Previous context:")
        for item in prev_clean[-2:]:
            lines.append(f"- {item}")
    lines.append(f"Target sentence:\n{sentence}")
    if next_clean:
        lines.append("Following context:")
        for item in next_clean[:2]:
            lines.append(f"- {item}")
    lines.append("\nReturn ONLY the JSON object.")
    return "\n".join(lines)


def _coerce_analysis(
    payload: dict[str, Any],
    *,
    sentence: str,
    language: str,
) -> ListeningSpeechAnalysis:
    raw_annotated = payload.get("annotated_text")
    annotated_text = (
        raw_annotated.strip()
        if isinstance(raw_annotated, str) and raw_annotated.strip()
        else sentence
    )[:1400]

    items: list[SpeechAnalysisItem] = []
    raw_items = payload.get("items")
    if isinstance(raw_items, list):
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            kind = str(entry.get("kind") or "").strip()
            target = str(entry.get("target") or "").strip()
            explanation = str(entry.get("explanation") or "").strip()
            pronunciation = str(entry.get("pronunciation") or "").strip()
            if kind not in _VALID_KINDS or not target or not explanation:
                continue
            items.append(
                SpeechAnalysisItem(
                    kind=kind,  # type: ignore[arg-type]
                    target=target[:120],
                    pronunciation=pronunciation[:120],
                    explanation=explanation[:300],
                )
            )
            if len(items) >= 6:
                break

    raw_note = payload.get("note")
    note = raw_note.strip()[:300] if isinstance(raw_note, str) else ""

    return ListeningSpeechAnalysis(
        sentence=sentence,
        annotated_text=annotated_text,
        items=items,
        note=note,
        accent="en-US",
        language=language or "zh",
        analyzed_at=datetime.now(timezone.utc).isoformat(),
    )


async def analyze_listening_sentence(
    sentence: str,
    *,
    previous_sentences: list[str] | None = None,
    next_sentences: list[str] | None = None,
    language: str = "zh",
) -> ListeningSpeechAnalysis:
    """Analyze a single English listening sentence using the active LLM service."""
    normalized = normalize_speech_sentence(sentence)
    if not normalized:
        raise ValueError("Sentence must not be empty")

    system_prompt = _build_system_prompt(language)
    user_prompt = _build_user_prompt(
        normalized,
        previous_sentences or [],
        next_sentences or [],
    )

    async def _run(reasoning_effort: str | None) -> str:
        kwargs: dict[str, Any] = {
            "system_prompt": system_prompt,
            "temperature": 0.2,
        }
        if reasoning_effort is not None:
            kwargs["reasoning_effort"] = reasoning_effort
        return await complete(user_prompt, **kwargs)

    payload = await json_with_reasoning_retry(
        _run,
        expected_key="annotated_text",
        logger_instance=logger,
    )
    if (
        not payload
        or not isinstance(payload.get("annotated_text"), str)
        or not payload["annotated_text"].strip()
    ):
        raise RuntimeError("Speech analysis model returned an invalid response")

    return _coerce_analysis(payload, sentence=normalized, language=language)

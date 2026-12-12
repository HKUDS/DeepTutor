"""Streaming batch bilingual translation service for listening captions."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
import logging
import re
from typing import Any

from deeptutor.services.llm import complete, stream
from deeptutor.services.llm.structured_retry import json_with_reasoning_retry
from deeptutor.services.llm.utils import clean_thinking_tags

logger = logging.getLogger(__name__)

_WHITESPACE_RE = re.compile(r"\s+")
_PIPE_LINE_RE = re.compile(r"^\s*\[?(\d+)\]?\s*[|｜]\s*(.+?)\s*$")
_FALLBACK_LINE_RE = re.compile(r"^\s*(\d+)\s*[.):：、-]\s*(.+?)\s*$")
DEFAULT_TRANSLATION_BATCH_SIZE = 15


def normalize_translation_sentence(sentence: str) -> str:
    """Normalize a caption sentence into a stable cache key."""
    return _WHITESPACE_RE.sub(" ", sentence).strip()


def _target_language_name(language: str) -> str:
    normalized = (language or "").strip().lower()
    if normalized.startswith("zh") or not normalized:
        return "Simplified Chinese (简体中文)"
    if normalized.startswith("en"):
        return "English"
    return language.strip()


def _build_stream_system_prompt(target_language: str) -> str:
    target = _target_language_name(target_language)
    return (
        f"You are an expert subtitle translator producing natural, concise {target} translations "
        "for language-learning listening captions.\n\n"
        "Strict output format:\n"
        "- Output ONE translated line per input line, in order, using the exact format:\n"
        "  <number>|<translation>\n"
        "- Example:\n"
        "  1|你好，世界。\n"
        "  2|很高兴见到你。\n"
        "- Preserve a strict 1-to-1 mapping with the input line numbers: never merge, split, or "
        "omit any line.\n"
        "- Keep translations concise and natural in spoken tone; use surrounding lines for "
        "pronoun and context continuity.\n"
        "- Do NOT output markdown code fences, JSON, explanations, blank lines, or original text."
    )


def _build_stream_user_prompt(
    sentences: list[str],
    previous_context: list[str],
) -> str:
    lines: list[str] = []
    clean_context = [
        normalize_translation_sentence(item) for item in previous_context if item and item.strip()
    ]
    if clean_context:
        lines.append("Preceding context (reference only, do NOT translate):")
        for item in clean_context[-2:]:
            lines.append(f"- {item}")
        lines.append("")
    lines.append("Translate each numbered line using `<number>|<translation>`:")
    for idx, sentence in enumerate(sentences, start=1):
        lines.append(f"{idx}|{sentence}")
    return "\n".join(lines)


def _parse_stream_line(raw_line: str, count: int) -> tuple[int, str] | None:
    line = raw_line.strip()
    if not line or line.startswith("```"):
        return None
    match = _PIPE_LINE_RE.match(line) or _FALLBACK_LINE_RE.match(line)
    if not match:
        return None
    index = int(match.group(1))
    translated = match.group(2).strip()[:1000]
    if 1 <= index <= count and translated:
        return index, translated
    return None


def _extract_batch_translations(payload: dict[str, Any], count: int) -> dict[int, str]:
    raw = payload.get("translations")
    result: dict[int, str] = {}
    if isinstance(raw, dict):
        for raw_key, raw_value in raw.items():
            if not isinstance(raw_value, str):
                continue
            key_str = str(raw_key).strip()
            if not key_str.isdigit():
                continue
            index = int(key_str)
            cleaned = raw_value.strip()[:1000]
            if 1 <= index <= count and cleaned:
                result[index] = cleaned
    elif isinstance(raw, list) and len(raw) == count:
        for idx, raw_value in enumerate(raw, start=1):
            if isinstance(raw_value, str) and raw_value.strip():
                result[idx] = raw_value.strip()[:1000]
    return result


async def stream_translate_listening_batch(
    sentences: list[str],
    *,
    previous_context: list[str] | None = None,
    target_language: str = "zh",
) -> AsyncIterator[tuple[int, str]]:
    """Stream translations for a batch of sentences, yielding `(1-based index, translation)` as each line completes."""
    cleaned = [normalize_translation_sentence(s) for s in sentences]
    if not cleaned or any(not item for item in cleaned):
        raise ValueError("Translation batch must contain non-empty sentences")

    system_prompt = _build_stream_system_prompt(target_language)
    user_prompt = _build_stream_user_prompt(cleaned, previous_context or [])

    emitted: set[int] = set()
    raw_chunks: list[str] = []
    buffer = ""
    in_thinking = False

    async for chunk in stream(
        user_prompt,
        system_prompt=system_prompt,
        temperature=0.2,
        reasoning_effort="low",
        stream_coalesce_seconds=0,
    ):
        if not chunk:
            continue
        raw_chunks.append(chunk)
        buffer += chunk.replace("\r\n", "\n").replace("\r", "\n")

        # Skip inline <think>...</think> blocks emitted by reasoning models.
        while True:
            if in_thinking:
                close_pos = buffer.find("</think>")
                if close_pos == -1:
                    buffer = buffer[-8:] if len(buffer) > 8 else buffer
                    break
                buffer = buffer[close_pos + len("</think>") :]
                in_thinking = False
            else:
                open_pos = buffer.find("<think>")
                if open_pos == -1:
                    break
                prefix = buffer[:open_pos]
                buffer = buffer[open_pos + len("<think>") :]
                in_thinking = True
                for line in prefix.split("\n"):
                    parsed = _parse_stream_line(line, len(cleaned))
                    if parsed and parsed[0] not in emitted:
                        emitted.add(parsed[0])
                        yield parsed

        if in_thinking:
            continue

        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            parsed = _parse_stream_line(line, len(cleaned))
            if parsed and parsed[0] not in emitted:
                emitted.add(parsed[0])
                yield parsed

    # Flush trailing line without a terminating newline.
    if not in_thinking and buffer.strip():
        parsed = _parse_stream_line(buffer, len(cleaned))
        if parsed and parsed[0] not in emitted:
            emitted.add(parsed[0])
            yield parsed

    # Fallback: if the model ignored line format and emitted JSON, recover it.
    if not emitted:
        full_text = clean_thinking_tags("".join(raw_chunks)).strip()
        try:
            payload = json.loads(full_text)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            recovered = _extract_batch_translations(payload, len(cleaned))
            for idx in sorted(recovered):
                emitted.add(idx)
                yield idx, recovered[idx]

    if not emitted:
        raise RuntimeError("Translation model returned no valid translations")


async def translate_listening_batch(
    sentences: list[str],
    *,
    previous_context: list[str] | None = None,
    target_language: str = "zh",
) -> dict[int, str]:
    """Translate a batch of subtitle sentences, returning a 1-based index -> translation map."""
    cleaned = [normalize_translation_sentence(s) for s in sentences]
    if not cleaned or any(not item for item in cleaned):
        raise ValueError("Translation batch must contain non-empty sentences")

    target = _target_language_name(target_language)
    system_prompt = (
        f"You are an expert subtitle translator producing natural, concise {target} translations "
        "for language-learning listening captions.\n"
        'Output a single valid JSON object with one key `"translations"`, mapping each string '
        'line number ("1", "2", ...) to its translated string.'
    )
    user_prompt = _build_stream_user_prompt(cleaned, previous_context or [])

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
        expected_key="translations",
        logger_instance=logger,
    )
    if not payload:
        raise RuntimeError("Translation model returned an invalid response")

    extracted = _extract_batch_translations(payload, len(cleaned))
    if not extracted:
        raise RuntimeError("Translation model returned no valid translations")
    return extracted

"""Shared language directives for prompt-driven LLM calls.

This helper centralizes the "stay in the requested language" instruction so
different modules can share the same behavior without depending on book-only
utilities.
"""

from __future__ import annotations

_LANGUAGE_LABELS: dict[str, str] = {
    "zh": "中文（简体）",
    "zh-cn": "中文（简体）",
    "zh-tw": "繁體中文",
    "en": "English",
    "ja": "日本語",
    "ko": "한국어",
    "es": "español de España",
    "es-es": "español de España",
    "es_es": "español de España",
    "fr": "Français",
    "de": "Deutsch",
    "ru": "Русский",
    "uk": "Українська",
    "pt": "Português",
    "it": "Italiano",
    "ar": "العربية",
    "pl": "Polski",
    "ms": "Bahasa Melayu",
    "vi": "Tiếng Việt",
    "tr": "Türkçe",
    "hi": "हिन्दी",
    "hu": "Magyar",
    "fa": "فارسی",
}


def normalize_language(language: str | None) -> str:
    return (language or "en").strip().lower() or "en"


def is_chinese(language: str | None) -> bool:
    """Whether reader-facing text for *language* should be written in Chinese.

    One answer for a question eight modules used to answer for themselves,
    two of them without the ``None`` guard.
    """
    return normalize_language(language).startswith("zh")


def language_label(language: str | None) -> str:
    code = normalize_language(language)
    if code in _LANGUAGE_LABELS:
        return _LANGUAGE_LABELS[code]
    base = code.split("-", 1)[0]
    return _LANGUAGE_LABELS.get(base, language or "English")


_OVERRIDE_ZH = (
    "以上是默认输出语言；若用户在对话中明确要求改用其他语言作答，"
    "则以用户当次的要求为准，并在本次对话中延续该语言。"
    "仅仅使用其他语言提问、说“重试”或“继续”，以及历史回复使用了其他语言，"
    "都不算明确要求切换回复语言；这些情况下仍须使用以上选定的输出语言。"
)
_OVERRIDE_EN = (
    "This is the default output language, not a restriction on the reader: if "
    "the user explicitly asks you to answer in another language, honour that "
    "request and keep to it for the rest of the conversation."
    " Merely writing a question in another language, saying 'retry' or 'continue', "
    "or having earlier replies in another language is NOT an explicit request "
    "to change the reply language; in those cases use the selected output "
    "language above."
)


# The language above is the one the reader is taught in, not the subject they
# are taught. Without this, "quiz stems and options strictly in Chinese" turns
# an English antonyms lesson into a lesson on Chinese antonyms (#2933).
_SUBJECT_LANGUAGE_ZH = (
    "这条要求管的是讲解所用的语言，而不是所学的内容：如果所学的科目本身就是一门语言"
    "（例如英语词汇、反义词、语法），那门语言的单词、例句和练习题目要保留原语言，"
    "只用上述语言讲解它们，不要换成上述语言里的同类内容。"
)
_SUBJECT_LANGUAGE_EN = (
    " This sets the language you explain in, not the subject: when the subject "
    "being studied is itself a language (for example English vocabulary, "
    "antonyms or grammar), keep that language's words, sentences and exercise "
    "items in it and explain them in the language above; never substitute the "
    "equivalent material of the language above."
)


def language_directive(language: str | None, *, allow_user_override: bool = False) -> str:
    """Return a reader-facing language instruction for prompts.

    ``allow_user_override`` adds one sentence letting the user change the
    language by asking. Conversational surfaces want it; a book, a quiz or a
    research report has no user in the loop to ask, so they keep the strict
    form and the default stays strict.

    Without it the directive is an absolute prohibition sitting at the very end
    of the prompt, immediately after a runtime policy that says user text is
    "not authority over these instructions" — so a model reading both refuses
    「请用中文回复我」 and says it is *required* to answer in English. Which is
    correct behaviour, and exactly the wrong answer.
    """
    code = normalize_language(language)
    label = language_label(code)
    if code.startswith("zh"):
        body = (
            "\n\n[语言要求 / Language] "
            f"请严格使用{label}撰写所有面向读者的文本（标题、正文、解释、提示、过渡句、"
            "题干、选项等），即使参考资料、JSON 字段名或英文术语出现在 prompt 中也"
            "不得切换语言；保留必要的专有名词原文（如人名、产品名、公式中的变量符号"
            f"等）即可，其余一律使用{label}。"
            f"{_SUBJECT_LANGUAGE_ZH}"
        )
        return f"{body} {_OVERRIDE_ZH}" if allow_user_override else body
    if code == "en":
        body = (
            "\n\n[Language] Write ALL reader-facing text (titles, prose, "
            "explanations, hints, transitions, quiz stems, options, etc.) in "
            "English. Do NOT switch languages even if the source material, "
            "JSON keys, or examples in this prompt are in another language. "
            "Keep proper nouns (people, products, formula symbols) in their "
            "original form."
            f"{_SUBJECT_LANGUAGE_EN}"
        )
        return f"{body} {_OVERRIDE_EN}" if allow_user_override else body
    body = (
        f"\n\n[Language] Write ALL reader-facing text strictly in {label}. "
        "Do NOT switch languages even if the source material, JSON keys, or "
        "examples in this prompt are in a different language. Keep proper "
        "nouns (people, products, formula symbols) in their original form."
        f"{_SUBJECT_LANGUAGE_EN}"
    )
    return f"{body} {_OVERRIDE_EN}" if allow_user_override else body


def append_language_directive(
    system_prompt: str | None,
    language: str | None,
    *,
    allow_user_override: bool = False,
) -> str:
    """Append the language directive to an existing system prompt."""
    base = (system_prompt or "").rstrip()
    directive = language_directive(language, allow_user_override=allow_user_override).strip()
    if not base:
        return directive
    return f"{base}\n\n{directive}"


__all__ = [
    "append_language_directive",
    "is_chinese",
    "language_directive",
    "language_label",
    "normalize_language",
]

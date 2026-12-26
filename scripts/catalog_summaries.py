"""Shared, offline checks for the public EduHub and Projects cards."""

import os
import re

LOCALES = {"zh", "zh-cn", "zh-tw", "ja", "es", "fr", "ar", "ru", "hi", "pt", "th", "pl"}


def validate_summary(data: dict, chinese_key: str) -> None:
    """Reject missing or clearly non-English defaults. Reviewers check meaning."""
    text = data.get("summary")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Provide a non-empty English 'summary' for the catalog")
    # Exclude links, allow named entities and examples in other scripts.
    prose = re.sub(r"https?://\S+", "", text)
    words = re.findall(r"[A-Za-z]+", prose)
    if not words or sum(map(len, words)) * 2 < sum(c.isalpha() for c in prose):
        raise ValueError("Write 'summary' in English and put translations in 'summaries'")
    if os.environ.get("CHECK_CATALOG_LANGUAGE") == "1":
        # Use the bundled offline model. Short titles and technical terms can
        # be ambiguous, so only block a confident non-English classification.
        from fast_langdetect import detect

        prediction = detect(" ".join(prose.split()), low_memory=True)
        threshold = 0.80 if len(words) < 5 else 0.50
        if prediction["lang"] != "en" and prediction["score"] >= threshold:
            raise ValueError(
                f"'summary' looks like {prediction['lang']!r}. Provide an English "
                "description and put the original in 'summaries'."
            )
    if chinese_key in data and (
        not isinstance(data[chinese_key], str) or not data[chinese_key].strip()
    ):
        raise ValueError(f"'{chinese_key}' must be non-empty when provided")
    translations = data.get("summaries", {})
    if not isinstance(translations, dict):
        raise ValueError("'summaries' must map locale keys to translated descriptions")
    for locale, value in translations.items():
        if locale not in LOCALES or not isinstance(value, str) or not value.strip():
            raise ValueError(f"Invalid 'summaries' entry for {locale!r}")
    if "zh" in translations and chinese_key in data:
        raise ValueError(f"Use only one of 'summaries.zh' and '{chinese_key}'")

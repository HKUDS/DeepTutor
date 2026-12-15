"""Ground an English selection and cache its Chinese translation in this article."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

from deeptutor.reading._grounding import grounding_context, selection_range
from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope

from .llm import structured
from .models import ImmersiveTranslation, LanguageArticle, TranslationResult

if TYPE_CHECKING:
    from .storage import LanguageReadingStore

_paragraph_locks: WeakValueDictionary[tuple[asyncio.AbstractEventLoop, Path, str], asyncio.Lock] = (
    WeakValueDictionary()
)

_PARAGRAPH_PROMPT = """Translate each indexed English paragraph into natural, idiomatic simplified
Chinese for a bilingual reader. Read the whole passage for context, keep names, voice, facts and
references consistent, and phrase each paragraph as fluent Chinese prose. Do not merge, omit,
explain or divide paragraphs. Return only {"paragraphs":[{"index":0,"translation":"..."}]}
covering exactly the source indices in order."""


async def translate_paragraphs(
    store: LanguageReadingStore, article: LanguageArticle
) -> ImmersiveTranslation:
    key = (asyncio.get_running_loop(), store.db_path, article.article_id)
    async with _paragraph_locks.setdefault(key, asyncio.Lock()):
        cached = await asyncio.to_thread(store.immersive_translation, article.article_id)
        if cached is not None:
            return cached
        # Stored passages use this exact separator in both the reader and the splitter.
        paragraphs = article.content.split("\n\n")
        with task_llm_scope(TaskKind.READING_TRANSLATION):
            result = await structured(
                _PARAGRAPH_PROMPT,
                {
                    "title": article.title,
                    "paragraphs": [{"index": i, "text": p} for i, p in enumerate(paragraphs)],
                },
                lambda data: ImmersiveTranslation.model_validate(
                    data, context={"paragraph_count": len(paragraphs)}
                ),
                max_tokens=6500,
            )
        return await asyncio.to_thread(store.save_immersive_translation, article.article_id, result)


_PROMPT = """Explain the selected English in its supplied context in simplified Chinese.
For a word, use {"kind":"word","translation":"...","pos":"...","note":"..."}.
For a short expression, use the same fields with kind "phrase". Give the contextual
Chinese meaning, part of speech and a brief usage note. For a whole sentence or longer
selection, use {"kind":"sentence","translation":"...","note":"..."} with a natural
Chinese translation. Include a note only when it helps explain the structure or an idiom.
Return only JSON."""


async def translate(
    store: LanguageReadingStore, article: LanguageArticle, selection: str, context_sentence: str
) -> TranslationResult:
    selection = selection.strip()
    if selection_range(article.content, selection) is None:
        raise ValueError("Select text from this article.")
    sentence = context_sentence.strip()
    if (
        not sentence
        or selection_range(sentence, selection) is None
        or selection_range(article.content, sentence) is None
    ):
        sentence = grounding_context(article.content, selection, max_chars=1200)
    # Two uses of the same word may have different senses in the same article.
    key = " ".join(selection.split()) + "\0" + sentence
    cached = await asyncio.to_thread(store.translation, article.article_id, key)
    if cached is not None:
        return cached
    with task_llm_scope(TaskKind.READING_TRANSLATION):
        result = await structured(
            _PROMPT,
            {
                "selection": selection,
                "context_sentence": sentence,
                "surrounding_context": grounding_context(article.content, sentence),
            },
            TranslationResult.model_validate,
            max_tokens=1800,
        )
    return await asyncio.to_thread(
        store.cache_translation, article.article_id, key, selection, result
    )

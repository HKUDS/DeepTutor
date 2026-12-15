"""Answer an article question using the original passage and its own conversation."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

from deeptutor.reading._grounding import selection_range
from deeptutor.services.llm import complete

from .llm import SOURCE_RULE
from .models import ChatMessage, LanguageArticle, ModelUnavailable

if TYPE_CHECKING:
    from .storage import LanguageReadingStore


async def ask(
    store: LanguageReadingStore, article: LanguageArticle, question: str, quoted_text: str | None
) -> list[ChatMessage]:
    if quoted_text and selection_range(article.content, quoted_text) is None:
        raise ValueError("The quoted text must come from this article.")
    history = await asyncio.to_thread(store.chat_history, article.article_id)
    prompt = json.dumps(
        {
            "title": article.title,
            "article": article.content,
            "history": [m.model_dump(include={"role", "content", "quoted_text"}) for m in history],
            "quoted_text": quoted_text,
            "question": question,
        },
        ensure_ascii=False,
    )
    try:
        reply = await complete(
            prompt=prompt,
            system_prompt=(
                "Help an English learner understand this article. Address their current question "
                "and quotation using the passage and conversation. Explain in simplified Chinese "
                "and cite the original English when useful. Say when the text does not tell us. "
                + SOURCE_RULE
            ),
            max_tokens=2200,
            max_retries=0,
        )
    except Exception as exc:
        raise ModelUnavailable("The reading model is unavailable. Please try again.") from exc
    if not reply.strip():
        raise ModelUnavailable("The reading model returned an empty reply. Please try again.")
    return await asyncio.to_thread(
        store.append_exchange,
        article.article_id,
        question,
        quoted_text,
        reply.strip(),
        after=history[-1].message_id if history else None,
    )

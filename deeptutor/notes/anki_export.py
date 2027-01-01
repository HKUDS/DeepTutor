"""Adapt notebook flashcards to the shared Anki text format."""

from __future__ import annotations

from typing import Any

from deeptutor.co_writer.storage import CoWriterDocument, CoWriterStorage
from deeptutor.notes.review import page_cards
from deeptutor.services.anki import (
    ANKI_HEADERS,
    deck_name,
    markdown_to_anki_html,
    note_tags,
    render_anki_export,
)

__all__ = [
    "ANKI_HEADERS",
    "cards_from_document",
    "cards_from_storage",
    "deck_name",
    "markdown_to_anki_html",
    "note_tags",
    "render_anki_export",
]


def cards_from_document(doc: CoWriterDocument) -> list[dict[str, Any]]:
    """Return flashcards from one note, skipping malformed blocks.

    Args:
        doc: Loaded notebook page.

    Returns:
        Cards in ``page_cards`` order.
    """
    return list(page_cards(doc))


def cards_from_storage(storage: CoWriterStorage) -> list[dict[str, Any]]:
    """Return flashcards from every note in the active workspace.

    Args:
        storage: Per-user notebook store.

    Returns:
        Cards grouped by the store's document list order.
    """
    cards: list[dict[str, Any]] = []
    for summary in storage.list_documents():
        if summary.archived:
            continue
        doc = storage.load_document(summary.id)
        if doc is None:
            continue
        cards.extend(page_cards(doc))
    return cards

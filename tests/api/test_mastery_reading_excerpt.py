"""Reading-sourced Mastery Path generation uses the configured excerpt budget."""

from __future__ import annotations

import asyncio

from deeptutor.api.routers import mastery_path
from deeptutor.config.settings import limits


def test_generate_from_reading_forwards_configured_excerpt(monkeypatch) -> None:
    captured: list[list[dict[str, str]]] = []

    async def fake_generate_modules(_book_id: str, records_data: list[dict[str, str]]):
        captured.append(records_data)
        return {"status": "ok"}

    monkeypatch.setattr(mastery_path, "_validate_book_id", lambda _book_id: None)
    monkeypatch.setattr(mastery_path, "_generate_modules", fake_generate_modules)
    from deeptutor.reading import knowledge_capture

    monkeypatch.setattr(
        knowledge_capture,
        "mastery_source_records",
        lambda _workspace_id, **_kwargs: [
            {"id": "m1", "type": "reading", "title": "Book", "output": "x" * 5000}
        ],
    )

    result = asyncio.run(
        mastery_path.generate_from_reading(
            "bk_test",
            mastery_path.GenerateFromReadingRequest(workspace_id="ws1", material_ids=[]),
        )
    )

    assert result == {"status": "ok"}
    excerpt_limit = limits.topic_generation.max_source_excerpt
    assert excerpt_limit > 500
    assert len(captured[0][0]["output"]) == excerpt_limit

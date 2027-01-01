from __future__ import annotations

from deeptutor.book.context import build_book_context, normalize_book_references
from deeptutor.book.models import (
    Block,
    BlockStatus,
    BlockType,
    Book,
    Chapter,
    Page,
    PageStatus,
    Spine,
)


class FakeBookStorage:
    def __init__(self) -> None:
        self.book = Book(
            id="book-1",
            title="Fourier Notes",
            description="A compact guide",
            language="en",
        )
        self.spine = Spine(
            book_id="book-1",
            chapters=[
                Chapter(
                    id="ch-1",
                    title="Signals",
                    summary="Signals are decomposed into bases.",
                    learning_objectives=["Define a signal", "Explain basis functions"],
                )
            ],
            exploration_summary="The source material emphasizes intuition.",
        )
        self.page = Page(
            id="page-1",
            book_id="book-1",
            chapter_id="ch-1",
            title="Signal Basics",
            learning_objectives=["Understand time and frequency domains"],
            status=PageStatus.READY,
            blocks=[
                Block(
                    type=BlockType.TEXT,
                    status=BlockStatus.READY,
                    title="Intro",
                    payload={
                        "body": "A signal maps time to values. <think>hidden reasoning</think>",
                    },
                ),
                Block(
                    type=BlockType.SECTION,
                    status=BlockStatus.READY,
                    title="Core idea",
                    payload={
                        "intro": "We compare signals with reusable patterns.",
                        "subsections": [
                            {
                                "heading": "Basis",
                                "body": "A basis lets us rebuild complex signals.",
                            }
                        ],
                        "key_takeaway": "A coefficient measures alignment.",
                    },
                ),
                Block(
                    type=BlockType.CODE,
                    status=BlockStatus.READY,
                    title="Demo",
                    payload={
                        "language": "python",
                        "explanation": "Sample a sine wave.",
                        "code": "print('sample')\n" * 200,
                    },
                ),
                Block(
                    type=BlockType.INTERACTIVE,
                    status=BlockStatus.READY,
                    title="Widget",
                    payload={
                        "description": "Drag frequency to see phase changes.",
                        "code": {"content": "<html>" + ("x" * 5000) + "</html>"},
                    },
                ),
                Block(
                    type=BlockType.QUIZ,
                    status=BlockStatus.ERROR,
                    title="Check",
                    error="provider timeout",
                ),
            ],
        )

    def load_book(self, book_id: str) -> Book | None:
        return self.book if book_id == "book-1" else None

    def load_spine(self, book_id: str) -> Spine | None:
        return self.spine if book_id == "book-1" else None

    def load_page(self, book_id: str, page_id: str) -> Page | None:
        return self.page if book_id == "book-1" and page_id == "page-1" else None


def test_normalize_book_references_merges_and_filters() -> None:
    refs = normalize_book_references(
        [
            {"book_id": "book-1", "page_ids": ["page-1", "page-1", "page-2"]},
            {"book_id": "", "page_ids": ["x"]},
            {"book_id": "book-1", "page_ids": ["page-3"]},
            {"book_id": "book-2", "page_ids": "bad"},
        ]
    )

    assert [ref.model_dump() for ref in refs] == [
        {"book_id": "book-1", "page_ids": ["page-1", "page-2", "page-3"]}
    ]


def test_normalize_book_references_keeps_empty_page_ids() -> None:
    """Empty page_ids means 'whole book' — ref must be kept for book_id resolution."""
    refs = normalize_book_references([{"book_id": "book-1", "page_ids": []}])

    assert len(refs) == 1
    assert refs[0].book_id == "book-1"
    assert refs[0].page_ids == []


def test_build_book_context_serializes_readable_page_content() -> None:
    result = build_book_context(
        [{"book_id": "book-1", "page_ids": ["page-1"]}],
        storage=FakeBookStorage(),  # type: ignore[arg-type]
        max_chars=8000,
        block_char_limit=1500,
    )

    assert result.references == [{"book_id": "book-1", "page_ids": ["page-1"]}]
    assert result.warnings == []
    assert "# Book: Fourier Notes" in result.text
    assert "Chapter: Signals" in result.text
    assert "A signal maps time to values." in result.text
    assert "hidden reasoning" not in result.text
    assert "A basis lets us rebuild complex signals." in result.text
    assert "Code (python):" in result.text
    assert "...[truncated]" in result.text
    assert "Drag frequency to see phase changes." in result.text
    assert "<html>" not in result.text
    assert "Status: error" in result.text
    assert "provider timeout" in result.text


def test_build_book_context_reports_missing_refs() -> None:
    result = build_book_context(
        [{"book_id": "missing", "page_ids": ["page-1"]}],
        storage=FakeBookStorage(),  # type: ignore[arg-type]
    )

    assert result.text == ""
    assert result.warnings == ["book_not_found:missing"]


def test_book_sections_follow_resolved_pages_and_share_the_text_budget(tmp_path) -> None:
    from deeptutor.book.storage import BookStorage
    from deeptutor.services.path_service import PathService

    storage = BookStorage(path_service=PathService(workspace_root=tmp_path))
    for book_id in ("first", "empty", "last"):
        storage.save_book(Book(id=book_id, title=book_id))
        if book_id != "empty":
            storage.save_page(Page(id="p", book_id=book_id, title=book_id * 30))
    refs = [{"book_id": key, "page_ids": ["p"]} for key in ("first", "empty", "last")]

    full = build_book_context(refs, storage=storage)
    assert full.references == refs
    assert full.warnings == ["page_not_found:empty:p"]
    assert list(full.sections) == ["first", "last"]
    assert full.sections["last"].startswith("# Book: last")
    assert "\n\n---\n\n".join(full.sections.values()) == full.text

    clipped = build_book_context(refs, storage=storage, max_chars=100)
    assert list(clipped.sections) == ["first"]
    assert clipped.sections["first"] == clipped.text
    assert clipped.text.endswith("...[truncated]")
    assert len(clipped.text) <= 100

    limit = len(full.sections["first"]) + 100
    partial = build_book_context(refs, storage=storage, max_chars=limit)
    assert partial.sections["first"] == full.sections["first"]
    assert partial.sections["last"].endswith("...[truncated]")
    assert "\n\n---\n\n".join(partial.sections.values()) == partial.text
    assert len(partial.text) <= limit

    # Cutting between sources must not leave a partial Markdown rule.
    boundary = build_book_context(refs, storage=storage, max_chars=len(full.sections["first"]) + 43)
    assert list(boundary.sections) == ["first"]
    assert boundary.text == boundary.sections["first"]
    assert boundary.text.startswith(full.sections["first"])

    tiny = build_book_context(refs, storage=storage, max_chars=8)
    assert not tiny.sections
    assert len(tiny.text) <= 8

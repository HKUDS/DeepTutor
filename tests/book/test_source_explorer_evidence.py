"""The explorer must keep the evidence the RAG result actually returned.

Before this, every chunk was reduced to the 200-character ``content`` preview,
lost its ``chunk_id`` and page metadata, and shared the source file path as
both ids. A spine built from 200-char previews cannot see a book's contents
page, so "same chapters as the original" was not a solvable requirement.
"""

from __future__ import annotations

from deeptutor.book.agents.source_explorer import (
    _coerce_source_outline,
    _ensure_structure_query,
    _source_chunk_from_rag_source,
)


def test_rag_source_keeps_full_evidence_chunk_id_and_page() -> None:
    src = {
        "title": "An Illustrated Guide to AI Agents",
        "content": "Book Structure\n\nThe book is divided into two parts:\n\nChapters 2 and 3",
        "evidence_text": (
            "Book Structure\n\nPart 1 ... Chapter 1 Introduction ... "
            "Chapter 10 Code Agents and Code LLMs"
        ),
        "chunk_id": "node-17",
        "source": "/kb/raw/book.pdf",
        "page": 9,
        "page_index": 8,
        "score": 0.42,
    }

    chunk = _source_chunk_from_rag_source(src, kb_name="kb", query="toc", index=0)

    assert chunk.text.startswith("Book Structure")
    assert "Chapter 10" in chunk.text, "must read evidence_text, not the 200-char preview"
    assert chunk.chunk_id == "node-17"
    assert chunk.ref == "/kb/raw/book.pdf", "ref still names the document for KB-health matching"
    assert chunk.query == "toc"
    assert chunk.score == 0.42
    assert chunk.metadata["page"] == 9
    assert chunk.metadata["page_index"] == 8
    assert chunk.metadata["title"] == "An Illustrated Guide to AI Agents"


def test_chunks_from_one_file_get_distinct_ids_but_keep_the_document_ref() -> None:
    first = _source_chunk_from_rag_source(
        {"chunk_id": "node-a", "source": "/kb/raw/book.pdf", "content": "one"},
        kb_name="kb",
        query="q",
        index=0,
    )
    second = _source_chunk_from_rag_source(
        {"chunk_id": "node-b", "source": "/kb/raw/book.pdf", "content": "two"},
        kb_name="kb",
        query="q",
        index=1,
    )

    assert first.chunk_id != second.chunk_id
    assert first.ref == second.ref == "/kb/raw/book.pdf"


def test_falls_back_to_content_when_no_full_text_is_available() -> None:
    chunk = _source_chunk_from_rag_source(
        {"content": "only a preview", "source": "/kb/raw/book.pdf"},
        kb_name="kb",
        query="q",
        index=3,
    )
    assert chunk.text == "only a preview"
    assert chunk.chunk_id == "kb#3"


def test_explicit_outlines_are_parsed_but_not_invented() -> None:
    items = _coerce_source_outline(
        [
            "Chapter 1. Introduction",
            {"title": "Chapter 2. LLMs", "anchor": "p. 50"},
            {"title": "  "},
            42,
            "Chapter 1. Introduction",
        ]
    )

    assert [item.title for item in items] == ["Chapter 1. Introduction", "Chapter 2. LLMs"]
    assert items[1].anchor == "p. 50"
    assert _coerce_source_outline("not a list") == []
    assert _coerce_source_outline({"title": "should not wrap a dict"}) == []


def test_the_sweep_keeps_a_query_for_the_source_structure() -> None:
    queries = ["linear maps", "eigenvalues"]
    ensured = _ensure_structure_query(queries, "Linear Algebra", limit=8)

    assert ensured[:-1] == queries
    assert ensured[-1] == "Linear Algebra table of contents chapter list"

    # Already present: leave the curated queries untouched.
    assert _ensure_structure_query(
        [*queries, "book table of contents"], "Linear Algebra", limit=8
    ) == [*queries, "book table of contents"]


def test_the_structure_query_replaces_the_last_query_at_the_cap() -> None:
    queries = ["q1", "q2", "q3"]
    ensured = _ensure_structure_query(queries, "Linear Algebra", limit=3)

    assert len(ensured) == 3
    assert ensured[-1] == "Linear Algebra table of contents chapter list"
    assert "q3" not in ensured

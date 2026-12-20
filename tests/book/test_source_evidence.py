"""The post-spine evidence pack: built from the chapter's own page range.

Regression backdrop: after the spine finally matched the PDF's bookmarks,
block generation still wrote from the pre-spine 33-chunk exploration sweep.
Chapter 2's anchors pointed at the index (p.579/578/560) and chapter 4.
"""

from __future__ import annotations

import json

import pytest

from deeptutor.book.blocks._rag_helpers import optional_rag_lookup
from deeptutor.book.blocks.base import BlockContext
from deeptutor.book.models import (
    Block,
    BlockType,
    Chapter,
    ExplorationReport,
    Page,
    SourceAnchor,
    SourceChunk,
    SourceOutlineItem,
    SourceSection,
)
from deeptutor.book.source_evidence import (
    build_chapter_evidence,
    inline_page_violations,
    page_texts_from_docstore,
    query_terms,
    rank_evidence_items,
    verify_citations,
)

PAGE_10 = (
    "Self-attention relates each token to other tokens. A query is compared "
    "with every key. The softmax weights are applied to the values. "
    "This is the core of the transformer block."
)
PAGE_11 = (
    "KV caching stores the keys and values of previous tokens so the model "
    "does not recompute them on every step. It is an inference-time optimisation."
)


def _chapter(*, page_start: int = 10, page_end: int = 11) -> Chapter:
    return Chapter(
        id="ch_test",
        title="2. Large Language Models",
        source_page_start=page_start,
        source_page_end=page_end,
        source_sections=[
            SourceSection(title="Attention", page=10, page_end=10),
            SourceSection(title="KV caching", page=11, page_end=11),
        ],
    )


def _evidence():
    return build_chapter_evidence(
        book_id="bk_test",
        chapter=_chapter(),
        page_texts={10: PAGE_10, 11: PAGE_11},
        kb_name="kb_test",
    )


def test_evidence_pack_comes_from_the_chapter_page_range() -> None:
    evidence = _evidence()
    assert evidence.page_start == 10 and evidence.page_end == 11
    assert {item.page for item in evidence.items} == {10, 11}
    assert all(10 <= item.page <= 11 for item in evidence.items)
    assert evidence.page_texts["10"] == " ".join(PAGE_10.lower().split())
    assert evidence.coverage["pages_with_text"] == 2
    # each item belongs to the source section heading from the outline
    assert any(item.heading == "Attention" for item in evidence.items)


def test_cjk_query_terms_are_bigrams_not_one_long_token() -> None:
    terms = query_terms("注意力机制与上下文窗口")
    assert "注意" in terms and "机制" in terms and "窗口" in terms
    # An old str.split() would produce the whole clause as ONE token.
    assert "注意力机制与上下文窗口" not in terms


def test_ranking_is_within_this_chapter_and_understands_chinese() -> None:
    chapter = Chapter(
        id="ch_zh",
        title="注意力",
        source_page_start=10,
        source_page_end=11,
    )
    evidence = build_chapter_evidence(
        book_id="bk",
        chapter=chapter,
        page_texts={
            10: "注意力机制通过查询、键和值计算权重。上下文窗口决定模型能读多少 token。",
            11: "训练大语言模型需要大量计算。混合专家提升效率。",
        },
    )
    hits = rank_evidence_items(evidence, "注意力机制 上下文窗口", limit=4)
    assert hits and hits[0].page == 10
    assert all(item.page in (10, 11) for item in hits)


def test_citation_quote_must_be_verbatim_on_its_claimed_page() -> None:
    evidence = _evidence()
    quote = "A query is compared with every key."
    assert verify_citations(evidence, [{"page": 10, "quote": quote}]) == []

    wrong_page = verify_citations(evidence, [{"page": 11, "quote": quote}])
    assert wrong_page and "not found" in wrong_page[0]

    outside = verify_citations(
        evidence, [{"page": 99, "quote": "This is the core of the transformer block."}]
    )
    assert outside and "outside chapter range" in outside[0]

    short = verify_citations(evidence, [{"page": 10, "quote": "attention"}])
    assert short and "too short" in short[0]

    assert verify_citations(evidence, []) == ["no citations: the body has no page/quote evidence"]


def test_inline_page_markers_outside_the_chapter_are_rejected() -> None:
    evidence = _evidence()
    assert inline_page_violations("The block is real [p.10].", evidence) == []
    bad = inline_page_violations("This is from the index [p.579].", evidence)
    assert bad and "p.579" in bad[0]


def test_page_texts_from_docstore_merges_overlaps_and_ignores_non_paged_docs(tmp_path) -> None:
    payload = {
        "docstore/data": {
            "a": {
                "__data__": {
                    "text": "Hello world of agents.",
                    "metadata": {"page": 10, "document_key": "book.pdf"},
                    "start_char_idx": 0,
                }
            },
            "b": {
                "__data__": {
                    "text": "world of agents. And more.",
                    "metadata": {"page": 10, "document_key": "book.pdf"},
                    "start_char_idx": 6,
                }
            },
            "c": {
                "__data__": {
                    "text": "An unrelated other document.",
                    "metadata": {"page": 10, "document_key": "other.pdf"},
                    "start_char_idx": 0,
                }
            },
            "d": {
                "__data__": {
                    "text": "cookbook text without a page",
                    "metadata": {"file_name": "cookbook.md"},
                }
            },
            "e": {
                "__data__": {
                    "text": "not in our page range",
                    "metadata": {"page": 99, "document_key": "book.pdf"},
                }
            },
        }
    }
    (tmp_path / "docstore.json").write_text(json.dumps(payload), encoding="utf-8")
    pages = page_texts_from_docstore(tmp_path, page_start=10, page_end=11)
    assert set(pages) == {10}
    # overlap merged, not duplicated; other doc and cookbook filtered out
    assert "world of agents. And more." in pages[10]
    assert pages[10].count("world of agents.") == 1
    assert "other document" not in pages[10]


@pytest.mark.asyncio
async def test_exploration_sweep_cannot_beat_chapter_evidence() -> None:
    evidence = _evidence()
    chapter = _chapter()
    page = Page(id="pg_test", book_id="bk_test", chapter_id="ch_test")
    block = Block(type=BlockType.SECTION)
    ctx = BlockContext(
        book_id="bk_test",
        chapter=chapter,
        page=page,
        block=block,
        language="zh",
        knowledge_bases=["kb_test"],
        exploration=ExplorationReport(
            chunks=[
                SourceChunk(
                    kb_name="kb_test",
                    source="kb",
                    ref="index",
                    text="INDEX PAGE with attention and query words — chapter 10",
                )
            ]
        ),
        chapter_evidence=evidence,
    )
    lookup = await optional_rag_lookup(query="attention query", ctx=ctx)
    assert lookup.used
    assert "p.10" in lookup.text
    assert "INDEX PAGE" not in lookup.text
    assert all(anchor.page in (10, 11) for anchor in lookup.anchors)


@pytest.mark.asyncio
async def test_no_evidence_pack_keeps_the_legacy_path_only_for_unpaged_books() -> None:
    chapter = Chapter(id="ch_old", title="Old chapter")  # no source page range
    page = Page(id="pg_old", book_id="bk_old", chapter_id="ch_old")
    block = Block(type=BlockType.SECTION)
    ctx = BlockContext(
        book_id="bk_old",
        chapter=chapter,
        page=page,
        block=block,
        chapter_evidence=None,
        exploration=ExplorationReport(
            chunks=[SourceChunk(kb_name="kb", source="kb", text="legacy evidence")]
        ),
    )
    lookup = await optional_rag_lookup(query="legacy evidence", ctx=ctx)
    assert lookup.used
    assert "legacy evidence" in lookup.text


def test_apply_source_outline_sets_page_range_and_replaces_empty_manual_anchors() -> None:
    from deeptutor.book.agents.spine_synthesizer import _apply_source_outline

    chapter = Chapter(
        id="ch_1",
        title="draft",
        source_anchors=[
            SourceAnchor(kind="manual", snippet=""),
            SourceAnchor(kind="manual", snippet=""),
            SourceAnchor(kind="manual", snippet=""),
        ],
    )
    outline = [
        SourceOutlineItem(
            title="1. Introduction",
            anchor="p.15",
            page=15,
            page_end=49,
            children=[
                SourceOutlineItem(title="What Is an AI Agent?", page=15, page_end=36),
                SourceOutlineItem(title="Specializations", page=37, page_end=43),
            ],
        )
    ]
    chapters = _apply_source_outline([chapter], outline)
    chapter = chapters[0]
    assert chapter.source_page_start == 15
    assert chapter.source_page_end == 49
    assert [s.title for s in chapter.source_sections] == [
        "What Is an AI Agent?",
        "Specializations",
    ]
    assert chapter.source_anchors[0].kind == "source_outline"
    assert chapter.source_anchors[0].page == 15
    # empty manual placeholders are gone
    assert not [a for a in chapter.source_anchors if a.kind == "manual"]


def test_outline_rows_keep_subheadings_and_page_ranges() -> None:
    from deeptutor.book.source_outline import _outline_items_from_rows

    rows = [
        (1, "Preface", 1),
        (1, "1. One", 10),
        (2, "1.1 First", 11),
        (3, "1.1.1 Detail", 12),
        (2, "1.2 Second", 16),
        (1, "2. Two", 20),
        (2, "2.1 Third", 21),
        (1, "Afterword", 30),
    ]
    items = _outline_items_from_rows(rows, page_count=40)
    assert [i.title for i in items] == ["1. One", "2. Two"]
    assert (items[0].page, items[0].page_end) == (10, 19)
    assert [c.title for c in items[0].children] == ["1.1 First", "1.1.1 Detail", "1.2 Second"]
    assert items[0].children[2].page == 16
    assert (items[1].page, items[1].page_end) == (20, 29)
    assert items[1].children[0].title == "2.1 Third"


@pytest.mark.asyncio
async def test_section_writes_only_with_verified_page_quotes(monkeypatch) -> None:
    from deeptutor.book.blocks import section as section_mod
    from deeptutor.book.blocks.section import SectionGenerator
    from deeptutor.book.models import BlockStatus

    calls: list[dict] = []

    async def fake_llm_json(**kwargs):
        calls.append(kwargs)
        if kwargs.get("expected_key") == "subsections":
            return {
                "intro": "Attention, from the source.",
                "subsections": [
                    {
                        "heading": "Attention",
                        "role": "core",
                        "focus": "How self-attention compares a query with every key.",
                        "target_words": 200,
                    }
                ],
                "key_takeaway": "Attention compares queries with keys.",
            }
        return {
            "body": "### Attention\n\nSelf-attention relates each token to other tokens. [p.10]",
            "citations": [
                {"page": 10, "quote": "Self-attention relates each token to other tokens."}
            ],
            "extensions": [],
        }

    monkeypatch.setattr(section_mod, "llm_json", fake_llm_json)

    block = Block(
        type=BlockType.SECTION,
        params={"focus": "Attention", "role": "core", "target_words": 200},
    )
    ctx = BlockContext(
        book_id="bk_test",
        chapter=_chapter(),
        page=Page(id="pg_test", book_id="bk_test", chapter_id="ch_test"),
        block=block,
        language="zh",
        knowledge_bases=["kb_test"],
        chapter_evidence=_evidence(),
    )
    await SectionGenerator().generate(ctx)
    assert block.status == BlockStatus.READY
    entry = block.payload["subsections"][0]
    assert entry["citations"][0]["page"] == 10
    assert any(a.page == 10 and a.quote for a in block.source_anchors)
    assert block.metadata.get("grounded") is True
    assert len(calls) == 2  # outline + one subsection writer


@pytest.mark.asyncio
async def test_section_fails_loudly_when_citations_do_not_verify(monkeypatch) -> None:
    from deeptutor.book.blocks import section as section_mod
    from deeptutor.book.blocks.section import SectionGenerator
    from deeptutor.book.models import BlockStatus

    calls: list[dict] = []

    async def fake_llm_json(**kwargs):
        calls.append(kwargs)
        if kwargs.get("expected_key") == "subsections":
            return {
                "intro": "Attention.",
                "subsections": [
                    {
                        "heading": "Attention",
                        "role": "core",
                        "focus": "Attention",
                        "target_words": 200,
                    }
                ],
            }
        return {
            "body": "### Attention\n\nA general essay about attention. [p.10]",
            "citations": [{"page": 10, "quote": "this quote is nowhere in the page text"}],
        }

    monkeypatch.setattr(section_mod, "llm_json", fake_llm_json)

    block = Block(
        type=BlockType.SECTION,
        params={"focus": "Attention", "role": "core", "target_words": 200},
    )
    ctx = BlockContext(
        book_id="bk_test",
        chapter=_chapter(),
        page=Page(id="pg_test", book_id="bk_test", chapter_id="ch_test"),
        block=block,
        language="zh",
        knowledge_bases=["kb_test"],
        chapter_evidence=_evidence(),
    )
    await SectionGenerator().generate(ctx)
    assert block.status == BlockStatus.ERROR
    assert "Ungrounded section" in block.error
    assert "not found verbatim" in block.error
    assert len(calls) == 3  # outline + two grounded attempts (one corrective retry)

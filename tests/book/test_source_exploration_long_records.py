"""Long notes and chat answers must reach a book whole.

Each notebook record and chat message used to become one chunk cut at 1,200
characters, so the rest of a long note never reached the book. A record saved
with a summary was worse off: only the summary was read. The final chunk cap
then kept the first 96 chunks in list order, where knowledge-base hits come
first, so a wide sweep could drop every note and conversation.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.book.agents.source_explorer import (
    MAX_REPORT_CHUNKS,
    RECORD_CHUNK_CHARS,
    SourceExplorer,
    _split_text,
)
from deeptutor.book.blocks._rag_helpers import optional_rag_lookup
from deeptutor.book.blocks.base import BlockContext
from deeptutor.book.models import (
    BookInputs,
    BookProposal,
    ChatMessageSnapshot,
    ExplorationReport,
    NotebookRef,
    SourceChunk,
)


def _prose(label: str, chars: int) -> str:
    """Unique sentences, so a missing stretch cannot hide behind a repeat."""
    sentences: list[str] = []
    size = 0
    while size < chars:
        sentence = f"{label} sentence number {len(sentences)} carries its own fact."
        sentences.append(sentence)
        size += len(sentence) + 1
    return " ".join(sentences)


def _squash(text: str) -> str:
    return "".join(text.split())


@pytest.fixture
def explorer() -> SourceExplorer:
    return SourceExplorer(language="en", api_key="test", base_url="http://localhost.invalid")


@pytest.fixture
def notebook(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "deeptutor.services.notebook.notebook_manager",
        SimpleNamespace(get_records_by_references=lambda _refs: list(records)),
    )
    return records


def _inputs(**kwargs: Any) -> BookInputs:
    return BookInputs(user_intent="topic", **kwargs)


NOTES = [NotebookRef(notebook_id="nb", record_ids=[])]


# ── Notebook records ────────────────────────────────────────────────────


def test_a_long_note_is_split_instead_of_cut(explorer, notebook) -> None:
    body = _prose("alpha", 10_000)
    notebook.append({"id": "r1", "title": "Lecture", "output": body, "notebook_name": "Physics"})

    chunks = explorer._collect_non_kb_chunks(_inputs(notebook_refs=NOTES))

    assert len(chunks) > 1
    assert _squash("".join(c.text for c in chunks)) == _squash(body)
    assert all(len(c.text) <= RECORD_CHUNK_CHARS for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert {c.ref for c in chunks} == {"r1"}
    assert all(c.metadata["title"] == "Lecture" for c in chunks)
    assert all(c.metadata["notebook_name"] == "Physics" for c in chunks)


def test_a_summary_leads_but_does_not_replace_the_note(explorer, notebook) -> None:
    body = _prose("alpha", 5_000)
    notebook.append({"id": "r1", "summary": "A short recap.", "output": body})

    chunks = explorer._collect_non_kb_chunks(_inputs(notebook_refs=NOTES))

    assert chunks[0].text == "A short recap."
    assert _squash("".join(c.text for c in chunks[1:])) == _squash(body)


def test_a_short_note_stays_one_chunk(explorer, notebook) -> None:
    notebook.append({"id": "r1", "title": "T", "output": "Entropy never decreases."})
    notebook.append({"id": "r2", "title": "T", "summary": "Same.", "output": "Same."})
    notebook.append({"id": "r3", "title": "Only a title"})
    notebook.append({"id": "r4"})

    chunks = explorer._collect_non_kb_chunks(_inputs(notebook_refs=NOTES))

    assert [(c.chunk_id, c.text) for c in chunks] == [
        ("nb::r1", "Entropy never decreases."),
        ("nb::r2", "Same."),
        ("nb::r3", "Only a title"),
    ]


def test_every_note_is_represented_before_any_is_repeated(explorer, notebook) -> None:
    notebook.append({"id": "long", "output": _prose("alpha", 30_000)})
    notebook.append({"id": "b", "output": "Second note."})
    notebook.append({"id": "c", "output": "Third note."})

    chunks = explorer._collect_non_kb_chunks(_inputs(notebook_refs=NOTES))

    assert [c.ref for c in chunks[:3]] == ["long", "b", "c"]


# ── Chat messages ───────────────────────────────────────────────────────


def test_a_long_chat_answer_is_split_instead_of_cut(explorer) -> None:
    body = _prose("beta", 8_000)
    history = [
        ChatMessageSnapshot(role="assistant", content=body, capability="chat", created_at=100.0),
        ChatMessageSnapshot(
            role="user", content="What about the second law, then?", created_at=200.0
        ),
    ]

    chunks = explorer._collect_non_kb_chunks(_inputs(chat_history=history))

    answer = [c for c in chunks if c.ref == "assistant"]
    assert _squash("".join(c.text for c in answer)) == _squash(body)
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert [c.ref for c in chunks[:2]] == ["assistant", "user"]
    assert all(c.metadata == {"role": "assistant", "capability": "chat"} for c in answer)


# ── Splitting ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "x" * 95,  # nothing to break on
        "word " * 40,
        "第一定律说明能量守恒。" * 12,
        "short line\n" * 15,
    ],
)
def test_splitting_loses_nothing_and_respects_the_limit(text: str) -> None:
    pieces = _split_text(text, 30)
    assert _squash("".join(pieces)) == _squash(text)
    assert all(0 < len(piece) <= 30 for piece in pieces)


def test_splitting_prefers_paragraph_then_sentence_then_word_breaks() -> None:
    assert _split_text("One two three.\n\nFour. Five six", 25) == [
        "One two three.",
        "Four. Five six",
    ]
    assert _split_text("One two three. Four five six", 22) == ["One two three.", "Four five six"]
    assert _split_text("热力学第一定律。热力学第二定律", 12) == [
        "热力学第一定律。",
        "热力学第二定律",
    ]
    assert _split_text("alpha beta gamma", 12) == ["alpha beta", "gamma"]
    assert _split_text("   ", 12) == []


# ── The final cap ───────────────────────────────────────────────────────


def _kb_chunks(count: int) -> list[SourceChunk]:
    return [
        SourceChunk(source="kb", kb_name="kb", ref=f"d{i}", text=f"kb passage {i}", score=0.9)
        for i in range(count)
    ]


def test_a_wide_knowledge_base_sweep_leaves_room_for_notes_and_chat() -> None:
    note = SourceChunk(source="notebook", ref="r1", text="note")
    chat = SourceChunk(source="chat", ref="user", text="chat")

    kept = SourceExplorer._dedupe_and_clip([*_kb_chunks(MAX_REPORT_CHUNKS + 20), note, chat])

    assert len(kept) == MAX_REPORT_CHUNKS
    assert kept[-2:] == [note, chat], "survivors keep their original order"


def test_a_sweep_under_the_cap_is_returned_in_order() -> None:
    chunks = _kb_chunks(5)
    assert SourceExplorer._dedupe_and_clip([*chunks, chunks[0]]) == chunks


def test_pieces_that_open_with_the_same_header_are_not_duplicates() -> None:
    header = "Course notes, chapter one. " * 10
    chunks = [
        SourceChunk(source="notebook", ref="r1", text=header + "Entropy."),
        SourceChunk(source="notebook", ref="r1", text=header + "Enthalpy."),
    ]
    assert SourceExplorer._dedupe_and_clip(chunks) == chunks


# ── End to end ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_fact_at_the_end_of_a_note_reaches_block_generation(
    explorer, notebook, monkeypatch
) -> None:
    notebook.append(
        {
            "id": "r1",
            "summary": "Thermodynamics lecture.",
            "output": _prose("alpha", 9_000) + " Carnot efficiency depends on temperatures.",
        }
    )

    async def fake_stream(**kwargs: Any):
        yield (
            '{"queries": ["heat"]}' if kwargs["stage"] == "explore_queries" else '{"summary": "s"}'
        )

    monkeypatch.setattr(explorer, "stream_llm", fake_stream)
    report: ExplorationReport = await explorer.explore(
        book_id="b",
        proposal=BookProposal(title="Heat"),
        inputs=_inputs(notebook_refs=NOTES),
    )

    ctx = BlockContext(
        book_id="b",
        chapter=None,  # type: ignore[arg-type]
        page=None,  # type: ignore[arg-type]
        block=None,  # type: ignore[arg-type]
        exploration=report,
    )
    found = await optional_rag_lookup(query="Carnot efficiency", ctx=ctx)

    assert "Carnot efficiency depends on temperatures." in found.text
    assert found.anchors[0].ref == "r1"


def test_book_evidence_overrides_change_the_rendered_spine(monkeypatch) -> None:
    from deeptutor.book.agents.spine_synthesizer import SpineSynthesizer
    from deeptutor.config.settings import LimitsSettings, limits

    monkeypatch.setenv("DEEPTUTOR_LIMITS__BOOK_EVIDENCE__SPINE_CHUNKS", "1")
    monkeypatch.setenv("DEEPTUTOR_LIMITS__BOOK_EVIDENCE__SPINE_CHUNK_CHARS", "6")
    monkeypatch.setattr(limits, "book_evidence", LimitsSettings().book_evidence)
    report = ExplorationReport(chunks=_kb_chunks(3))
    assert SpineSynthesizer._render_chunks(report) == "- [kb] kb pas…"

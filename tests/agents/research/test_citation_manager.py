"""Focused tests for research citation payload normalization."""

from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.agents.research.utils import citation_manager as citation_manager_module
from deeptutor.agents.research.utils.citation_manager import CitationManager
from deeptutor.services import file_io as file_io_module
from deeptutor.services.rag.pipelines.pageindex.storage import CLOUD_PROVIDER, OSS_PROVIDER
from deeptutor.services.rag.pipelines.pageindex.tools import PageIndexSDKTool


def _trace() -> SimpleNamespace:
    return SimpleNamespace(query="What is RAG?", summary="Retrieved sources", timestamp="now")


def test_reference_numbers_refresh_when_an_earlier_block_finishes_late(tmp_path):
    manager = CitationManager("research-order", cache_dir=tmp_path)
    assert manager.add_citation("CIT-2-01", "rag", _trace(), "Second block")
    assert manager.get_ref_number("CIT-2-01") == 1

    assert manager.add_citation("CIT-1-01", "rag", _trace(), "First block")
    assert manager.get_ref_number("CIT-1-01") == 1
    assert manager.get_ref_number_map() == {"CIT-1-01": 1, "CIT-2-01": 2}


def test_rag_citation_accepts_top_level_source_list(tmp_path, capsys) -> None:
    manager = CitationManager("research-list", cache_dir=tmp_path)
    raw_answer = json.dumps(
        [
            {
                "title": "Retrieval-Augmented Generation",
                "content": "Ground an answer in retrieved documents.",
                "filename": "rag.pdf",
                "page_number": 3,
            }
        ]
    )

    citation = manager._extract_rag_citation("CIT-1-01", "rag", raw_answer, _trace())

    assert citation["kb_name"] == ""
    assert citation["total_sources"] == 1
    assert citation["sources"][0] == {
        "title": "Retrieval-Augmented Generation",
        "content_preview": "Ground an answer in retrieved documents.",
        "source_file": "rag.pdf",
        "page": 3,
        "chunk_id": 0,
        "score": "",
    }
    assert "Failed to parse RAG source info" not in capsys.readouterr().out


def test_rag_citation_preserves_object_payload_metadata(tmp_path) -> None:
    manager = CitationManager("research-object", cache_dir=tmp_path)
    raw_answer = json.dumps(
        {
            "kb_name": "course-notes",
            "chunks": [{"text": "A source chunk", "id": "chunk-1", "similarity": 0.9}],
        }
    )

    citation = manager._extract_rag_citation("CIT-1-01", "rag", raw_answer, _trace())

    assert citation["kb_name"] == "course-notes"
    assert citation["total_sources"] == 1
    assert citation["sources"][0]["content_preview"] == "A source chunk"
    assert citation["sources"][0]["chunk_id"] == "chunk-1"
    assert citation["sources"][0]["score"] == 0.9


def test_rag_citation_prefers_the_structured_tool_metadata(tmp_path) -> None:
    """``raw_answer`` is the prose shown to the model, not a JSON payload.

    Every RAG pipeline normalises what it retrieved into ``metadata["sources"]``,
    and that is what reaches the citation manager as ``tool_metadata`` — so a
    perfectly ordinary textual answer must still produce source links.
    """
    manager = CitationManager("research-metadata", cache_dir=tmp_path)
    metadata = {
        "answer": "RAG grounds an answer in retrieved documents.",
        "kb_name": "lecture-notes",
        "sources": [
            {
                "title": "Retrieval-Augmented Generation",
                "content": "Ground an answer in retrieved documents.",
                "source": "rag.pdf",
                "page": 3,
                "score": 0.91,
            }
        ],
    }

    citation = manager._extract_rag_citation(
        "CIT-1-01",
        "rag",
        "RAG grounds an answer in retrieved documents.",
        _trace(),
        metadata,
    )

    assert citation["kb_name"] == "lecture-notes"
    assert citation["total_sources"] == 1
    assert citation["sources"][0]["source_file"] == "rag.pdf"
    assert citation["sources"][0]["page"] == 3


def test_rag_citation_falls_back_to_the_answer_without_metadata(tmp_path) -> None:
    """Traces recorded before metadata reached this extractor still resolve."""
    manager = CitationManager("research-fallback", cache_dir=tmp_path)
    raw_answer = json.dumps({"kb_name": "kb", "sources": [{"title": "T", "content": "C"}]})

    citation = manager._extract_rag_citation("CIT-1-02", "rag", raw_answer, _trace(), None)

    assert citation["kb_name"] == "kb"
    assert citation["total_sources"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", [CLOUD_PROVIDER, OSS_PROVIDER])
@pytest.mark.parametrize(
    ("query", "kb_name", "filename", "expected"),
    [
        (
            "What is gravity?",
            "Physics",
            "Gravitation.pdf",
            "RAG: What is gravity? [KB: Physics] [Sources: Gravitation.pdf]",
        ),
        (
            "<gravity> & mass",
            "Physics & <lab>",
            "A&B <notes>.pdf",
            "RAG: &lt;gravity&gt; &amp; mass [KB: Physics &amp; &lt;lab&gt;] "
            "[Sources: A&amp;B &lt;notes&gt;.pdf]",
        ),
    ],
)
async def test_pageindex_report_citation_preserves_tool_sources(
    tmp_path, provider, query, kb_name, filename, expected
):
    sdk_tool = SimpleNamespace(
        name="get_page_content",
        description="Read pages",
        params_json_schema={},
        on_invoke_tool=AsyncMock(
            return_value=json.dumps(
                {
                    "success": True,
                    "doc_name": filename,
                    "content": [{"page": 3, "text": "Grounded answer"}],
                }
            )
        ),
    )
    tool = PageIndexSDKTool(
        sdk_tool, provider=provider, kb_name=kb_name, doc_ids={filename: "doc-1"}
    )
    result = await tool.execute(doc_name=filename, pages="3")
    manager = CitationManager("research-pageindex", cache_dir=tmp_path)
    trace = SimpleNamespace(query=query, summary="Retrieved sources", timestamp="now")

    assert manager.add_citation("CIT-1-01", tool.name, trace, result.content, result.metadata)
    assert manager.format_citation_for_report("CIT-1-01") == expected


@pytest.mark.parametrize("tool_type", ["rag", "rag_naive", "rag_hybrid"])
def test_existing_rag_report_citation_keeps_sources(tmp_path, tool_type):
    manager = CitationManager("research-rag", cache_dir=tmp_path)
    metadata = {"kb_name": "Notes", "sources": [{"title": "Document"}]}
    assert manager.add_citation("CIT-1-01", tool_type, _trace(), "Answer", metadata)
    assert manager.format_citation_for_report("CIT-1-01") == (
        "RAG: What is RAG? [KB: Notes] [Sources: Document]"
    )


def test_web_report_citation_keeps_escaped_links(tmp_path):
    manager = CitationManager("research-web", cache_dir=tmp_path)
    metadata = {"citations": [{"title": "A & B", "url": "https://example.com/?a=1&b=2"}]}
    assert manager.add_citation("CIT-1-01", "web_search", _trace(), "Answer", metadata)
    assert manager.format_citation_for_report("CIT-1-01") == (
        'Web Search: What is RAG?<br><a href="https://example.com/?a=1&amp;b=2">A &amp; B</a>'
    )


def test_sync_add_citation_persists_atomically_and_reloads(tmp_path):
    manager = CitationManager("research-sync", cache_dir=tmp_path)
    first_id = manager.generate_research_citation_id("block_1")
    second_id = manager.generate_research_citation_id("block_1")

    assert manager.add_citation(first_id, "rag", _trace(), "First")
    assert manager.add_citation(second_id, "web_search", _trace(), "Second")

    saved = json.loads(manager.citations_file.read_text(encoding="utf-8"))
    assert saved["research_id"] == "research-sync"
    assert set(saved["citations"]) == {first_id, second_id}
    assert saved["counters"]["block_counters"] == {"1": 2}
    assert list(tmp_path.iterdir()) == [manager.citations_file]

    reloaded = CitationManager("research-sync", cache_dir=tmp_path)
    assert set(reloaded.get_all_citations()) == {first_id, second_id}
    assert reloaded.generate_research_citation_id("block_1") == "CIT-1-03"


@pytest.mark.asyncio
async def test_add_citation_async_offloads_save_without_blocking_event_loop(tmp_path, monkeypatch):
    manager = CitationManager("research-async-thread", cache_dir=tmp_path)
    loop_thread_id = threading.get_ident()
    writer_thread_ids: list[int] = []
    write_started = threading.Event()
    allow_write = threading.Event()
    real_atomic_write = file_io_module.atomic_write_json

    def _blocking_write(path, payload):
        writer_thread_ids.append(threading.get_ident())
        write_started.set()
        assert allow_write.wait(timeout=5.0)
        real_atomic_write(path, payload)

    monkeypatch.setattr(citation_manager_module, "atomic_write_json", _blocking_write)

    save_task = asyncio.create_task(
        manager.add_citation_async("CIT-1-01", "rag", _trace(), "Async answer")
    )

    ticks = 0
    while not write_started.is_set():
        ticks += 1
        await asyncio.sleep(0)

    # Event loop remains responsive while the worker thread is blocked on disk I/O.
    next_id = await manager.generate_research_citation_id_async("block_1")
    assert next_id == "CIT-1-01"
    allow_write.set()

    assert await save_task is True
    assert ticks >= 1
    assert len(writer_thread_ids) == 1
    assert writer_thread_ids[0] != loop_thread_id

    saved = json.loads(manager.citations_file.read_text(encoding="utf-8"))
    assert set(saved["citations"]) == {"CIT-1-01"}


@pytest.mark.asyncio
@pytest.mark.parametrize("use_async", [False, True])
async def test_atomic_save_failure_preserves_existing_citations_file(
    tmp_path, monkeypatch, use_async
):
    manager = CitationManager("research-atomic-failure", cache_dir=tmp_path)
    if use_async:
        assert await manager.add_citation_async("CIT-1-01", "rag", _trace(), "Initial")
    else:
        assert manager.add_citation("CIT-1-01", "rag", _trace(), "Initial")

    original_text = manager.citations_file.read_text(encoding="utf-8")
    real_atomic_replace = file_io_module.atomic_replace

    def _fail_replace(src, dst, *, max_retries=5):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(file_io_module, "atomic_replace", _fail_replace)
    if use_async:
        assert await manager.add_citation_async("CIT-1-02", "rag", _trace(), "Fails replace")
    else:
        assert manager.add_citation("CIT-1-02", "rag", _trace(), "Fails replace")

    # Previous citations.json remains intact and temporary file is cleaned up.
    assert manager.citations_file.read_text(encoding="utf-8") == original_text
    assert list(tmp_path.iterdir()) == [manager.citations_file]

    # Recovery: once disk writes succeed again, all in-memory citations are persisted.
    monkeypatch.setattr(file_io_module, "atomic_replace", real_atomic_replace)
    if use_async:
        assert await manager.add_citation_async("CIT-1-03", "rag", _trace(), "Recovered")
    else:
        assert manager.add_citation("CIT-1-03", "rag", _trace(), "Recovered")

    saved = json.loads(manager.citations_file.read_text(encoding="utf-8"))
    assert set(saved["citations"]) == {"CIT-1-01", "CIT-1-02", "CIT-1-03"}


@pytest.mark.asyncio
async def test_concurrent_add_citation_async_persists_latest_complete_state(tmp_path):
    manager = CitationManager("research-concurrent", cache_dir=tmp_path)

    async def _worker(index: int) -> str:
        citation_id = await manager.generate_research_citation_id_async(f"block_{(index % 3) + 1}")
        assert await manager.add_citation_async(
            citation_id,
            "rag",
            SimpleNamespace(query=f"Q{index}", summary=f"S{index}", timestamp="now"),
            f"Answer {index}",
        )
        return citation_id

    created_ids = await asyncio.gather(*(_worker(i) for i in range(12)))

    saved = json.loads(manager.citations_file.read_text(encoding="utf-8"))
    assert set(saved["citations"]) == set(created_ids)
    assert sum(saved["counters"]["block_counters"].values()) == 12


@pytest.mark.asyncio
async def test_cancelled_waiter_update_is_flushed_by_active_saver(tmp_path, monkeypatch):
    manager = CitationManager("research-cancel-waiter", cache_dir=tmp_path)
    first_write_started = threading.Event()
    allow_first_write = threading.Event()
    real_atomic_write = file_io_module.atomic_write_json
    write_count = 0

    def _controlled_write(path, payload):
        nonlocal write_count
        write_count += 1
        if write_count == 1:
            first_write_started.set()
            assert allow_first_write.wait(timeout=5.0)
        real_atomic_write(path, payload)

    monkeypatch.setattr(citation_manager_module, "atomic_write_json", _controlled_write)

    task1 = asyncio.create_task(manager.add_citation_async("CIT-1-01", "rag", _trace(), "First"))
    while not first_write_started.is_set():
        await asyncio.sleep(0)

    task2 = asyncio.create_task(manager.add_citation_async("CIT-1-02", "rag", _trace(), "Second"))
    while not manager.citation_exists("CIT-1-02"):
        await asyncio.sleep(0)
    # Let task2 reach the _save_lock await point before cancelling it.
    await asyncio.sleep(0)

    task2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task2

    allow_first_write.set()
    assert await task1 is True

    saved = json.loads(manager.citations_file.read_text(encoding="utf-8"))
    assert set(saved["citations"]) == {"CIT-1-01", "CIT-1-02"}


@pytest.mark.asyncio
async def test_cancelled_waiter_and_active_saver_still_flush_latest_state(tmp_path, monkeypatch):
    manager = CitationManager("research-cancel-both", cache_dir=tmp_path)
    first_write_started = threading.Event()
    allow_first_write = threading.Event()
    second_write_finished = threading.Event()
    real_atomic_write = file_io_module.atomic_write_json
    write_count = 0

    def _controlled_write(path, payload):
        nonlocal write_count
        write_count += 1
        if write_count == 1:
            first_write_started.set()
            assert allow_first_write.wait(timeout=5.0)
        real_atomic_write(path, payload)
        if write_count == 2:
            second_write_finished.set()

    monkeypatch.setattr(citation_manager_module, "atomic_write_json", _controlled_write)

    task1 = asyncio.create_task(manager.add_citation_async("CIT-1-01", "rag", _trace(), "First"))
    while not first_write_started.is_set():
        await asyncio.sleep(0)

    task2 = asyncio.create_task(manager.add_citation_async("CIT-1-02", "rag", _trace(), "Second"))
    while not manager.citation_exists("CIT-1-02"):
        await asyncio.sleep(0)
    await asyncio.sleep(0)

    # Cancel both the waiter and the active saver while write 1 is in progress.
    task2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task2

    task1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task1

    # Once the in-flight worker finishes write 1, it drains version 2 before exiting.
    allow_first_write.set()
    assert second_write_finished.wait(timeout=5.0)

    saved = json.loads(manager.citations_file.read_text(encoding="utf-8"))
    assert set(saved["citations"]) == {"CIT-1-01", "CIT-1-02"}


@pytest.mark.asyncio
async def test_stale_worker_thread_cannot_overwrite_newer_snapshot(tmp_path, monkeypatch):
    manager = CitationManager("research-stale-guard", cache_dir=tmp_path)
    stale_entered = threading.Event()
    allow_stale = threading.Event()
    stale_finished = threading.Event()
    original_drain = manager._drain_snapshots_sync
    call_index = 0

    def _reordered_drain():
        nonlocal call_index
        call_index += 1
        if call_index == 1:
            stale_entered.set()
            assert allow_stale.wait(timeout=5.0)
            try:
                return original_drain()
            finally:
                stale_finished.set()
        return original_drain()

    monkeypatch.setattr(manager, "_drain_snapshots_sync", _reordered_drain)

    task1 = asyncio.create_task(manager.add_citation_async("CIT-1-01", "rag", _trace(), "First"))
    while not stale_entered.is_set():
        await asyncio.sleep(0)

    # Cancel task1 while its worker thread is stalled before acquiring _write_lock.
    task1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task1

    # Newer save completes and writes version 2 containing both citations.
    assert await manager.add_citation_async("CIT-1-02", "rag", _trace(), "Second") is True

    # Release the delayed worker thread and verify it does not regress disk state.
    allow_stale.set()
    assert stale_finished.wait(timeout=5.0)

    saved = json.loads(manager.citations_file.read_text(encoding="utf-8"))
    assert set(saved["citations"]) == {"CIT-1-01", "CIT-1-02"}

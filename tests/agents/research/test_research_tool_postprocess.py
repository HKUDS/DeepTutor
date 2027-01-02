"""Regression tests for Deep Research tool post-processing (C9-A + C9-C):

* Filter failed, duplicate, skipped, and sourceless empty tool results from
  LLM note summarisation and CitationManager pollution while preserving raw
  diagnostics for the model.
* Retain structured-source citations when a citable tool returns empty text
  with valid metadata (e.g. RAG ``sources`` or Web Search ``citations``).
* Guard against dangling CIT markers when ``add_citation_async`` returns False.
* Record completed ``_summarise_tool_result`` calls in ``UsageTracker`` and
  verify alignment with ``instrument_client`` / ``TurnUsage``.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from deeptutor.agents._shared.capability_result import emit_capability_result
from deeptutor.agents.research.data_structures import DynamicTopicQueue
import deeptutor.agents.research.pipeline as pipeline_mod
from deeptutor.agents.research.pipeline import (
    MAX_PARALLEL_TOOL_SUMMARIES,
    ReportSectionPlan,
    ResearchedBlock,
    ResearchPipeline,
    _BlockLoopHost,
)
from deeptutor.agents.research.utils.citation_manager import CitationManager
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.core.tool_protocol import ToolDefinition, ToolParameter, ToolResult
from deeptutor.runtime.agentic.tool_call_stream import ToolCallAccumulator
from deeptutor.runtime.agentic.tool_dispatch import DispatchOutcome
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm.metrics import TurnUsage, current_usage, instrument_client


class _FakeTool:
    def __init__(self, name: str, handler: Any) -> None:
        self.name = name
        self._handler = handler

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=f"Fake {self.name}",
            parameters=[
                ToolParameter(name="query", type="string", description="q", required=True),
            ],
        )


class _FakeRegistry:
    def __init__(self, tools: dict[str, _FakeTool]) -> None:
        self._tools = tools

    def get(self, name: str) -> _FakeTool | None:
        return self._tools.get(name)

    async def execute(self, name: str, event_sink: Any = None, **kwargs: Any) -> ToolResult:
        return await self._tools[name]._handler(**kwargs)


def _make_pipeline(monkeypatch: pytest.MonkeyPatch, registry: _FakeRegistry) -> ResearchPipeline:
    monkeypatch.setattr(
        pipeline_mod,
        "get_llm_config",
        lambda: SimpleNamespace(
            binding="openai",
            model="gpt-4o-mini",
            api_key="sk-test",
            base_url=None,
            api_version=None,
            extra_headers={},
            reasoning_effort=None,
            wire_api="auto",
            api_format="auto",
        ),
    )
    monkeypatch.setattr(pipeline_mod, "get_tool_registry", lambda: registry)
    pipeline = ResearchPipeline(
        language="en",
        runtime_config={"researching": {"max_parallel_topics": 3}},
        enabled_tools=["web_search", "paper_search"],
    )
    pipeline.registry = registry
    return pipeline


def _make_host(
    pipeline: ResearchPipeline,
    client: Any,
    tmp_path: Path,
) -> tuple[_BlockLoopHost, CitationManager, DynamicTopicQueue]:
    queue = DynamicTopicQueue("test-research", max_length=8)
    block = queue.add_block("Subtopic", "")
    citations = CitationManager("test-research", cache_dir=tmp_path)
    host = _BlockLoopHost(
        pipeline=pipeline,
        block=block,
        queue=queue,
        citations=citations,
        topic="Topic",
        stream=StreamBus(),
        context=UnifiedContext(session_id="s1", user_message="Default Topic"),
        client=client,
    )
    return host, citations, queue


def _make_summary_client(
    *,
    usage: Any = None,
    content: str = "``FINISH``\nSummarised evidence.",
    exc: Exception | None = None,
) -> tuple[Any, list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []

    class _Completions:
        async def create(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            if exc is not None:
                raise exc
            msg = SimpleNamespace(content=content)
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)

    client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    return client, calls


@pytest.mark.asyncio
async def test_mixed_batch_skips_invalid_and_preserves_diagnostics_and_default_query(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def _web(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "fail":
            return ToolResult(success=False, content="Search backend 503")
        if q == "raise":
            raise RuntimeError("connection reset")
        return ToolResult(success=True, content=f"Evidence for {q}")

    async def _paper(**kwargs: Any) -> ToolResult:
        return ToolResult(success=True, content=f"Paper for {kwargs.get('query', '')}")

    registry = _FakeRegistry(
        {
            "web_search": _FakeTool("web_search", _web),
            "paper_search": _FakeTool("paper_search", _paper),
        }
    )
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120)
    client, llm_calls = _make_summary_client(usage=usage)
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    tool_calls = [
        {"id": "tc-valid", "name": "web_search", "arguments": json.dumps({"query": "rag"})},
        {"id": "tc-dup", "name": "web_search", "arguments": json.dumps({"query": "rag"})},
        {"id": "tc-fail", "name": "web_search", "arguments": json.dumps({"query": "fail"})},
        {"id": "tc-raise", "name": "web_search", "arguments": json.dumps({"query": "raise"})},
        {"id": "tc-blank", "name": "web_search", "arguments": json.dumps({"query": "   "})},
        {"id": "tc-missing", "name": "paper_search", "arguments": json.dumps({})},
        # web_search({}) auto-populates query=context.user_message -> valid call!
        {"id": "tc-default", "name": "web_search", "arguments": json.dumps({})},
    ]

    outcome = await host.dispatch_tools(iteration=0, tool_calls=tool_calls)
    msg_by_id = {m["tool_call_id"]: m["content"] for m in outcome.tool_messages}

    # Only the 2 valid calls were summarised and cited.
    assert len(llm_calls) == 2
    assert len(citations.get_all_citations()) == 2
    assert len(queue.blocks[0].tool_traces) == 2
    assert pipeline.usage.calls == 2
    assert pipeline.usage.total_tokens == 240

    assert msg_by_id["tc-valid"].startswith("[CIT-1-01]")
    assert msg_by_id["tc-default"].startswith("[CIT-1-02]")
    # All invalid calls keep their original diagnostic / stub text untouched.
    assert "duplicate parallel tool_call" in msg_by_id["tc-dup"]
    assert not msg_by_id["tc-dup"].startswith("[CIT-")
    assert msg_by_id["tc-fail"] == "Search backend 503"
    assert "connection reset" in msg_by_id["tc-raise"]
    assert not msg_by_id["tc-raise"].startswith("[CIT-")
    assert "query" in msg_by_id["tc-blank"].lower()
    assert not msg_by_id["tc-blank"].startswith("[CIT-")
    assert "query" in msg_by_id["tc-missing"].lower()
    assert not msg_by_id["tc-missing"].startswith("[CIT-")


@pytest.mark.asyncio
async def test_over_limit_16th_call_is_not_summarised_or_cited(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def _web(**kwargs: Any) -> ToolResult:
        return ToolResult(success=True, content=f"ok {kwargs.get('query')}")

    registry = _FakeRegistry({"web_search": _FakeTool("web_search", _web)})
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, _ = _make_host(pipeline, client, tmp_path)

    tool_calls = [
        {"id": f"tc-{i}", "name": "web_search", "arguments": json.dumps({"query": f"q-{i}"})}
        for i in range(16)
    ]
    outcome = await host.dispatch_tools(iteration=0, tool_calls=tool_calls)

    assert len(outcome.tool_messages) == 16
    assert len(llm_calls) == 15
    assert len(citations.get_all_citations()) == 15
    skipped_msg = next(m["content"] for m in outcome.tool_messages if m["tool_call_id"] == "tc-15")
    assert "Tool call not executed" in skipped_msg
    assert not skipped_msg.startswith("[CIT-")


@pytest.mark.asyncio
async def test_empty_content_skips_plain_placeholder_but_preserves_structured_sources(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def _web(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "empty_plain":
            return ToolResult(success=True, content="")
        if q == "empty_cited":
            return ToolResult(
                success=True,
                content="",
                metadata={
                    "citations": [
                        {"title": "Spec", "url": "https://example.com/spec", "snippet": "Key fact"}
                    ]
                },
            )
        # Literal placeholder returned as real content -> status="ok", must still be summarised!
        return ToolResult(success=True, content="Tool returned no result.")

    async def _rag(**kwargs: Any) -> ToolResult:
        return ToolResult(
            success=True,
            content="",
            metadata={
                "sources": [{"content": "RAG passage fact", "source": "book.pdf", "page": 5}]
            },
        )

    registry = _FakeRegistry(
        {
            "web_search": _FakeTool("web_search", _web),
            "rag": _FakeTool("rag", _rag),
        }
    )
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    tool_calls = [
        {"id": "tc-plain", "name": "web_search", "arguments": json.dumps({"query": "empty_plain"})},
        {
            "id": "tc-web-cited",
            "name": "web_search",
            "arguments": json.dumps({"query": "empty_cited"}),
        },
        {"id": "tc-rag-cited", "name": "rag", "arguments": json.dumps({"query": "rag_q"})},
        {"id": "tc-literal", "name": "web_search", "arguments": json.dumps({"query": "literal"})},
    ]
    outcome = await host.dispatch_tools(iteration=0, tool_calls=tool_calls)
    msg_by_id = {m["tool_call_id"]: m["content"] for m in outcome.tool_messages}

    # Only tc-literal invoked the LLM summariser (neither empty placeholder did).
    assert len(llm_calls) == 1
    # tc-plain was skipped; tc-web-cited, tc-rag-cited, and tc-literal were cited.
    assert len(citations.get_all_citations()) == 3
    assert len(queue.blocks[0].tool_traces) == 3
    assert msg_by_id["tc-plain"] == "Tool returned no result."
    assert msg_by_id["tc-web-cited"].startswith("[CIT-1-01]")
    assert "Spec" in msg_by_id["tc-web-cited"]
    assert msg_by_id["tc-rag-cited"].startswith("[CIT-1-02]")
    assert "RAG passage fact" in msg_by_id["tc-rag-cited"]
    assert msg_by_id["tc-literal"].startswith("[CIT-1-03]")


@pytest.mark.asyncio
async def test_cross_round_same_query_is_not_filtered_and_all_failed_batch_zeroes_citations(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def _web(**kwargs: Any) -> ToolResult:
        if kwargs.get("query") == "bad":
            return ToolResult(success=False, content="500 error")
        return ToolResult(success=True, content="Fresh evidence")

    registry = _FakeRegistry({"web_search": _FakeTool("web_search", _web)})
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, _ = _make_host(pipeline, client, tmp_path)

    await host.dispatch_tools(
        iteration=0,
        tool_calls=[{"id": "r0", "name": "web_search", "arguments": json.dumps({"query": "same"})}],
    )
    await host.dispatch_tools(
        iteration=1,
        tool_calls=[{"id": "r1", "name": "web_search", "arguments": json.dumps({"query": "same"})}],
    )
    assert len(llm_calls) == 2
    assert len(citations.get_all_citations()) == 2

    await host.dispatch_tools(
        iteration=2,
        tool_calls=[{"id": "r2", "name": "web_search", "arguments": json.dumps({"query": "bad"})}],
    )
    assert len(llm_calls) == 2
    assert len(citations.get_all_citations()) == 2


@pytest.mark.asyncio
async def test_failed_citation_registration_does_not_leave_dangling_cit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def _web(**kwargs: Any) -> ToolResult:
        return ToolResult(success=True, content="Raw evidence body")

    registry = _FakeRegistry({"web_search": _FakeTool("web_search", _web)})
    client, _ = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    orig_add_citation = citations.add_citation_async
    calls_seen = 0

    async def _reject_registration(*args: Any, **kwargs: Any) -> bool:
        nonlocal calls_seen
        calls_seen += 1
        if calls_seen == 1:
            return False
        if calls_seen == 2:
            raise ValueError("citation write boom")
        return await orig_add_citation(*args, **kwargs)

    monkeypatch.setattr(citations, "add_citation_async", _reject_registration)

    outcome = await host.dispatch_tools(
        iteration=0,
        tool_calls=[
            {"id": "c1", "name": "web_search", "arguments": json.dumps({"query": "q1"})},
            {"id": "c2", "name": "web_search", "arguments": json.dumps({"query": "q2"})},
            {"id": "c3", "name": "web_search", "arguments": json.dumps({"query": "q3"})},
        ],
    )
    msg_by_id = {m["tool_call_id"]: m["content"] for m in outcome.tool_messages}

    assert calls_seen == 3
    assert msg_by_id["c1"] == "Raw evidence body"
    assert msg_by_id["c2"] == "Raw evidence body"
    assert msg_by_id["c3"].startswith("[CIT-1-03]")
    assert len(queue.blocks[0].tool_traces) == 1
    assert queue.blocks[0].tool_traces[0].citation_id == "CIT-1-03"
    assert set(citations.get_all_citations()) == {"CIT-1-03"}


@pytest.mark.asyncio
async def test_legacy_hand_constructed_dispatch_outcome_remains_compatible(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry = _FakeRegistry({})
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    outcome = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "legacy-1", "name": "web_search", "content": "raw"}
        ]
    )
    await host._summarise_and_record(
        [{"id": "legacy-1", "name": "web_search", "arguments": {"query": "q"}}],
        outcome,
    )

    assert len(llm_calls) == 1
    assert len(queue.blocks[0].tool_traces) == 1
    assert outcome.tool_messages[0]["content"].startswith("[CIT-1-01]")
    assert "CIT-1-01" in citations.get_all_citations()


@pytest.mark.asyncio
async def test_b1_structured_source_alignment_rendering_and_non_evidence_rejection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify B1: Web search_results, RAG sources, Paper papers render cleanly
    and reload from disk; provider-only, diagnostic strings, nested dicts,
    empty chunks precedence, and non-structured tools are rejected."""

    async def _web(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "search_results_valid":
            return ToolResult(
                success=True,
                content="",
                metadata={
                    "citations": [],
                    "search_results": [
                        {"title": "Doc & Spec", "url": "https://example.org/doc", "snippet": "fact"}
                    ],
                },
            )
        if q == "provider_only":
            return ToolResult(
                success=True,
                content="",
                metadata={"citations": [{"source": "ProviderOnly"}]},
            )
        if q == "diag_string":
            return ToolResult(
                success=True,
                content="",
                metadata={"citations": ["backend unavailable"]},
            )
        if q == "cross_field":
            return ToolResult(
                success=True,
                content="",
                metadata={
                    "sources": [{"title": "Unrelated", "content": "Should not mix"}],
                    "citations": [{"title": "RealWeb", "url": "https://example.org/web"}],
                },
            )
        return ToolResult(success=True, content="   ")

    async def _rag(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "rag_nested":
            return ToolResult(
                success=True,
                content="",
                metadata={"sources": [{"content": {"debug": "nested metadata"}}]},
            )
        if q == "rag_empty_chunks":
            return ToolResult(
                success=True,
                content="",
                metadata={"chunks": [], "sources": [{"title": "Book", "content": "hidden"}]},
            )
        return ToolResult(
            success=True,
            content="",
            metadata={
                "kb_name": "KB1",
                "sources": [{"source": "book.pdf", "content": "Book fact", "page": 5}],
            },
        )

    async def _paper(**kwargs: Any) -> ToolResult:
        if kwargs.get("query") == "bad_paper":
            return ToolResult(success=True, content="", metadata={"papers": ["no results"]})
        return ToolResult(
            success=True,
            content="",
            metadata={
                "papers": [
                    {
                        "title": "Attention Is All You Need",
                        "authors": ["Vaswani"],
                        "arxiv_id": "1706.03762",
                        "url": "https://arxiv.org/abs/1706.03762",
                    }
                ]
            },
        )

    async def _exec(**kwargs: Any) -> ToolResult:
        return ToolResult(
            success=True,
            content="",
            metadata={"sources": [{"title": "NotCitableForExec", "content": "x"}]},
        )

    registry = _FakeRegistry(
        {
            "web_search": _FakeTool("web_search", _web),
            "rag": _FakeTool("rag", _rag),
            "paper_search": _FakeTool("paper_search", _paper),
            "exec": _FakeTool("exec", _exec),
        }
    )
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    tool_calls = [
        {
            "id": "w1",
            "name": "web_search",
            "arguments": json.dumps({"query": "search_results_valid"}),
        },
        {"id": "w2", "name": "web_search", "arguments": json.dumps({"query": "provider_only"})},
        {"id": "w3", "name": "web_search", "arguments": json.dumps({"query": "diag_string"})},
        {"id": "w4", "name": "web_search", "arguments": json.dumps({"query": "cross_field"})},
        {"id": "w5", "name": "web_search", "arguments": json.dumps({"query": "whitespace_only"})},
        {"id": "r1", "name": "rag", "arguments": json.dumps({"query": "rag_nested"})},
        {"id": "r2", "name": "rag", "arguments": json.dumps({"query": "rag_empty_chunks"})},
        {"id": "r3", "name": "rag", "arguments": json.dumps({"query": "rag_valid"})},
        {"id": "p1", "name": "paper_search", "arguments": json.dumps({"query": "bad_paper"})},
        {"id": "p2", "name": "paper_search", "arguments": json.dumps({"query": "good_paper"})},
        {"id": "e1", "name": "exec", "arguments": json.dumps({"query": "code"})},
    ]
    outcome = await host.dispatch_tools(iteration=0, tool_calls=tool_calls)
    msg_by_id = {m["tool_call_id"]: m["content"] for m in outcome.tool_messages}

    # Zero LLM summary calls on empty-content placeholders
    assert len(llm_calls) == 0
    # Exactly 4 valid structured citations: w1, w4, r3, p2
    assert len(citations.get_all_citations()) == 4
    assert len(queue.blocks[0].tool_traces) == 4
    assert all(tr.raw_answer == "" for tr in queue.blocks[0].tool_traces)

    # Valid messages cited with clean summaries
    assert msg_by_id["w1"].startswith("[CIT-1-01]")
    assert "https://example.org/doc" in msg_by_id["w1"]
    assert msg_by_id["w4"].startswith("[CIT-1-02]")
    assert "Should not mix" not in msg_by_id["w4"]
    assert "RealWeb" in msg_by_id["w4"]
    assert msg_by_id["r3"].startswith("[CIT-1-03]")
    assert "Book fact" in msg_by_id["r3"]
    assert msg_by_id["p2"].startswith("[CIT-1-04]")
    assert "Attention Is All You Need" in msg_by_id["p2"]

    # Invalid / non-evidence entries stay untouched
    for bad_id in ("w2", "w3", "r1", "r2", "p1", "e1"):
        assert not msg_by_id[bad_id].startswith("[CIT-")
    assert msg_by_id["w5"] == "   "

    # Real CitationManager extraction, HTML rendering, and disk reload
    reloaded = CitationManager("test-research", cache_dir=tmp_path)
    assert len(reloaded.get_all_citations()) == 4
    assert "https://example.org/doc" in (reloaded.format_citation_for_report("CIT-1-01") or "")
    assert "book.pdf" in (reloaded.format_citation_for_report("CIT-1-03") or "")
    assert "1706.03762" in (reloaded.format_citation_for_report("CIT-1-04") or "")


@pytest.mark.asyncio
async def test_w1_structured_summary_exception_is_isolated_per_item(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def _web(**kwargs: Any) -> ToolResult:
        if kwargs.get("query") == "empty_boom":
            return ToolResult(
                success=True,
                content="",
                metadata={"citations": [{"title": "T", "url": "https://example.org"}]},
            )
        return ToolResult(success=True, content="Valid second result")

    registry = _FakeRegistry({"web_search": _FakeTool("web_search", _web)})
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    orig_helper = citations.summarize_metadata_sources
    called = 0

    def _boom_once(tool_type: str, meta: dict[str, Any] | None) -> str:
        nonlocal called
        called += 1
        if called == 1:
            raise ValueError("unexpected parser crash")
        return orig_helper(tool_type, meta)

    monkeypatch.setattr(citations, "summarize_metadata_sources", _boom_once)

    outcome = await host.dispatch_tools(
        iteration=0,
        tool_calls=[
            {"id": "c1", "name": "web_search", "arguments": json.dumps({"query": "empty_boom"})},
            {"id": "c2", "name": "web_search", "arguments": json.dumps({"query": "ok_second"})},
        ],
    )
    msg_by_id = {m["tool_call_id"]: m["content"] for m in outcome.tool_messages}

    assert called == 1
    assert len(llm_calls) == 1
    assert len(citations.get_all_citations()) == 1
    assert len(queue.blocks[0].tool_traces) == 1
    assert not msg_by_id["c1"].startswith("[CIT-")
    assert msg_by_id["c2"].startswith("[CIT-1-01]")


@pytest.mark.asyncio
async def test_b2_ambiguous_tool_call_ids_are_skipped_conservatively(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def _web(**kwargs: Any) -> ToolResult:
        q = kwargs.get("query", "")
        if q == "bad":
            return ToolResult(success=False, content="FAILED_BAD")
        return ToolResult(success=True, content=f"OK_{q}")

    registry = _FakeRegistry({"web_search": _FakeTool("web_search", _web)})
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    # Whitespace-colliding IDs through real ToolCallAccumulator + solo whitespace ID
    acc = ToolCallAccumulator()
    acc.feed(
        SimpleNamespace(
            index=0,
            id=" id ",
            function=SimpleNamespace(name="web_search", arguments='{"query": "bad"}'),
        )
    )
    acc.feed(
        SimpleNamespace(
            index=1,
            id="id",
            function=SimpleNamespace(name="web_search", arguments='{"query": "good"}'),
        )
    )
    acc.feed(
        SimpleNamespace(
            index=2,
            id=" y ",
            function=SimpleNamespace(name="web_search", arguments='{"query": "solo"}'),
        )
    )
    outcome = await host.dispatch_tools(iteration=0, tool_calls=acc.collected())

    assert len(llm_calls) == 1
    assert len(citations.get_all_citations()) == 1
    assert len(queue.blocks[0].tool_traces) == 1
    assert outcome.tool_messages[0]["content"] == "FAILED_BAD"
    assert outcome.tool_messages[1]["content"] == "OK_good"
    assert outcome.tool_messages[2]["content"].startswith("[CIT-1-01]")

    # Exact duplicate ID (fail then ok) -> neither summarised or cited
    outcome2 = await host.dispatch_tools(
        iteration=1,
        tool_calls=[
            {"id": "dup", "name": "web_search", "arguments": json.dumps({"query": "bad"})},
            {"id": "dup", "name": "web_search", "arguments": json.dumps({"query": "good"})},
        ],
    )
    assert len(llm_calls) == 1
    assert len(citations.get_all_citations()) == 1
    assert outcome2.tool_messages[0]["content"] == "FAILED_BAD"
    assert outcome2.tool_messages[1]["content"] == "OK_good"


@pytest.mark.asyncio
async def test_soft_failures_from_real_web_and_paper_tools_skip_summary_and_citation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Real WebSearchTool (disabled/unconfigured) and PaperSearchToolWrapper
    (arXiv error) soft failures must surface as error status, skip LLM
    summarisation and citations, and preserve diagnostics verbatim."""
    import sys
    from types import ModuleType

    from deeptutor.tools.builtin import PaperSearchToolWrapper, WebSearchTool

    web_mod = ModuleType("deeptutor.tools.web_search")
    web_mod.web_search = lambda **kwargs: {  # type: ignore[attr-defined]
        "answer": "Web search is disabled by system configuration.",
        "citations": [],
        "search_results": [],
        "error_code": "web_search_disabled",
    }
    monkeypatch.setitem(sys.modules, "deeptutor.tools.web_search", web_mod)

    class _FailingArxiv:
        async def search_papers(self, **kwargs: Any) -> list[dict[str, Any]]:
            raise RuntimeError("arXiv 429")

    paper_mod = ModuleType("deeptutor.tools.paper_search_tool")
    paper_mod.ArxivSearchTool = _FailingArxiv  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "deeptutor.tools.paper_search_tool", paper_mod)

    web_tool = WebSearchTool()
    paper_tool = PaperSearchToolWrapper()

    class _RealWrapperRegistry:
        def __init__(self) -> None:
            self._tools = {"web_search": web_tool, "paper_search": paper_tool}

        def get(self, name: str) -> Any:
            return self._tools.get(name)

        async def execute(self, name: str, event_sink: Any = None, **kwargs: Any) -> ToolResult:
            return await self._tools[name].execute(**kwargs)

    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, _RealWrapperRegistry())
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    outcome = await host.dispatch_tools(
        iteration=0,
        tool_calls=[
            {"id": "soft-web", "name": "web_search", "arguments": json.dumps({"query": "topic"})},
            {"id": "soft-paper", "name": "paper_search", "arguments": json.dumps({"query": "rag"})},
        ],
    )
    msg_by_id = {m["tool_call_id"]: m["content"] for m in outcome.tool_messages}

    assert outcome.tool_call_statuses == {"soft-web": "error", "soft-paper": "error"}
    assert len(llm_calls) == 0
    assert len(citations.get_all_citations()) == 0
    assert len(queue.blocks[0].tool_traces) == 0
    assert msg_by_id["soft-web"] == "Web search is disabled by system configuration."
    assert "temporarily unavailable" in msg_by_id["soft-paper"]


@pytest.mark.asyncio
async def test_b1_mixed_structured_sources_end_to_end_persistence_and_rendering(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify summary and CitationManager share the exact same sanitised entries
    across all 4 mixed-source cases, authors=None, >3 valid sources, and
    non-mutation of Dispatcher's original tool_metadata."""
    orig_web_meta = {
        "citations": [
            {"title": "Safe", "url": "https://example.org/doc"},
            {"title": "bad", "url": {"debug": "NOT_URL"}},
            {"title": "Doc2", "url": "https://example.org/2"},
            {"title": "Doc3", "url": "https://example.org/3"},
            {"title": "Doc4", "url": "https://example.org/4"},
        ]
    }
    orig_fallback_meta = {
        "citations": [
            {"title": "Link", "url": "   ", "link": "https://example.org/fallback"},
        ]
    }
    orig_rag_meta = {
        "kb_name": "KB",
        "sources": [
            {
                "title": {"debug": "NOT_TITLE"},
                "source": "x.pdf",
                "content": "valid body",
                "page": 7,
            }
        ],
    }
    orig_paper_meta = {
        "papers": [
            "bad",
            {
                "title": "Good Paper",
                "authors": ["Alice"],
                "arxiv_id": "1706.03762",
                "url": "https://arxiv.org/abs/1706.03762",
            },
            {
                "title": "None Authors Paper",
                "authors": None,
                "arxiv_id": "2401.00001",
            },
        ]
    }

    web_snapshot = json.dumps(orig_web_meta, sort_keys=True)
    rag_snapshot = json.dumps(orig_rag_meta, sort_keys=True)
    paper_snapshot = json.dumps(orig_paper_meta, sort_keys=True)

    async def _web(**kwargs: Any) -> ToolResult:
        if kwargs.get("query") == "fallback_link":
            return ToolResult(success=True, content="", metadata=orig_fallback_meta)
        return ToolResult(success=True, content="", metadata=orig_web_meta)

    async def _rag(**kwargs: Any) -> ToolResult:
        return ToolResult(success=True, content="", metadata=orig_rag_meta)

    async def _paper(**kwargs: Any) -> ToolResult:
        return ToolResult(success=True, content="", metadata=orig_paper_meta)

    registry = _FakeRegistry(
        {
            "web_search": _FakeTool("web_search", _web),
            "rag": _FakeTool("rag", _rag),
            "paper_search": _FakeTool("paper_search", _paper),
        }
    )
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    outcome = await host.dispatch_tools(
        iteration=0,
        tool_calls=[
            {"id": "m-web", "name": "web_search", "arguments": json.dumps({"query": "mixed_web"})},
            {
                "id": "m-link",
                "name": "web_search",
                "arguments": json.dumps({"query": "fallback_link"}),
            },
            {"id": "m-rag", "name": "rag", "arguments": json.dumps({"query": "mixed_rag"})},
            {
                "id": "m-paper",
                "name": "paper_search",
                "arguments": json.dumps({"query": "mixed_paper"}),
            },
        ],
    )
    msg_by_id = {m["tool_call_id"]: m["content"] for m in outcome.tool_messages}

    # Zero LLM calls, original metadata dicts were NOT mutated in place
    assert len(llm_calls) == 0
    assert json.dumps(orig_web_meta, sort_keys=True) == web_snapshot
    assert json.dumps(orig_rag_meta, sort_keys=True) == rag_snapshot
    assert json.dumps(orig_paper_meta, sort_keys=True) == paper_snapshot

    # Reload from disk and verify CitationManager + Phase 4 evidence + final references
    reloaded = CitationManager("test-research", cache_dir=tmp_path)
    assert len(reloaded.get_all_citations()) == 4

    # 1. Mixed Web: bad nested URL filtered out, ALL 4 valid URLs preserved (>3 summary cap)
    web_cit = reloaded.get_citation("CIT-1-01")
    assert web_cit is not None
    assert web_cit["total_sources"] == 4
    assert [s["url"] for s in web_cit["web_sources"]] == [
        "https://example.org/doc",
        "https://example.org/2",
        "https://example.org/3",
        "https://example.org/4",
    ]

    # 2. Fallback link: whitespace url resolved to link in both summary and CitationManager
    link_cit = reloaded.get_citation("CIT-1-02")
    assert link_cit is not None
    assert link_cit["total_sources"] == 1
    assert link_cit["web_sources"][0]["url"] == "https://example.org/fallback"
    assert "https://example.org/fallback" in msg_by_id["m-link"]

    # 3. Mixed RAG: nested title excluded, filename + page preserved
    rag_cit = reloaded.get_citation("CIT-1-03")
    assert rag_cit is not None
    assert rag_cit["total_sources"] == 1
    assert rag_cit["sources"][0]["title"] == ""
    assert rag_cit["sources"][0]["source_file"] == "x.pdf"

    # 4. Mixed Paper + authors=None: bad string skipped, both valid papers preserved
    paper_cit = reloaded.get_citation("CIT-1-04")
    assert paper_cit is not None
    assert paper_cit["total_papers"] == 2
    assert [p["title"] for p in paper_cit["papers"]] == ["Good Paper", "None Authors Paper"]
    assert paper_cit["papers"][1]["authors"] == ""

    # Phase 4 evidence & final reference HTML contain zero leaked nested dicts
    rb = ResearchedBlock(block=queue.blocks[0], knowledge="Done")
    section = ReportSectionPlan(
        id="S1", title="Sec", intent="test", block_ids=(queue.blocks[0].block_id,)
    )
    evidence_md = pipeline._render_section_evidence(
        section=section, blocks=[rb], citations=reloaded
    )
    references_html = pipeline._render_reference_list(reloaded)

    for rendered in (evidence_md, references_html):
        assert "NOT_URL" not in rendered
        assert "NOT_TITLE" not in rendered
        assert "https://example.org/fallback" in rendered
        assert "x.pdf" in rendered
    assert "1706.03762" in references_html
    assert "https://example.org/4" in references_html


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["pageindex_cloud_read", "pageindex_oss_read"])
async def test_b1_pageindex_empty_content_preserves_structured_sources(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tool_name: str,
) -> None:
    async def _pageindex(**kwargs: Any) -> ToolResult:
        return ToolResult(
            success=True,
            content="",
            metadata={
                "kb_name": "PI-KB",
                "sources": [
                    {
                        "title": "Chapter 1",
                        "file_path": "paper.pdf",
                        "content": "PageIndex extracted passage",
                        "page_number": 3,
                    }
                ],
            },
        )

    registry = _FakeRegistry({tool_name: _FakeTool(tool_name, _pageindex)})
    client, llm_calls = _make_summary_client()
    pipeline = _make_pipeline(monkeypatch, registry)
    host, citations, _ = _make_host(pipeline, client, tmp_path)

    outcome = await host.dispatch_tools(
        iteration=0,
        tool_calls=[{"id": "pi-1", "name": tool_name, "arguments": json.dumps({"query": "q"})}],
    )

    assert len(llm_calls) == 0
    assert outcome.tool_messages[0]["content"].startswith("[CIT-1-01]")
    assert "PageIndex extracted passage" in outcome.tool_messages[0]["content"]
    reloaded = CitationManager("test-research", cache_dir=tmp_path)
    cit = reloaded.get_citation("CIT-1-01")
    assert cit is not None
    assert cit["total_sources"] == 1
    assert cit["sources"][0]["source_file"] == "paper.pdf"
    assert "Chapter 1" in (reloaded.format_citation_for_report("CIT-1-01") or "")


@pytest.mark.asyncio
async def test_usage_tracker_accounting_edge_cases_and_dual_ledger_alignment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry = _FakeRegistry({})
    pipeline = _make_pipeline(monkeypatch, registry)

    # 1. Standard usage object + empty content still records real usage
    client_empty, _ = _make_summary_client(
        usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10, total_tokens=60),
        content="",
    )
    res_empty = await pipeline._summarise_tool_result(
        tool_name="web_search", query="q", raw_answer="raw body", client=client_empty
    )
    assert res_empty == "raw body"
    assert pipeline.usage.calls == 1
    assert pipeline.usage.total_tokens == 60

    # 2. Dict usage
    client_dict, _ = _make_summary_client(
        usage={"prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35},
    )
    await pipeline._summarise_tool_result(
        tool_name="web_search", query="q", raw_answer="raw body", client=client_dict
    )
    assert pipeline.usage.calls == 2
    assert pipeline.usage.total_tokens == 95

    # 3. usage=None does not estimate
    client_none, _ = _make_summary_client(usage=None)
    await pipeline._summarise_tool_result(
        tool_name="web_search", query="q", raw_answer="raw body", client=client_none
    )
    assert pipeline.usage.calls == 2

    # 4. Provider exception does not charge
    client_err, _ = _make_summary_client(exc=RuntimeError("provider down"))
    fallback = await pipeline._summarise_tool_result(
        tool_name="web_search", query="q", raw_answer="fallback body", client=client_err
    )
    assert fallback == "fallback body"
    assert pipeline.usage.calls == 2

    # 5. Tracker internal failure does not break summary return
    monkeypatch.setattr(
        pipeline.usage,
        "add_from_response",
        lambda _u: (_ for _ in ()).throw(RuntimeError("tracker broken")),
    )
    client_ok, _ = _make_summary_client(
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        content="``FINISH``\nGood summary despite tracker error.",
    )
    out = await pipeline._summarise_tool_result(
        tool_name="web_search", query="q", raw_answer="raw", client=client_ok
    )
    assert out == "Good summary despite tracker error."

    # 6. Dual-ledger alignment: instrument_client + TurnUsage + emit_capability_result
    pipeline2 = _make_pipeline(monkeypatch, registry)
    raw_client, _ = _make_summary_client(
        usage=SimpleNamespace(prompt_tokens=200, completion_tokens=40, total_tokens=240),
    )
    instrumented = instrument_client(raw_client, provider="openai", model="gpt-4o-mini")
    turn_usage = TurnUsage()
    bus = StreamBus()
    events = []
    monkeypatch.setattr("deeptutor.services.llm.usage_ledger.record_call", lambda *a, **kw: None)

    payload: dict[str, Any] = {"response": "ok"}
    token = current_usage.set(turn_usage)
    try:
        await pipeline2._summarise_tool_result(
            tool_name="web_search", query="q", raw_answer="raw", client=instrumented
        )
        await emit_capability_result(
            bus,
            payload,
            source="deep_research",
            usage=pipeline2.usage,
        )
    finally:
        current_usage.reset(token)

    await bus.close()
    async for ev in bus.subscribe():
        events.append(ev)

    result_event = next(e for e in events if e.type == StreamEventType.RESULT)
    nested_meta = result_event.metadata.get("metadata") or {}
    cost_summary = nested_meta.get("cost_summary")
    usage_summary = nested_meta.get("usage_summary")
    assert cost_summary is not None
    assert cost_summary["total_calls"] == 1
    assert cost_summary["total_tokens"] == 240
    assert usage_summary is not None
    assert usage_summary["total_calls"] == 1
    assert usage_summary["total_tokens"] == 240


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("usage", "exc"),
    [
        (None, None),
        ({}, None),
        (None, RuntimeError("upstream 503")),
    ],
)
async def test_c9c_dual_ledger_expected_divergence_when_usage_missing_or_failed(
    monkeypatch: pytest.MonkeyPatch,
    usage: Any,
    exc: Exception | None,
) -> None:
    registry = _FakeRegistry({})
    pipeline = _make_pipeline(monkeypatch, registry)
    raw_client, _ = _make_summary_client(usage=usage, exc=exc)
    instrumented = instrument_client(raw_client, provider="openai", model="gpt-4o-mini")
    turn_usage = TurnUsage()
    monkeypatch.setattr("deeptutor.services.llm.usage_ledger.record_call", lambda *a, **kw: None)

    token = current_usage.set(turn_usage)
    try:
        await pipeline._summarise_tool_result(
            tool_name="web_search", query="q", raw_answer="raw", client=instrumented
        )
    finally:
        current_usage.reset(token)

    # UsageTracker does not fabricate estimates or charge failed calls
    assert pipeline.usage.calls == 0
    assert pipeline.usage.summary() is None
    # Transport-level TurnUsage still records the attempt (estimated or failed)
    tu_summary = turn_usage.summary()
    assert tu_summary is not None
    assert tu_summary["total_calls"] == 1
    assert tu_summary["estimated_calls"] == 1
    assert tu_summary["call_details"][0]["status"] == ("failed" if exc else "completed")


@pytest.mark.asyncio
async def test_parallel_summaries_run_concurrently_within_semaphore_cap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    in_flight = 0
    max_in_flight = 0
    started = 0
    cap_reached = asyncio.Event()
    release = asyncio.Event()
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120)

    class _BarrierCompletions:
        async def create(self, **kwargs: Any) -> Any:
            nonlocal in_flight, max_in_flight, started
            in_flight += 1
            started += 1
            max_in_flight = max(max_in_flight, in_flight)
            if in_flight == MAX_PARALLEL_TOOL_SUMMARIES:
                cap_reached.set()
            try:
                await release.wait()
            finally:
                in_flight -= 1
            msg = SimpleNamespace(content="``FINISH``\nParallel summary.")
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)

    client = SimpleNamespace(chat=SimpleNamespace(completions=_BarrierCompletions()))
    pipeline = _make_pipeline(monkeypatch, _FakeRegistry({}))
    host, citations, queue = _make_host(pipeline, client, tmp_path)

    batch_size = MAX_PARALLEL_TOOL_SUMMARIES + 2
    tool_calls = [
        {"id": f"tc-{i}", "name": "web_search", "arguments": json.dumps({"query": f"q-{i}"})}
        for i in range(batch_size)
    ]
    outcome = DispatchOutcome(
        tool_messages=[
            {
                "role": "tool",
                "tool_call_id": f"tc-{i}",
                "name": "web_search",
                "content": f"Raw evidence {i}",
            }
            for i in range(batch_size)
        ],
        tool_call_statuses={f"tc-{i}": "ok" for i in range(batch_size)},
    )

    run_task = asyncio.create_task(host._summarise_and_record(tool_calls, outcome))
    await asyncio.wait_for(cap_reached.wait(), timeout=2.0)
    await asyncio.sleep(0)
    assert in_flight == MAX_PARALLEL_TOOL_SUMMARIES
    assert started == MAX_PARALLEL_TOOL_SUMMARIES

    release.set()
    await asyncio.wait_for(run_task, timeout=2.0)

    assert max_in_flight == MAX_PARALLEL_TOOL_SUMMARIES
    assert started == batch_size
    assert [tr.citation_id for tr in queue.blocks[0].tool_traces] == [
        f"CIT-1-0{i + 1}" for i in range(batch_size)
    ]
    assert len(citations.get_all_citations()) == batch_size
    assert pipeline.usage.calls == batch_size
    assert pipeline.usage.total_tokens == batch_size * 120


@pytest.mark.asyncio
async def test_parallel_summaries_preserve_citation_order_on_out_of_order_completion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pipeline = _make_pipeline(monkeypatch, _FakeRegistry({}))
    host, citations, queue = _make_host(pipeline, None, tmp_path)

    llm_queries = ["q-0", "q-2", "q-3", "q-4"]
    gates = {q: asyncio.Event() for q in llm_queries}
    entered: list[str] = []
    all_entered = asyncio.Event()
    completed: list[str] = []

    async def _controlled_summary(
        *, tool_name: str, query: str, raw_answer: str, client: Any
    ) -> str:
        entered.append(query)
        if len(entered) == len(llm_queries):
            all_entered.set()
        await gates[query].wait()
        completed.append(query)
        return f"Summary for {query}"

    monkeypatch.setattr(pipeline, "_summarise_tool_result", _controlled_summary)

    tool_calls = [
        {"id": "tc-0", "name": "web_search", "arguments": json.dumps({"query": "q-0"})},
        {"id": "tc-1", "name": "web_search", "arguments": json.dumps({"query": "q-1"})},
        {"id": "tc-2", "name": "web_search", "arguments": json.dumps({"query": "q-2"})},
        {"id": "tc-3", "name": "paper_search", "arguments": json.dumps({"query": "q-3"})},
        {"id": "tc-4", "name": "web_search", "arguments": json.dumps({"query": "q-4"})},
    ]
    outcome = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "tc-0", "name": "web_search", "content": "raw-0"},
            {"role": "tool", "tool_call_id": "tc-1", "name": "web_search", "content": ""},
            {"role": "tool", "tool_call_id": "tc-2", "name": "web_search", "content": "raw-2"},
            {"role": "tool", "tool_call_id": "tc-3", "name": "paper_search", "content": "raw-3"},
            {"role": "tool", "tool_call_id": "tc-4", "name": "web_search", "content": "raw-4"},
        ],
        tool_call_statuses={
            "tc-0": "ok",
            "tc-1": "empty_content",
            "tc-2": "ok",
            "tc-3": "ok",
            "tc-4": "ok",
        },
        tool_metadata_by_id={
            "tc-1": {
                "citations": [
                    {
                        "title": "Structured Source",
                        "url": "https://example.org/structured",
                        "snippet": "Fast path",
                    }
                ]
            }
        },
    )

    run_task = asyncio.create_task(host._summarise_and_record(tool_calls, outcome))
    await asyncio.wait_for(all_entered.wait(), timeout=2.0)

    # Release in scrambled reverse order so tasks complete out of order.
    release_order = ["q-4", "q-2", "q-3", "q-0"]
    for q in release_order:
        gates[q].set()
        while q not in completed:
            await asyncio.sleep(0)

    await asyncio.wait_for(run_task, timeout=2.0)

    assert completed == release_order
    traces = queue.blocks[0].tool_traces
    assert [(tr.citation_id, tr.query) for tr in traces] == [
        ("CIT-1-01", "q-0"),
        ("CIT-1-02", "q-1"),
        ("CIT-1-03", "q-2"),
        ("CIT-1-04", "q-3"),
        ("CIT-1-05", "q-4"),
    ]
    assert outcome.tool_messages[0]["content"] == "[CIT-1-01] Summary for q-0"
    assert outcome.tool_messages[1]["content"].startswith("[CIT-1-02]")
    assert "Structured Source" in outcome.tool_messages[1]["content"]
    assert outcome.tool_messages[2]["content"] == "[CIT-1-03] Summary for q-2"
    assert outcome.tool_messages[3]["content"] == "[CIT-1-04] Summary for q-3"
    assert outcome.tool_messages[4]["content"] == "[CIT-1-05] Summary for q-4"
    assert list(citations.get_all_citations().keys()) == [
        "CIT-1-01",
        "CIT-1-02",
        "CIT-1-03",
        "CIT-1-04",
        "CIT-1-05",
    ]


@pytest.mark.asyncio
async def test_parallel_summaries_isolate_provider_fallback_and_unexpected_exception(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # 1. Provider exception inside _summarise_tool_result falls back cleanly and preserves usage.
    class _FlakyCompletions:
        async def create(self, **kwargs: Any) -> Any:
            user_text = kwargs["messages"][-1]["content"]
            if "Raw body q-1" in user_text:
                raise RuntimeError("transient 503")
            label = "q-0" if "Raw body q-0" in user_text else "q-2"
            msg = SimpleNamespace(content=f"``FINISH``\nSummary {label}")
            usage = SimpleNamespace(prompt_tokens=80, completion_tokens=20, total_tokens=100)
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)

    raw_client = SimpleNamespace(chat=SimpleNamespace(completions=_FlakyCompletions()))
    instrumented = instrument_client(raw_client, provider="openai", model="gpt-4o-mini")
    turn_usage = TurnUsage()
    monkeypatch.setattr("deeptutor.services.llm.usage_ledger.record_call", lambda *a, **kw: None)

    pipeline = _make_pipeline(monkeypatch, _FakeRegistry({}))
    host, citations, queue = _make_host(pipeline, instrumented, tmp_path / "fallback")
    tool_calls = [
        {"id": f"tc-{i}", "name": "web_search", "arguments": json.dumps({"query": f"q-{i}"})}
        for i in range(3)
    ]
    outcome = DispatchOutcome(
        tool_messages=[
            {
                "role": "tool",
                "tool_call_id": f"tc-{i}",
                "name": "web_search",
                "content": f"Raw body q-{i}",
            }
            for i in range(3)
        ],
        tool_call_statuses={f"tc-{i}": "ok" for i in range(3)},
    )

    token = current_usage.set(turn_usage)
    try:
        await host._summarise_and_record(tool_calls, outcome)
    finally:
        current_usage.reset(token)

    assert outcome.tool_messages[0]["content"] == "[CIT-1-01] Summary q-0"
    assert outcome.tool_messages[1]["content"] == "[CIT-1-02] Raw body q-1"
    assert outcome.tool_messages[2]["content"] == "[CIT-1-03] Summary q-2"
    assert len(queue.blocks[0].tool_traces) == 3
    assert set(citations.get_all_citations()) == {"CIT-1-01", "CIT-1-02", "CIT-1-03"}
    assert pipeline.usage.calls == 2
    assert pipeline.usage.total_tokens == 200
    tu_summary = turn_usage.summary()
    assert tu_summary is not None
    assert tu_summary["total_calls"] == 3

    # 2. Unexpected exception escaping _summarise_tool_result is isolated to that item.
    pipeline2 = _make_pipeline(monkeypatch, _FakeRegistry({}))
    host2, citations2, queue2 = _make_host(pipeline2, None, tmp_path / "escape")

    async def _raising_summary(*, tool_name: str, query: str, raw_answer: str, client: Any) -> str:
        if query == "q-1":
            raise ValueError("unexpected summariser crash")
        return f"OK {query}"

    monkeypatch.setattr(pipeline2, "_summarise_tool_result", _raising_summary)
    outcome2 = DispatchOutcome(
        tool_messages=[
            {
                "role": "tool",
                "tool_call_id": f"tc-{i}",
                "name": "web_search",
                "content": f"Raw body q-{i}",
            }
            for i in range(3)
        ],
        tool_call_statuses={f"tc-{i}": "ok" for i in range(3)},
    )

    await host2._summarise_and_record(tool_calls, outcome2)

    assert outcome2.tool_messages[0]["content"] == "[CIT-1-01] OK q-0"
    assert outcome2.tool_messages[1]["content"] == "Raw body q-1"
    assert outcome2.tool_messages[2]["content"] == "[CIT-1-02] OK q-2"
    assert [tr.citation_id for tr in queue2.blocks[0].tool_traces] == ["CIT-1-01", "CIT-1-02"]
    assert set(citations2.get_all_citations()) == {"CIT-1-01", "CIT-1-02"}


@pytest.mark.asyncio
async def test_parallel_summaries_cancel_propagates_and_cleans_up_in_flight_tasks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pipeline = _make_pipeline(monkeypatch, _FakeRegistry({}))
    host, citations, queue = _make_host(pipeline, None, tmp_path)

    started: list[str] = []
    cancelled: list[str] = []
    cleaned_up: list[str] = []
    slots_filled = asyncio.Event()
    never_set = asyncio.Event()

    async def _blocking_summary(*, tool_name: str, query: str, raw_answer: str, client: Any) -> str:
        started.append(query)
        if len(started) == MAX_PARALLEL_TOOL_SUMMARIES:
            slots_filled.set()
        try:
            await never_set.wait()
            return f"Summary {query}"
        except asyncio.CancelledError:
            cancelled.append(query)
            raise
        finally:
            cleaned_up.append(query)

    monkeypatch.setattr(pipeline, "_summarise_tool_result", _blocking_summary)

    batch_size = MAX_PARALLEL_TOOL_SUMMARIES + 2
    tool_calls = [
        {"id": f"tc-{i}", "name": "web_search", "arguments": json.dumps({"query": f"q-{i}"})}
        for i in range(batch_size)
    ]
    outcome = DispatchOutcome(
        tool_messages=[
            {
                "role": "tool",
                "tool_call_id": f"tc-{i}",
                "name": "web_search",
                "content": f"Raw {i}",
            }
            for i in range(batch_size)
        ],
        tool_call_statuses={f"tc-{i}": "ok" for i in range(batch_size)},
    )

    outer_task = asyncio.create_task(host._summarise_and_record(tool_calls, outcome))
    await asyncio.wait_for(slots_filled.wait(), timeout=2.0)

    outer_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outer_task

    assert len(started) == MAX_PARALLEL_TOOL_SUMMARIES
    assert set(cancelled) == set(started)
    assert set(cleaned_up) == set(started)
    assert queue.blocks[0].tool_traces == []
    assert citations.get_all_citations() == {}
    assert all(not m["content"].startswith("[CIT-") for m in outcome.tool_messages)


@pytest.mark.asyncio
async def test_parallel_summaries_skip_non_ok_and_non_citable_in_mixed_batch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pipeline = _make_pipeline(monkeypatch, _FakeRegistry({}))
    host, citations, queue = _make_host(pipeline, None, tmp_path)

    in_flight = 0
    max_in_flight = 0
    seen_queries: list[str] = []
    all_three_active = asyncio.Event()
    release = asyncio.Event()

    async def _barrier_summary(*, tool_name: str, query: str, raw_answer: str, client: Any) -> str:
        nonlocal in_flight, max_in_flight
        seen_queries.append(query)
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        if in_flight == 3:
            all_three_active.set()
        try:
            await release.wait()
        finally:
            in_flight -= 1
        return f"Summarised {query}"

    monkeypatch.setattr(pipeline, "_summarise_tool_result", _barrier_summary)

    tool_calls = [
        {"id": "t-err", "name": "web_search", "arguments": json.dumps({"query": "err"})},
        {"id": "t-dup", "name": "web_search", "arguments": json.dumps({"query": "dup"})},
        {"id": "t-skip", "name": "web_search", "arguments": json.dumps({"query": "skip"})},
        {"id": "t-amb", "name": "web_search", "arguments": json.dumps({"query": "amb"})},
        {"id": "t-noncit", "name": "workspace_list", "arguments": json.dumps({"query": "ws"})},
        {"id": "t-blank", "name": "web_search", "arguments": json.dumps({"query": "blank"})},
        {"id": "t-ok1", "name": "web_search", "arguments": json.dumps({"query": "ok-1"})},
        {"id": "t-empty", "name": "web_search", "arguments": json.dumps({"query": "empty-meta"})},
        {"id": "t-ok2", "name": "paper_search", "arguments": json.dumps({"query": "ok-2"})},
        {"id": "t-ok3", "name": "web_search", "arguments": json.dumps({"query": "ok-3"})},
    ]
    outcome = DispatchOutcome(
        tool_messages=[
            {"role": "tool", "tool_call_id": "t-err", "name": "web_search", "content": "503"},
            {"role": "tool", "tool_call_id": "t-dup", "name": "web_search", "content": "dup stub"},
            {"role": "tool", "tool_call_id": "t-skip", "name": "web_search", "content": "skipped"},
            {"role": "tool", "tool_call_id": "t-amb", "name": "web_search", "content": "ambiguous"},
            {
                "role": "tool",
                "tool_call_id": "t-noncit",
                "name": "workspace_list",
                "content": "dir listing",
            },
            {"role": "tool", "tool_call_id": "t-blank", "name": "web_search", "content": "   "},
            {"role": "tool", "tool_call_id": "t-ok1", "name": "web_search", "content": "body 1"},
            {"role": "tool", "tool_call_id": "t-empty", "name": "web_search", "content": ""},
            {"role": "tool", "tool_call_id": "t-ok2", "name": "paper_search", "content": "body 2"},
            {"role": "tool", "tool_call_id": "t-ok3", "name": "web_search", "content": "body 3"},
        ],
        tool_call_statuses={
            "t-err": "error",
            "t-dup": "duplicate",
            "t-skip": "skipped",
            "t-amb": "ambiguous",
            "t-noncit": "ok",
            "t-blank": "ok",
            "t-ok1": "ok",
            "t-empty": "empty_content",
            "t-ok2": "ok",
            "t-ok3": "ok",
        },
        tool_metadata_by_id={
            "t-empty": {"citations": [{"title": "Meta Doc", "url": "https://example.org/meta"}]}
        },
    )

    run_task = asyncio.create_task(host._summarise_and_record(tool_calls, outcome))
    await asyncio.wait_for(all_three_active.wait(), timeout=2.0)
    release.set()
    await asyncio.wait_for(run_task, timeout=2.0)

    msg_by_id = {m["tool_call_id"]: m["content"] for m in outcome.tool_messages}
    assert seen_queries == ["ok-1", "ok-2", "ok-3"]
    assert max_in_flight == 3
    for untouched_id in ("t-err", "t-dup", "t-skip", "t-amb", "t-noncit", "t-blank"):
        assert not msg_by_id[untouched_id].startswith("[CIT-")
    assert msg_by_id["t-ok1"] == "[CIT-1-01] Summarised ok-1"
    assert msg_by_id["t-empty"].startswith("[CIT-1-02]")
    assert "Meta Doc" in msg_by_id["t-empty"]
    assert msg_by_id["t-ok2"] == "[CIT-1-03] Summarised ok-2"
    assert msg_by_id["t-ok3"] == "[CIT-1-04] Summarised ok-3"
    assert [tr.citation_id for tr in queue.blocks[0].tool_traces] == [
        "CIT-1-01",
        "CIT-1-02",
        "CIT-1-03",
        "CIT-1-04",
    ]
    assert len(citations.get_all_citations()) == 4

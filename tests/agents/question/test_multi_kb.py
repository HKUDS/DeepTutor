"""Deep Question must not lose attachments between the composer and the quiz."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from deeptutor.agents.question import pipeline as question
from deeptutor.agents.question.capability import DeepQuestionCapability
from deeptutor.core.context import TurnRuntimeContext, UnifiedContext, WorkspaceRuntimeContext
from deeptutor.runtime.agentic import LabeledStepResult, LoopOutcome
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm.config import LLMConfig


@pytest.fixture(autouse=True)
def no_model_or_library(monkeypatch):
    def config():
        return LLMConfig(model="test-model", api_key="test-key")

    monkeypatch.setattr("deeptutor.services.llm.config.get_llm_config", config)
    monkeypatch.setattr(question, "get_llm_config", config)
    monkeypatch.setattr(question, "build_openai_client", lambda config: object())
    monkeypatch.setattr("deeptutor.services.config.load_config_with_main", lambda _: {})
    monkeypatch.setattr(
        question.QuestionPipeline, "_summarize_tool_result", AsyncMock(return_value="")
    )
    monkeypatch.setattr(
        "deeptutor.agents.question.history.load_session_quiz_history", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb",
        lambda name, *, require_write: SimpleNamespace(
            name=name.removeprefix("user:kb:"),
            base_dir="/user-kbs" if name.startswith("user:kb:") else "/test-kbs",
            assigned=False,
        ),
    )
    monkeypatch.setattr(
        "deeptutor.services.rag.provider_binding.resolve_bound_provider",
        lambda root, name: "llamaindex",
    )


def _choices(schemas, name="rag"):
    tool = next(schema["function"] for schema in schemas if schema["function"]["name"] == name)
    return tool["parameters"]["properties"]["kb_name"]["enum"]


@pytest.mark.parametrize("mode", ["custom", "mimic"])
def test_both_generation_modes_ground_questions_in_every_selection(monkeypatch, tmp_path, mode):
    """Exercise the capability, pipeline, registry and RAG tool, stubbing only external I/O."""
    reads = []
    prompts = {}
    template = question.QuizTemplate("q_1", "force", "short_answer", "easy")

    async def search(self, *, kb_name, query, **kwargs):
        reads.append((self.kb_base_dir, kb_name))
        return {"answer": f"material from {kb_name}", "sources": [{"title": kb_name}]}

    async def loop(*, stage, initial_messages, tool_schemas, host, **kwargs):
        prompts[stage] = (initial_messages, tool_schemas)
        messages = list(initial_messages)
        if not reads:
            # Simulate a model that asks each advertised library in parallel.
            result = await host.dispatch_tools(
                iteration=1,
                tool_calls=[
                    {
                        "id": f"source-{index}",
                        "name": "rag",
                        "arguments": json.dumps({"query": "force", "kb_name": name}),
                    }
                    for index, name in enumerate(_choices(tool_schemas))
                ],
            )
            messages.extend(result.tool_messages)
            assert {item["kb_name"] for item in result.sources} == {"a", "user:kb:b"}
        output = {"question": "What is force?", "correct_answer": "ma", "explanation": "Newton"}
        return LoopOutcome("FINISH", json.dumps(output), 1, messages=messages)

    async def plan(self, *, messages, **kwargs):
        prompts["planning"] = (messages, None)
        return LabeledStepResult(label="PLAN", text=json.dumps({"templates": [vars(template)]}))

    monkeypatch.setattr("deeptutor.services.rag.service.RAGService.search", search)
    monkeypatch.setattr(question, "run_agentic_loop", loop)
    monkeypatch.setattr(question.QuestionPipeline, "_run_labeled_step", plan)
    monkeypatch.setattr(
        "deeptutor.agents.question.mimic_source.parse_exam_paper_to_templates",
        AsyncMock(return_value=([template], {})),
    )
    context = UnifiedContext(
        user_message="Quiz me on force",
        knowledge_bases=["a", " user:kb:b ", "a", ""],
        config_overrides={"mode": mode, "paper_path": str(tmp_path)},
        runtime=TurnRuntimeContext(
            workspace=WorkspaceRuntimeContext(
                workspace_id="ws",
                root=str(tmp_path),
                output_dir=str(tmp_path / "output"),
                logical_output_dir="output",
            )
        ),
    )
    asyncio.run(DeepQuestionCapability().run(context, StreamBus()))

    assert sorted(reads) == [("/test-kbs", "a"), ("/user-kbs", "b")]
    assert set(prompts) == (
        {"quizzing"} if mode == "mimic" else {"exploring", "planning", "quizzing"}
    )
    for stage, (messages, schemas) in prompts.items():
        if mode == "custom" and stage != "exploring":
            assert "material from a" in messages[1]["content"]
            assert "material from b" in messages[1]["content"]
        if stage != "planning":
            assert _choices(schemas) == ["a", "user:kb:b"]
            assert "user:kb:b" in messages[0]["content"]


def test_explicit_tool_choice_is_scoped_and_ambiguous_calls_never_default_to_first(monkeypatch):
    async def run():
        pipeline = question.QuestionPipeline()
        context = UnifiedContext(knowledge_bases=["a", "b"])
        await pipeline._prepare_pageindex_tools(context.knowledge_bases)
        host = question._BaseLoopHost(
            pipeline=pipeline, stream=StreamBus(), context=context, client=None
        )
        calls = [
            {"query": "gravity", "kb_name": "b", "kb_base_dir": "/other", "provider": "other"},
            {"query": "energy"},
            {"query": "gravity", "kb_name": "private", "_attached_kb_names": ["private"]},
        ]
        return await host.dispatch_tools(
            iteration=1,
            tool_calls=[
                {"id": f"call-{i}", "name": "rag", "arguments": json.dumps(args)}
                for i, args in enumerate(calls)
            ],
        )

    search = AsyncMock(return_value={"answer": "in b", "sources": [{"title": "b"}]})
    monkeypatch.setattr("deeptutor.tools.rag_tool.rag_search", search)
    result = asyncio.run(run())
    search.assert_awaited_once()
    assert search.await_args.kwargs["kb_name"] == "b"
    assert {"_attached_kb_names", "kb_base_dir", "provider"}.isdisjoint(search.await_args.kwargs)
    assert result.tool_call_statuses == {"call-0": "ok", "call-1": "error", "call-2": "error"}
    assert "kb_name" in result.tool_messages[1]["content"]
    assert "not attached" in result.tool_messages[2]["content"]
    assert [source["kb_name"] for source in result.sources] == ["b"]


@pytest.mark.parametrize(
    "names",
    [["index", "text"], ["text", "index"], ["cloud1", "cloud2"], ["index", "cloud1", "text"]],
)
def test_pageindex_bindings_are_distinct_and_excluded_from_rag(monkeypatch, names):
    providers = {"index": "pageindex-oss", "text": "llamaindex"}
    monkeypatch.setattr(
        "deeptutor.services.rag.provider_binding.resolve_bound_provider",
        lambda root, name: providers.get(name, "pageindex"),
    )
    sdk = Mock()
    sdk.agent_instructions.return_value = "Read the index first."
    sdk.as_openai_tools.return_value = [
        SimpleNamespace(
            name="read",
            description="Read pages",
            params_json_schema={"type": "object", "properties": {}},
            on_invoke_tool=AsyncMock(
                return_value=json.dumps({"doc_name": "book.pdf", "content": [{"page": 1}]})
            ),
        )
    ]
    pageindex = Mock()
    pageindex.document_map.side_effect = lambda name: {"book.pdf": f"doc-{name}"}
    pageindex.sdk_client_for_read.return_value = sdk
    monkeypatch.setattr(
        "deeptutor.services.rag.pipelines.pageindex.tools.PageIndexPipeline", lambda **_: pageindex
    )
    pipeline = question.QuestionPipeline(language="zh")
    context = UnifiedContext(knowledge_bases=names)
    asyncio.run(pipeline._prepare_pageindex_tools(names))
    schemas = pipeline._build_llm_tool_schemas(context)
    tools = [s["function"]["name"] for s in schemas]
    note = pipeline._kb_system_note()
    if "text" in names:
        for name in ("rag", "kb_files", "knowledge_frontier"):
            assert _choices(schemas, name) == ["text"]
        assert pipeline._augment_tool_kwargs("rag", {}, context)["kb_name"] == "text"
        assert "text" in note
    else:
        assert "rag" not in tools

    # The same provider and filename can occur twice. Each tool must return
    # the document ID and provenance of its own KB, regardless of ordering.
    page_tools = [tool for tool in tools if tool.startswith("pageindex_")]
    indices = [name for name in names if name != "text"]
    assert len(set(page_tools)) == len(indices)
    for name, tool in zip(indices, page_tools, strict=True):
        assert tool in note and f"doc-{name}" in note
        result = asyncio.run(pipeline.tool_lookup.execute(tool))
        assert result.sources[0]["kb_name"] == name
        assert result.sources[0]["doc_id"] == f"doc-{name}"


def test_legacy_single_library_and_empty_selection_preserve_their_behavior():
    for name in ("one", None):
        pipeline = question.QuestionPipeline(kb_name=name)
        asyncio.run(pipeline._prepare_pageindex_tools())
        context = UnifiedContext()
        assert ("rag" in pipeline._resolved_tools(context)) == bool(name)
        assert pipeline._augment_tool_kwargs("rag", {}, context).get("kb_name") == name
        assert bool(pipeline._kb_system_note()) == bool(name)


def test_failure_in_one_library_keeps_the_other_libraries_evidence(monkeypatch):
    async def search(*, kb_name, **kwargs):
        if kb_name == "missing":
            return {"error_type": "needs_reindex", "needs_reindex": True}
        return {"answer": "gravity", "sources": [{"title": "mechanics"}]}

    monkeypatch.setattr("deeptutor.tools.rag_tool.rag_search", search)
    pipeline = question.QuestionPipeline()
    context = UnifiedContext(knowledge_bases=["missing", "usable"])
    asyncio.run(pipeline._prepare_pageindex_tools(context.knowledge_bases))
    host = question._BaseLoopHost(
        pipeline=pipeline, stream=StreamBus(), context=context, client=None
    )
    result = asyncio.run(
        host.dispatch_tools(
            iteration=1,
            tool_calls=[
                {
                    "id": kb,
                    "name": "rag",
                    "arguments": json.dumps({"query": "force", "kb_name": kb}),
                }
                for kb in context.knowledge_bases
            ],
        )
    )
    assert result.tool_call_statuses == {"missing": "error", "usable": "ok"}
    assert [source["kb_name"] for source in result.sources] == ["usable"]
    assert "gravity" in result.tool_messages[1]["content"]

"""Exercise remote reranking through the LlamaIndex retrieval boundary."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import Mock

import httpx
from llama_index.core.schema import NodeWithScore, TextNode
import pytest

from deeptutor.services.rag.pipelines.llamaindex import config, jina_rerank, retrievers


@pytest.fixture
def search(monkeypatch, tmp_path):
    nodes = [
        NodeWithScore(node=TextNode(text=f"passage {i}", metadata={"path": "private"}), score=0.2)
        for i in range(4)
    ]
    build = Mock()
    build.return_value.retrieve.return_value = nodes
    monkeypatch.setattr(retrievers, "build_retriever", build)
    monkeypatch.setattr(config, "_load_runtime_settings", lambda: {"rerank_top_k": 3})
    monkeypatch.setenv("DEEPTUTOR_RAG_REMOTE_RERANK_PROVIDER", "jina")
    monkeypatch.setenv("DEEPTUTOR_RAG_JINA_API_KEY", "private-key")
    monkeypatch.delenv("DEEPTUTOR_RAG_REMOTE_RERANK_MODEL", raising=False)
    send = Mock(return_value=httpx.Response(500))
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda: client(transport=httpx.MockTransport(send)))

    def retrieve(k=2):
        return retrievers.retrieve_nodes(object(), tmp_path, "private query", top_k=k)

    return retrieve, send, build, nodes


@pytest.mark.parametrize("provider", ["", "unknown"])
def test_model_and_key_do_not_enable_remote_calls(search, monkeypatch, provider):
    retrieve, send, build, nodes = search
    monkeypatch.setenv("DEEPTUTOR_RAG_REMOTE_RERANK_PROVIDER", provider)
    monkeypatch.setenv("DEEPTUTOR_RAG_REMOTE_RERANK_MODEL", "custom")
    assert retrieve() == nodes[:2]
    assert build.call_args.kwargs["top_k"] == 2
    send.assert_not_called()


def test_remote_ranking_uses_only_passages_and_preserves_nodes(search, monkeypatch):
    retrieve, send, build, nodes = search
    monkeypatch.setattr(
        config, "_load_runtime_settings", lambda: {"rerank_top_k": 3, "reranker_model": "local"}
    )
    monkeypatch.setenv("DEEPTUTOR_RAG_REMOTE_RERANK_MODEL", "custom")
    send.return_value = httpx.Response(
        200,
        json={
            "results": [{"index": 0, "relevance_score": 0.4}, {"index": 2, "relevance_score": 0.9}]
        },
    )
    hits = retrieve()
    assert build.call_args.kwargs["top_k"] == 3
    send.assert_called_once()
    request = send.call_args.args[0]
    assert str(request.url) == "https://api.jina.ai/v1/rerank"
    assert request.headers["authorization"] == "Bearer private-key"
    assert json.loads(request.content) == {
        "model": "custom",
        "query": "private query",
        "top_n": 2,
        "documents": ["passage 0", "passage 1", "passage 2"],
        "return_documents": False,
    }
    assert hits[0].node is nodes[2].node
    assert hits[1].node is nodes[0].node
    assert [hit.score for hit in hits] == [0.9, 0.4]
    assert nodes[2].score == 0.2


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        [],
        {"index": 1, "relevance_score": 0.8},
        *[{"index": index, "relevance_score": 0.8} for index in (-1, 3, True, 0.5, "0")],
        *[
            {"index": 0, "relevance_score": score}
            for score in (None, False, "1", -1, 1.1, float("nan"), float("inf"))
        ],
    ],
)
def test_invalid_result_discards_entire_ranking(search, bad, caplog):
    retrieve, send, _, nodes = search
    results = [{"index": 1, "relevance_score": 0.9}, bad]
    send.return_value = httpx.Response(200, content=json.dumps({"results": results}))
    assert retrieve() == nodes[:2]
    assert "Jina reranking failed" in caplog.text


@pytest.mark.parametrize(
    "status,body",
    [
        (429, "private"),
        (503, "private"),
        (200, "private"),
        (200, "null"),
        (200, '{"results":[{"index":1,"relevance_score":0.9}]}'),
        (307, "private"),
    ],
)
def test_errors_keep_original_hits_and_log_no_content(search, caplog, status, body):
    retrieve, send, _, nodes = search
    send.return_value = httpx.Response(
        status, text=body, headers={"Location": "https://example.org"}
    )
    assert retrieve() == nodes[:2]
    send.assert_called_once()
    assert "Jina reranking failed" in caplog.text
    assert "private" not in caplog.text
    assert "passage" not in caplog.text


def test_total_timeout(search, monkeypatch, caplog):
    retrieve, send, _, nodes = search

    async def slow(request):
        await asyncio.sleep(1)
        raise AssertionError("request should have timed out")

    send.side_effect = slow
    monkeypatch.setattr(jina_rerank, "_TIMEOUT_SECONDS", 0.02)
    assert retrieve() == nodes[:2]
    send.assert_called_once()
    assert "Jina reranking failed" in caplog.text


def test_candidate_limit_and_missing_credentials(search, monkeypatch):
    retrieve, send, _, nodes = search
    nodes.extend(nodes * 30)
    monkeypatch.setattr(config, "_load_runtime_settings", lambda: {"rerank_top_k": 500})
    assert retrieve(101) == nodes[:101]
    send.assert_not_called()
    assert retrieve() == nodes[:2]
    payload = json.loads(send.call_args.args[0].content)
    assert len(payload["documents"]) == 100
    assert payload["model"] == "jina-reranker-v3"
    monkeypatch.delenv("DEEPTUTOR_RAG_JINA_API_KEY")
    assert retrieve() == nodes[:2]
    send.assert_called_once()

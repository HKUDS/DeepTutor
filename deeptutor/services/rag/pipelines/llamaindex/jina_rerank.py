"""Opt-in Jina reranking for the synchronous LlamaIndex retrieval worker."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx
from llama_index.core.schema import MetadataMode, NodeWithScore

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 8
_MAX_CANDIDATES = 100


async def _request(query: str, documents: list[str], model: str, key: str, limit: int) -> Any:
    # Bound the whole request, including a response that arrives in slow chunks.
    async with asyncio.timeout(_TIMEOUT_SECONDS), httpx.AsyncClient() as client:
        response = await client.post(
            "https://api.jina.ai/v1/rerank",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model,
                "query": query,
                "documents": documents,
                "top_n": limit,
                "return_documents": False,
            },
        )
        response.raise_for_status()
        return response.json()


def _ranked_nodes(payload: Any, nodes: list[NodeWithScore], limit: int) -> list[NodeWithScore]:
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list) or len(results) != limit:
        raise ValueError("Unexpected result count")

    scores: dict[int, float] = {}
    for result in results:
        if not isinstance(result, dict):
            raise ValueError("Invalid result")
        index = result.get("index")
        score = result.get("relevance_score")
        if type(index) is not int or not 0 <= index < len(nodes) or index in scores:
            raise ValueError("Invalid result index")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
            raise ValueError("Invalid relevance score")
        scores[index] = score

    return [
        NodeWithScore(node=nodes[index].node, score=scores[index])
        for index in sorted(scores, key=scores.__getitem__, reverse=True)
    ]


def rerank_with_jina(
    query: str, nodes: list[NodeWithScore], *, top_k: int, model: str
) -> list[NodeWithScore]:
    """Keep the original hits intact if the remote ranking cannot be trusted."""
    limit = min(len(nodes), max(1, int(top_k)))
    if not query.strip() or not limit:
        return nodes[:limit]
    key = os.getenv("DEEPTUTOR_RAG_JINA_API_KEY", "").strip()
    if not key or limit > _MAX_CANDIDATES:
        logger.warning(
            "Jina reranking skipped (missing key or too many results). Keeping retrieval order."
        )
        return nodes[:limit]

    candidates = nodes[:_MAX_CANDIDATES]
    documents = [hit.node.get_content(metadata_mode=MetadataMode.NONE) for hit in candidates]
    try:
        payload = asyncio.run(_request(query, documents, model, key, limit))
        return _ranked_nodes(payload, candidates, limit)
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        # Provider bodies and transport errors may contain private request data.
        logger.warning("Jina reranking failed. Keeping retrieval order.")
        return nodes[:limit]

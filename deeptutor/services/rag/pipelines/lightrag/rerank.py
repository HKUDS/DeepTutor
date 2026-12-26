"""Local cross-encoder adapter for LightRAG's index-based reranking callback."""

from __future__ import annotations

import anyio

from deeptutor.services.rag.pipelines.llamaindex.rerank import _score_in_worker, _sigmoid


async def rerank_documents(
    model_name: str, query: str, documents: list[str], top_n: int | None = None
) -> list[dict]:
    """Score candidates in the shared reranker worker so Torch stays outside the API process.

    The worker is started with ``python -m``. A process pool that re-runs the server's
    ``__main__`` file cannot start when the server itself runs as
    ``python -m deeptutor_cli.main serve`` (as the desktop app does).
    """
    pairs = [(query, document) for document in documents]
    scores = await anyio.to_thread.run_sync(
        _score_in_worker, model_name, pairs, abandon_on_cancel=True
    )
    if scores is None:
        # LightRAG logs the failure and keeps the original chunk order.
        raise RuntimeError(f"reranker {model_name!r} is unavailable")
    ranked = sorted(
        ((index, _sigmoid(score)) for index, score in enumerate(scores) if score is not None),
        key=lambda item: item[1],
        reverse=True,
    )
    if top_n is not None:
        ranked = ranked[:top_n]
    return [{"index": index, "relevance_score": score} for index, score in ranked]

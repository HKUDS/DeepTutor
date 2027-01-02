import pytest

from deeptutor.services.config.embedding_endpoint import volcengine_embedding_endpoint
from deeptutor.services.embedding.adapters import (
    ADAPTER_BACKENDS,
    EmbeddingProviderError,
    EmbeddingRequest,
)


@pytest.mark.asyncio
async def test_ark_routes_and_preserves_batch_order(monkeypatch):
    adapter = ADAPTER_BACKENDS["volcengine"](
        {"api_key": "key", "model": "doubao-embedding-vision-251215"}
    )
    calls = []

    async def post(url, payload, headers, timeout, model):
        assert headers["Authorization"] == "Bearer key"
        calls.append((url, payload["input"]))
        if url.endswith("/multimodal"):
            return {"data": {"embedding": [len(calls), 1]}, "usage": {"total_tokens": 2}}
        return {"data": [{"index": 1, "embedding": [2, 0]}, {"index": 0, "embedding": [1, 0]}]}

    monkeypatch.setattr(adapter, "_post", post)
    result = await adapter.embed(
        EmbeddingRequest(
            [], adapter.model, contents=[{"text": "first"}, {"video": "https://example.org/clip"}]
        )
    )
    assert result.embeddings == [[1, 1], [2, 1]] and result.usage["total_tokens"] == 4
    assert calls[1] == (
        volcengine_embedding_endpoint(adapter.model),
        [{"type": "video_url", "video_url": {"url": "https://example.org/clip"}}],
    )
    result = await adapter.embed(EmbeddingRequest(["one", "two"], "doubao-embedding-text-240715"))
    assert calls[-1][0].endswith("/embeddings") and result.embeddings == [[1, 0], [2, 0]]
    with pytest.raises(EmbeddingProviderError):
        await adapter.embed(EmbeddingRequest(["one"], "doubao-embedding-text-240715"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "second", [{"index": 0}, {"index": 2}, {"index": True}, {"index": "1"}, {}]
)
async def test_ark_rejects_ambiguous_batch_indices(monkeypatch, second):
    adapter = ADAPTER_BACKENDS["volcengine"](
        {"api_key": "key", "model": "doubao-embedding-text-240715"}
    )

    async def post(*args):
        return {"data": [{"index": 0, "embedding": [1]}, {**second, "embedding": [2]}]}

    monkeypatch.setattr(adapter, "_post", post)
    with pytest.raises(EmbeddingProviderError, match="indices"):
        await adapter.embed(EmbeddingRequest(["one", "two"], adapter.model))


@pytest.mark.asyncio
async def test_ark_keeps_positional_batch_without_indices(monkeypatch):
    adapter = ADAPTER_BACKENDS["volcengine"](
        {"api_key": "key", "model": "doubao-embedding-text-240715"}
    )

    async def post(*args):
        return {"data": [{"embedding": [2]}, {"embedding": [1]}]}

    monkeypatch.setattr(adapter, "_post", post)
    result = await adapter.embed(EmbeddingRequest(["two", "one"], adapter.model))
    assert result.embeddings == [[2], [1]]

"""Regression tests for HKUDS/DeepTutor#3136 (0-dimensional signed index).

The fix gates `verify_embedding_connectivity()` so that an embedding model
without a known dimension (None or <= 0) is rejected *before* any embed call
is issued. A 0-dimensional model used to reach indexing and sign a FAISS index
meta that permanently fails the RAG preflight (`rag_prerequisite_missing`).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import deeptutor.services.rag.pipelines.llamaindex.embedding_adapter as adapter_module
from deeptutor.services.embedding.config import embedding_config_scope
from deeptutor.services.rag.pipelines.llamaindex.embedding_adapter import (
    EmbeddingDimensionUnknownError,
    verify_embedding_connectivity,
)

ADAPTER = "deeptutor.services.rag.pipelines.llamaindex.embedding_adapter"


def _make_config(dim, model="embed-gate", binding="openai"):
    return SimpleNamespace(
        model=model,
        dim=dim,
        binding=binding,
        base_url="https://example.test/v1/embeddings",
        api_version=None,
        send_dimensions=None,
        batch_size=10,
    )


class RecordingClient:
    """Embedding client stub that records every call it receives."""

    calls: list[tuple[str, ...]] = []

    def __init__(self, config):
        self.config = config
        RecordingClient.calls.append(("__init__", getattr(config, "model", None)))

    async def embed(self, texts, **kwargs):
        RecordingClient.calls.append(("embed", getattr(self.config, "model", None), len(texts)))
        return [[1.0] * max(int(getattr(self.config, "dim", 0) or 1), 1) for _ in texts]


@pytest.fixture
def recording_client(monkeypatch):
    """Route the adapter to a recording client and reset the call log."""
    RecordingClient.calls = []
    monkeypatch.setattr(
        adapter_module,
        "get_embedding_client",
        lambda *args, **kwargs: RecordingClient(adapter_module.get_embedding_config()),
    )
    return RecordingClient.calls


@pytest.mark.asyncio
async def test_none_dimension_raises_before_any_embed_call(recording_client, monkeypatch):
    """dimension=None must raise the gate error with zero embed calls issued."""
    config = _make_config(None)
    with embedding_config_scope(config):
        with pytest.raises(EmbeddingDimensionUnknownError) as exc_info:
            await verify_embedding_connectivity()
    assert not any(call[0] == "embed" for call in recording_client), (
        "no embed call may be issued when the dimension is unknown"
    )
    assert "embed-gate" in str(exc_info.value)


@pytest.mark.asyncio
async def test_zero_dimension_raises_before_any_embed_call(recording_client):
    """dimension=0 must raise the gate error with zero embed calls issued."""
    config = _make_config(0)
    with embedding_config_scope(config):
        with pytest.raises(EmbeddingDimensionUnknownError):
            await verify_embedding_connectivity()
    assert not any(call[0] == "embed" for call in recording_client)


@pytest.mark.asyncio
async def test_error_message_names_model_and_gives_actionable_hint(recording_client):
    """The gate error must name the model and explain how to resolve the dimension."""
    config = _make_config(0, model="missing-dim-model")
    with embedding_config_scope(config):
        with pytest.raises(EmbeddingDimensionUnknownError) as exc_info:
            await verify_embedding_connectivity()
    message = str(exc_info.value)
    assert "missing-dim-model" in message
    assert "dimension" in message.lower()
    assert "model catalog" in message.lower() or "settings" in message.lower()


@pytest.mark.asyncio
async def test_valid_dimension_passes_gate_and_reaches_embed(recording_client, monkeypatch):
    """A known positive dimension passes the gate and performs the smoke embed."""
    config = _make_config(1536)
    with embedding_config_scope(config):
        await verify_embedding_connectivity()
    assert any(call[0] == "embed" for call in recording_client), (
        "a valid dimension should reach the embed call"
    )


def test_gate_error_is_importable():
    """The bespoke exception must be part of the adapter's public surface."""
    from deeptutor.services.rag.pipelines.llamaindex.embedding_adapter import (
        EmbeddingDimensionUnknownError,
    )

    assert issubclass(EmbeddingDimensionUnknownError, RuntimeError)

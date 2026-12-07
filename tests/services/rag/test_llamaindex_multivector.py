"""Multi-vector (OmniEVIE) retrieval: the provider gate, the per-version store and MaxSim."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import zlib

import httpx
from llama_index.core import VectorStoreIndex
from llama_index.core.embeddings import MockEmbedding
from llama_index.core.schema import QueryBundle, TextNode
import numpy as np
import pytest

from deeptutor.services.config.embedding_endpoint import normalize_embedding_endpoint_for_display
from deeptutor.services.config.provider_runtime import resolve_embedding_runtime_config
from deeptutor.services.embedding.client import EmbeddingClient
from deeptutor.services.embedding.config import get_embedding_config
from deeptutor.services.rag.pipelines.llamaindex import multivector
from deeptutor.services.rag.pipelines.llamaindex import retrievers as retriever_module
from deeptutor.services.rag.pipelines.llamaindex.config import (
    HYBRID_PROFILE,
    VECTOR_PROFILE,
    RetrievalConfig,
)

_TEXTS = {
    "plants": "chlorophyll absorbs light and plants fix carbon into glucose",
    "revolution": "the revolution abolished the monarchy and proclaimed a republic",
    "trees": "a binary search tree keeps its keys in sorted order",
}


def _word(word: str) -> np.ndarray:
    vector = np.zeros(multivector.DIM, np.float32)
    vector[zlib.crc32(word.encode()) % multivector.DIM] = 1.0
    return vector


class _FakeServer:
    """The /v1/multivector contract: a document's words as unit vectors, int8 at
    scale 127; a query's words as float32 with uniform gate weights."""

    def __init__(self) -> None:
        self.documents: list[str] = []
        self.queries: list[str] = []

    def __call__(self, root: str, kind: str, texts: list[str]) -> list[dict]:
        assert root == "http://encoder:8116"
        out = []
        for i, text in enumerate(texts):
            words = list(dict.fromkeys(text.lower().replace("?", "").split()))
            vectors = np.stack([_word(w) for w in words])
            if kind == "document":
                self.documents.append(text)
                codes = np.round(vectors * multivector.SCALE).astype(np.int8)
                out.append(
                    {
                        "index": i,
                        "count": len(words),
                        "codes": base64.b64encode(codes.tobytes()).decode(),
                    }
                )
            else:
                self.queries.append(text)
                weights = np.ones(len(words), np.float32)
                out.append(
                    {
                        "index": i,
                        "count": len(words),
                        "vectors": base64.b64encode(vectors.tobytes()).decode(),
                        "weights": base64.b64encode(weights.tobytes()).decode(),
                    }
                )
        return out


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> _FakeServer:
    fake = _FakeServer()
    monkeypatch.setattr(multivector, "service_root", lambda config=None: "http://encoder:8116")
    monkeypatch.setattr(multivector, "_post", fake)
    return fake


@pytest.fixture
def version(tmp_path: Path) -> Path:
    """A persisted index version: three searchable nodes and one that is not."""
    embed = MockEmbedding(embed_dim=4)
    nodes = [
        TextNode(text=text, id_=node_id, embedding=[0.5] * 4) for node_id, text in _TEXTS.items()
    ]
    nodes.append(
        TextNode(
            text="an unparsed page",
            id_="pending",
            embedding=[0.5] * 4,
            metadata={"page_status": "pending"},
        )
    )
    VectorStoreIndex(nodes, embed_model=embed).storage_context.persist(persist_dir=str(tmp_path))
    with patch(
        "deeptutor.services.rag.pipelines.llamaindex.embedding_adapter.current_embedding",
        return_value=embed,
    ):
        yield tmp_path


def _load(version: Path):
    from deeptutor.services.rag.pipelines.llamaindex.vector_store import load_index

    return load_index(version)


def test_only_a_multi_vector_provider_turns_it_on() -> None:
    omnievie = SimpleNamespace(
        binding="omnievie", effective_url="http://encoder:8116/v1/embeddings"
    )
    assert multivector.service_root(omnievie) == "http://encoder:8116"
    assert (
        multivector.service_root(SimpleNamespace(binding="omnievie", base_url="http://e:8116/v1"))
        == "http://e:8116"
    )
    for binding in ("openai", "custom", "lemonade", ""):
        other = SimpleNamespace(binding=binding, effective_url="http://encoder:8116/v1/embeddings")
        assert multivector.service_root(other) is None


@pytest.mark.asyncio
async def test_omnievie_profile_is_keyless_and_sends_one_text_a_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = {
        "version": 1,
        "services": {
            "embedding": {
                "active_profile_id": "p",
                "active_model_id": "m",
                "profiles": [
                    {
                        "id": "p",
                        "name": "OmniEVIE",
                        "binding": "omnievie",
                        "base_url": "http://localhost:8116/v1/embeddings",
                        "api_key": "",
                        "models": [
                            {
                                "id": "m",
                                "name": "OmniEVIE-4B",
                                "model": "omnievie-4b",
                                "dimension": 64,
                            }
                        ],
                    }
                ],
            }
        },
    }
    resolved = resolve_embedding_runtime_config(catalog=catalog)
    assert resolved.provider_name == "omnievie"
    assert resolved.provider_mode == "local"
    assert resolved.dimension == 64
    assert normalize_embedding_endpoint_for_display("omnievie", "http://localhost:8116/v1") == (
        "http://localhost:8116/v1/embeddings"
    )

    # The profile keeps the default batch of 10; the provider caps each request at one.
    batches: list[int] = []

    class _Adapter:
        SUPPORTS_INPUT_TYPE = False

        def __init__(self, config: dict) -> None:
            pass

        async def embed(self, request):
            batches.append(len(request.texts))
            return SimpleNamespace(embeddings=[[0.125] * 64 for _ in request.texts])

    monkeypatch.setattr(
        "deeptutor.services.embedding.client._resolve_adapter_class", lambda _b: _Adapter
    )
    client = EmbeddingClient(get_embedding_config(catalog=catalog))
    assert len(await client.embed(["a", "b", "c"])) == 3
    assert batches == [1, 1, 1]


def test_post_speaks_the_api_and_reports_server_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/multivector"
        body = json.loads(request.content)
        if body == {"input": ["q"], "kind": "query"}:
            return httpx.Response(200, json={"data": [{"index": 0, "count": 1}]})
        return httpx.Response(500, json={"error": {"message": "encoder exited"}})

    real_client = httpx.Client
    monkeypatch.setattr(
        multivector.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )

    assert multivector._post("http://encoder:8116", "query", ["q"]) == [{"index": 0, "count": 1}]
    with pytest.raises(RuntimeError, match="answered 500.*encoder exited"):
        multivector._post("http://encoder:8116", "document", ["d"])


def test_maxsim_matches_the_noise_floor_formula() -> None:
    rng = np.random.default_rng(0)
    counts = [3, 7, 1, 5]
    parts = [
        np.round(rng.uniform(-1, 1, (n, multivector.DIM)) * 127).astype(np.int8) for n in counts
    ]
    offsets = np.concatenate(([0], np.cumsum(counts)))
    store = multivector._Store(
        np.array([f"n{i}" for i in range(4)]), np.array(["d"] * 4), offsets, np.concatenate(parts)
    )
    query = rng.standard_normal((6, multivector.DIM)).astype(np.float32)
    query /= np.linalg.norm(query, axis=1, keepdims=True)
    weights = rng.uniform(0.5, 1.5, 6).astype(np.float32)

    got = multivector.maxsim_scores(store, query, weights, np.array([2, 0, 3]))

    def reference(codes: np.ndarray) -> float:
        best = (query @ (codes.astype(np.float32) / 127).T).max(axis=1)
        return float((weights * (best + 2.5 * np.maximum(best - 0.38, 0))).sum())

    np.testing.assert_allclose(
        got, [reference(parts[2]), reference(parts[0]), reference(parts[3])], rtol=1e-5
    )


def test_store_skips_unsearchable_nodes_and_reuses_known_vectors(
    server: _FakeServer, version: Path, tmp_path_factory
) -> None:
    assert multivector.build_store(version) == 3
    assert sorted(server.documents) == sorted(_TEXTS.values())
    store = multivector.load_store(version)
    assert sorted(store.ids) == sorted(_TEXTS)

    # A copy of the version (what an add starts from) asks only for new text.
    copy = tmp_path_factory.mktemp("copy")
    _load(version).storage_context.persist(persist_dir=str(copy))
    server.documents.clear()
    assert multivector.build_store(copy, previous=version) == 3
    assert server.documents == []


def test_maxsim_retriever_ranks_and_scopes(server: _FakeServer, version: Path) -> None:
    multivector.build_store(version)
    index = _load(version)

    vector_only = RetrievalConfig(profile=VECTOR_PROFILE)
    retriever = retriever_module.build_retriever(index, version, top_k=2, config=vector_only)
    assert isinstance(retriever, multivector.MaxSimRetriever)
    hits = retriever.retrieve(QueryBundle("which plants absorb light?"))
    assert [hit.node.node_id for hit in hits][:1] == ["plants"]
    assert 0 < hits[0].score <= 1

    scoped = multivector.retriever(index, version, 3, node_ids={"revolution", "trees"})
    assert {hit.node.node_id for hit in scoped.retrieve(QueryBundle("plants absorb light"))} <= {
        "revolution",
        "trees",
    }
    assert "pending" not in {
        hit.node.node_id for hit in retriever.retrieve(QueryBundle("an unparsed page"))
    }


def test_hybrid_fuses_maxsim_with_bm25(server: _FakeServer, version: Path) -> None:
    if not retriever_module.bm25_available():
        pytest.skip("llama-index-retrievers-bm25 is not installed")
    multivector.build_store(version)
    index = _load(version)

    hits = retriever_module.retrieve_nodes(index, version, "the monarchy was abolished", top_k=1)

    assert [hit.node.node_id for hit in hits] == ["revolution"]
    assert server.queries == ["the monarchy was abolished"]


def test_without_a_store_the_vector_store_answers(
    version: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(multivector, "service_root", lambda config=None: "http://encoder:8116")
    index = _load(version)

    retriever = retriever_module.build_retriever(
        index, version, top_k=2, config=RetrievalConfig(profile=VECTOR_PROFILE)
    )

    assert not isinstance(retriever, multivector.MaxSimRetriever)


def test_another_provider_ignores_a_stored_file(
    server: _FakeServer, version: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    multivector.build_store(version)
    monkeypatch.setattr(multivector, "service_root", lambda config=None: None)
    index = _load(version)

    retriever = retriever_module.build_retriever(
        index, version, top_k=2, config=RetrievalConfig(profile=HYBRID_PROFILE)
    )

    assert not isinstance(retriever, multivector.MaxSimRetriever)

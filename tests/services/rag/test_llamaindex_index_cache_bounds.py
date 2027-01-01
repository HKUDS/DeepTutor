import gc
from pathlib import Path
import weakref

import pytest

from deeptutor.services.rag.pipelines.llamaindex import storage


@pytest.fixture(autouse=True)
def _clear_cache():
    storage.clear_index_cache()
    yield
    storage.clear_index_cache()


def test_loaded_index_cache_uses_small_lru(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(storage, "_load_validated_index", lambda path: object())
    paths = [tmp_path / f"kb-{index}" for index in range(4)]
    for path in paths:
        path.mkdir()
        storage._cached_index(path)

    assert len(storage._INDEX_CACHE) == storage._INDEX_CACHE_MAXSIZE
    retained_paths = {key[0] for key in storage._INDEX_CACHE}
    assert str(paths[-1].resolve()) in retained_paths
    assert str(paths[-2].resolve()) in retained_paths


def test_loaded_index_cache_expires_after_idle_ttl(monkeypatch, tmp_path: Path) -> None:
    now = [100.0]
    monkeypatch.setattr(storage.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(storage, "_INDEX_CACHE_IDLE_SECONDS", 10)
    monkeypatch.setattr(storage, "_load_validated_index", lambda path: object())
    path = tmp_path / "kb"
    path.mkdir()
    storage._cached_index(path)

    now[0] = 111.0

    assert storage.prune_index_cache() == 1
    assert not storage._INDEX_CACHE


def test_idle_expiry_releases_derived_corpora(monkeypatch, tmp_path: Path) -> None:
    from llama_index.core import VectorStoreIndex
    from llama_index.core.embeddings import MockEmbedding
    from llama_index.core.schema import TextNode

    from deeptutor.services.rag.pipelines.llamaindex import retrievers

    if not retrievers.bm25_available():
        pytest.skip("llama-index-retrievers-bm25 is not installed")

    def load(path):
        return VectorStoreIndex(
            [TextNode(text="Algebra", metadata={"document_key": "book"})],
            embed_model=MockEmbedding(embed_dim=8),
        )

    monkeypatch.setattr(storage, "_load_validated_index", load)
    now = [100.0]
    monkeypatch.setattr(storage.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(storage, "_INDEX_CACHE_IDLE_SECONDS", 5)
    index = storage._cached_index(tmp_path)
    lexical = retrievers.build_bm25_retriever(index, tmp_path, top_k=1)
    hits = retrievers.retrieve_scoped_nodes(index, "algebra", ["book"])
    assert hits
    scope = retrievers._scoped_corpus(index, ("book",), "")
    references = [
        weakref.ref(obj) for obj in (index, lexical.bm25, scope.index, scope.lexical.bm25)
    ]
    del index, lexical, scope
    gc.collect()
    assert all(reference() is not None for reference in references)
    now[0] += 6
    assert storage.prune_index_cache() == 1
    gc.collect()
    assert all(reference() is None for reference in references)

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deeptutor.services.rag.index_versioning import EmbeddingSignature


class _BM25AdapterStub:
    # A loaded adapter exposes corpus data and can open a fresh query adapter.
    corpus = range(100)
    bm25 = object()
    skip_stemming = False
    corpus_weight_mask = None
    _verbose = False

    def __init__(self, *, similarity_top_k=99, **kwargs):
        self.similarity_top_k = similarity_top_k


def _signature() -> EmbeddingSignature:
    return EmbeddingSignature(
        binding="openai",
        model="embed-a",
        dimension=1024,
        base_url="https://example.test/v1",
        api_version="",
    )


@pytest.mark.asyncio
async def test_reindex_receipt_excludes_a_file_skipped_by_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import pipeline as pipeline_module
    from deeptutor.services.rag.pipelines.llamaindex import storage as storage_module
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    raw_dir = tmp_path / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    indexed = raw_dir / "indexed.txt"
    skipped = raw_dir / "skipped.txt"
    indexed.write_text("indexed content", encoding="utf-8")
    skipped.write_text("   ", encoding="utf-8")

    def create_index(documents, storage_dir: Path, *, show_progress: bool) -> None:
        assert len(documents) == 1
        storage_dir.mkdir(parents=True, exist_ok=True)
        (storage_dir / "docstore.json").write_text("{}", encoding="utf-8")
        (storage_dir / "index_store.json").write_text("{}", encoding="utf-8")

    async def verify_embedding(_self) -> None:
        return None

    monkeypatch.setattr(LlamaIndexPipeline, "_configure_settings", lambda _self: None)
    monkeypatch.setattr(LlamaIndexPipeline, "_verify_embedding_connectivity", verify_embedding)
    monkeypatch.setattr(pipeline_module, "set_progress_callback", lambda _callback: None)
    monkeypatch.setattr(storage_module, "create_index", create_index)
    monkeypatch.setattr(storage_module, "verify_persisted_index", lambda path: None)
    pipeline = LlamaIndexPipeline(kb_base_dir=str(tmp_path), signature_provider=_signature)
    receipts: list[list[str]] = []

    assert await pipeline.initialize(
        "kb", [str(indexed), str(skipped)], indexed_file_callback=receipts.append
    )

    assert receipts == [[str(indexed)]]


@pytest.mark.asyncio
async def test_incremental_add_migrates_matching_legacy_index_to_flat_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import storage as storage_module
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    sig = _signature()
    kb_dir = tmp_path / "kb"
    raw_file = kb_dir / "raw" / "new.txt"
    raw_file.parent.mkdir(parents=True)
    raw_file.write_text("new content", encoding="utf-8")

    legacy_version_dir = kb_dir / "index_versions" / sig.hash()
    legacy_storage_dir = legacy_version_dir / "llamaindex_storage"
    legacy_storage_dir.mkdir(parents=True)
    (legacy_storage_dir / "docstore.json").write_text("{}", encoding="utf-8")
    (legacy_version_dir / "meta.json").write_text(
        json.dumps({"signature": sig.hash(), "version": sig.hash()}),
        encoding="utf-8",
    )

    captured: dict[str, str] = {}

    class _FakeStorageContext:
        def persist(self, persist_dir: str) -> None:
            captured["persist_dir"] = persist_dir
            target = Path(persist_dir)
            target.mkdir(parents=True, exist_ok=True)
            (target / "docstore.json").write_text("{}", encoding="utf-8")

    class _FakeIndex:
        def __init__(self) -> None:
            self.storage_context = _FakeStorageContext()
            self.inserted = []

        def insert(self, document) -> None:
            self.inserted.append(document)

    def _fake_load_index(storage_dir) -> _FakeIndex:
        captured["load_dir"] = str(storage_dir)
        return _FakeIndex()

    async def _verify_embedding_connectivity(self) -> None:
        return None

    monkeypatch.setattr(
        LlamaIndexPipeline,
        "_configure_settings",
        lambda self: None,
    )
    monkeypatch.setattr(
        LlamaIndexPipeline,
        "_verify_embedding_connectivity",
        _verify_embedding_connectivity,
    )
    monkeypatch.setattr(storage_module.vector_store, "load_index", _fake_load_index)
    monkeypatch.setattr(storage_module, "verify_persisted_index", lambda path: None)

    pipeline = LlamaIndexPipeline(
        kb_base_dir=str(tmp_path),
        signature_provider=lambda: sig,
    )

    assert await pipeline.add_documents("kb", [str(raw_file)]) is True

    flat_storage_dir = kb_dir / "version-1"
    assert captured["load_dir"] == str(legacy_storage_dir)
    assert captured["persist_dir"] == str(flat_storage_dir)
    assert (flat_storage_dir / "docstore.json").exists()
    assert json.loads((flat_storage_dir / "meta.json").read_text())["signature"] == sig.hash()


def test_hybrid_retriever_uses_official_query_fusion_when_bm25_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import retrievers as retriever_module
    from deeptutor.services.rag.pipelines.llamaindex.config import RetrievalConfig

    captured: dict[str, object] = {}

    class _FakeVectorRetriever:
        def __init__(self, top_k: int) -> None:
            self.top_k = top_k

    class _FakeIndex:
        def as_retriever(self, similarity_top_k: int):
            captured["vector_top_k"] = similarity_top_k
            return _FakeVectorRetriever(similarity_top_k)

    class _FakeBM25(_BM25AdapterStub):
        @classmethod
        def from_defaults(cls, index, similarity_top_k: int, token_pattern: str):
            return cls(similarity_top_k=similarity_top_k)

    class _FakeFusion:
        def __init__(self, retrievers, **kwargs):
            captured["retrievers"] = retrievers
            captured["kwargs"] = kwargs

    monkeypatch.setattr(retriever_module, "_import_bm25_retriever", lambda: _FakeBM25)
    monkeypatch.setattr(retriever_module, "QueryFusionRetriever", _FakeFusion)

    retriever = retriever_module.build_retriever(
        _FakeIndex(),
        tmp_path,
        top_k=4,
        config=RetrievalConfig(profile="hybrid"),
    )

    assert isinstance(retriever, _FakeFusion)
    assert captured["vector_top_k"] == 8
    assert captured["retrievers"][1]._inner.similarity_top_k == 8
    assert captured["kwargs"]["similarity_top_k"] == 4
    assert captured["kwargs"]["num_queries"] == 1


def test_hybrid_retriever_falls_back_to_vector_when_bm25_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import retrievers as retriever_module
    from deeptutor.services.rag.pipelines.llamaindex.config import RetrievalConfig

    calls: list[int] = []

    class _FakeIndex:
        def as_retriever(self, similarity_top_k: int):
            calls.append(similarity_top_k)
            return {"top_k": similarity_top_k}

    monkeypatch.setattr(retriever_module, "_import_bm25_retriever", lambda: None)

    retriever = retriever_module.build_retriever(
        _FakeIndex(),
        tmp_path,
        top_k=4,
        config=RetrievalConfig(profile="hybrid"),
    )

    assert retriever == {"top_k": 4}
    assert calls == [4]


def test_bm25_retriever_overrides_persisted_top_k(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import retrievers as retriever_module

    persist_dir = tmp_path / retriever_module.BM25_PERSIST_DIRNAME
    persist_dir.mkdir()
    (persist_dir / "token_pattern.txt").write_text(
        retriever_module.BM25_TOKEN_PATTERN, encoding="utf-8"
    )

    class _FakeBM25(_BM25AdapterStub):
        @classmethod
        def from_persist_dir(cls, path: str):
            assert path == str(persist_dir)
            return cls()

    monkeypatch.setattr(retriever_module, "_import_bm25_retriever", lambda: _FakeBM25)

    retriever = retriever_module.build_bm25_retriever(object(), tmp_path, top_k=6)

    assert retriever.similarity_top_k == 6


def test_bm25_persistence_drops_stale_sidecar_on_rebuild_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import retrievers as retriever_module

    persist_dir = tmp_path / retriever_module.BM25_PERSIST_DIRNAME
    persist_dir.mkdir()
    (persist_dir / "old.json").write_text("stale", encoding="utf-8")

    class _FailingBM25:
        @classmethod
        def from_defaults(cls, index, similarity_top_k: int, token_pattern: str):
            raise RuntimeError("boom")

    monkeypatch.setattr(retriever_module, "_import_bm25_retriever", lambda: _FailingBM25)

    assert retriever_module.persist_bm25_retriever(object(), tmp_path, top_k=6) is False
    assert not persist_dir.exists()


def test_retrieval_config_reads_profile_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import config as config_module

    monkeypatch.setenv("DEEPTUTOR_RAG_RETRIEVAL_PROFILE", " vector ")

    config = config_module.retrieval_config_from_env()

    assert config.profile == config_module.VECTOR_PROFILE


# ── #1792: the configured retrieval profile must not silently differ from
# the effective one when the BM25 package is missing (Python 3.14 installs).


def test_bm25_available_reflects_the_import_check(monkeypatch: pytest.MonkeyPatch) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import retrievers as retriever_module

    monkeypatch.setattr(retriever_module, "_import_bm25_retriever", lambda: object)
    assert retriever_module.bm25_available() is True

    monkeypatch.setattr(retriever_module, "_import_bm25_retriever", lambda: None)
    assert retriever_module.bm25_available() is False


def test_effective_profile_degrades_hybrid_to_vector_without_bm25(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import config

    monkeypatch.setattr(config, "bm25_installed", lambda: False)
    assert config.effective_retrieval_profile("hybrid") == "vector"
    # Non-hybrid profiles are unaffected by BM25 availability.
    assert config.effective_retrieval_profile("vector") == "vector"

    monkeypatch.setattr(config, "bm25_installed", lambda: True)
    assert config.effective_retrieval_profile("hybrid") == "hybrid"


def test_hybrid_fallback_to_vector_warns_instead_of_staying_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    from deeptutor.services.rag.pipelines.llamaindex import retrievers as retriever_module
    from deeptutor.services.rag.pipelines.llamaindex.config import RetrievalConfig

    class _FakeIndex:
        def as_retriever(self, similarity_top_k: int):
            return {"top_k": similarity_top_k}

    monkeypatch.setattr(retriever_module, "_import_bm25_retriever", lambda: None)

    with caplog.at_level(logging.WARNING, logger=retriever_module.__name__):
        retriever_module.build_retriever(
            _FakeIndex(),
            tmp_path,
            top_k=4,
            config=RetrievalConfig(profile="hybrid"),
        )

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("vector-only" in r.getMessage() for r in warnings)


@pytest.mark.asyncio
async def test_failed_first_add_cleans_up_building_version_for_later_uploads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #3030: a failed first upload must not brick the empty KB."""
    from deeptutor.knowledge.add_documents import DocumentAdder
    from deeptutor.services.rag.index_versioning import list_kb_versions
    from deeptutor.services.rag.pipelines.llamaindex import storage as storage_module
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    kb_dir = tmp_path / "kb"
    raw_file = kb_dir / "raw" / "first.md"
    raw_file.parent.mkdir(parents=True)
    raw_file.write_text("First document content.", encoding="utf-8")

    async def _verify_embedding_connectivity(self) -> None:
        return None

    def _failing_create_index(*_args, **_kwargs) -> int:
        raise TimeoutError("simulated indexing timeout")

    monkeypatch.setattr(LlamaIndexPipeline, "_configure_settings", lambda self: None)
    monkeypatch.setattr(
        LlamaIndexPipeline, "_verify_embedding_connectivity", _verify_embedding_connectivity
    )
    monkeypatch.setattr(storage_module, "create_index", _failing_create_index)

    # First upload passes DocumentAdder bootstrap, then fails inside create_index.
    DocumentAdder(kb_name="kb", base_dir=str(tmp_path), rag_provider="llamaindex")
    pipeline = LlamaIndexPipeline(kb_base_dir=str(tmp_path), signature_provider=_signature)
    with pytest.raises(TimeoutError, match="simulated indexing timeout"):
        await pipeline.add_documents("kb", [str(raw_file)])

    assert not (kb_dir / "version-1").exists()
    assert list_kb_versions(kb_dir) == []

    # Subsequent upload must still be able to bootstrap instead of failing with
    # "no ready llamaindex index; reindex required".
    adder = DocumentAdder(kb_name="kb", base_dir=str(tmp_path), rag_provider="llamaindex")
    assert adder.rag_provider == "llamaindex"


@pytest.mark.asyncio
async def test_empty_first_add_and_initialize_clean_up_building_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Returning False when no documents parse must not leave an empty version-1."""
    from deeptutor.knowledge.add_documents import DocumentAdder
    from deeptutor.services.rag.index_versioning import list_kb_versions
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    kb_dir = tmp_path / "kb"
    raw_file = kb_dir / "raw" / "empty.txt"
    raw_file.parent.mkdir(parents=True)
    raw_file.write_text("   ", encoding="utf-8")

    async def _verify_embedding_connectivity(self) -> None:
        return None

    monkeypatch.setattr(LlamaIndexPipeline, "_configure_settings", lambda self: None)
    monkeypatch.setattr(
        LlamaIndexPipeline, "_verify_embedding_connectivity", _verify_embedding_connectivity
    )

    pipeline = LlamaIndexPipeline(kb_base_dir=str(tmp_path), signature_provider=_signature)
    assert await pipeline.add_documents("kb", [str(raw_file)]) is False
    assert list_kb_versions(kb_dir) == []

    assert await pipeline.initialize("kb", [str(raw_file)]) is False
    assert list_kb_versions(kb_dir) == []

    DocumentAdder(kb_name="kb", base_dir=str(tmp_path), rag_provider="llamaindex")


def test_cleanup_failed_version_dir_handles_building_checkpoint_and_published(
    tmp_path: Path,
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import storage as storage_module

    # 1. Unpublished publication-guarded dir (empty or partial without checkpoint) is removed.
    empty_guarded = tmp_path / "version-1"
    empty_guarded.mkdir()
    (empty_guarded / ".building.json").write_text('{"state":"building"}', encoding="utf-8")
    assert storage_module.cleanup_failed_version_dir(empty_guarded) is True
    assert not empty_guarded.exists()

    partial_guarded = tmp_path / "version-2"
    partial_guarded.mkdir()
    (partial_guarded / ".building.json").write_text('{"state":"building"}', encoding="utf-8")
    (partial_guarded / "docstore.json").write_text("{}", encoding="utf-8")
    assert storage_module.cleanup_failed_version_dir(partial_guarded) is True
    assert not partial_guarded.exists()

    # 2. Resumable rebuild checkpoint is preserved.
    resumable = tmp_path / "version-3"
    resumable.mkdir()
    (resumable / ".building.json").write_text('{"state":"building"}', encoding="utf-8")
    (resumable / ".embedding-checkpoint.json").write_text("{}", encoding="utf-8")
    assert storage_module.cleanup_failed_version_dir(resumable) is False
    assert resumable.exists()

    # 3. Published version is never removed.
    published = tmp_path / "version-4"
    published.mkdir()
    (published / ".building.json").write_text('{"state":"building"}', encoding="utf-8")
    (published / "meta.json").write_text('{"state":"published"}', encoding="utf-8")
    assert storage_module.cleanup_failed_version_dir(published) is False
    assert published.exists()

    # 4. Legacy non-guarded dir with persisted files is preserved.
    legacy_populated = tmp_path / "version-5"
    legacy_populated.mkdir()
    (legacy_populated / "docstore.json").write_text("{}", encoding="utf-8")
    assert storage_module.cleanup_failed_version_dir(legacy_populated) is False
    assert legacy_populated.exists()

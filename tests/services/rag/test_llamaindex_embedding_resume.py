from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from deeptutor.services.rag.index_versioning import EmbeddingSignature


def _signature() -> EmbeddingSignature:
    return EmbeddingSignature(
        binding="test",
        model="embedding-resume",
        dimension=4,
        base_url="https://embedding.test",
        api_version="",
    )


def _records(kb_dir: Path, names: list[str]) -> dict[str, object]:
    from deeptutor.services.rag.pipelines.llamaindex import storage

    records = {}
    for name in names:
        source = kb_dir / "raw" / name
        records[name] = storage.EmbeddingSourceRecord(
            key=name,
            path=source,
            source_hash=hashlib.sha256(source.read_bytes()).hexdigest(),
        )
    return records


def test_rebuild_checkpoints_batches_and_flushes_the_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llama_index.core import Document, Settings
    from llama_index.core.embeddings import MockEmbedding

    from deeptutor.services.rag.pipelines.llamaindex import storage
    from deeptutor.services.rag.source_pages import SOURCE_SCHEMA_VERSION

    raw = tmp_path / "raw"
    raw.mkdir()
    paths = [raw / f"source-{number}.txt" for number in range(1, 8)]
    documents = []
    for index, path in enumerate(paths):
        # Make source-5 exceed the test window budget so it runs in its own window
        # and exercises the time-based checkpoint trigger while neighboring short
        # sources are still batched together.
        text = f"Contents of {path.name}" if index != 4 else ("Large source-5 body. " * 20)
        path.write_text(text, encoding="utf-8")
        documents.append(
            Document(
                text=path.read_text(encoding="utf-8"),
                metadata={
                    "file_path": str(path),
                    "document_key": path.name,
                    "page_index": 0,
                    "source_schema_version": SOURCE_SCHEMA_VERSION,
                },
            )
        )
    candidate = tmp_path / "version-1"
    saved_counts = []
    reported = []
    window_sizes = []
    now = 0.0
    original_snapshot = storage._write_embedding_snapshot
    original_chunk = storage.ingestion.documents_to_nodes

    def record_snapshot(*args, **kwargs):
        original_snapshot(*args, **kwargs)
        saved_counts.append(len(kwargs["completed_keys"]))

    def chunk(source_documents, **kwargs):
        nonlocal now
        window_sizes.append(len(source_documents))
        if source_documents[0].metadata["file_path"] == str(paths[4]):
            now = 31.0
        return original_chunk(source_documents, **kwargs)

    def record_completion(path: Path, reused: bool) -> None:
        assert not reused
        checkpoint = json.loads(
            (candidate / ".embedding-checkpoint.json").read_text(encoding="utf-8")
        )
        assert checkpoint["sources"][path.name]["completed"]
        reported.append(path)

    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(storage, "_EMBEDDING_CHECKPOINT_SOURCE_LIMIT", 3)
    monkeypatch.setattr(storage, "_EMBEDDING_WINDOW_CHAR_LIMIT", 200)
    monkeypatch.setattr(storage, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(storage, "_write_embedding_snapshot", record_snapshot)
    monkeypatch.setattr(storage.ingestion, "documents_to_nodes", chunk)
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    count = storage.create_resumable_index(
        documents,
        candidate,
        source_records=_records(tmp_path, [path.name for path in paths]),
        signature=_signature(),
        show_progress=False,
        checkpoint_callback=record_completion,
    )

    assert count == len(documents)
    assert window_sizes == [1, 3, 1, 2]
    assert saved_counts == [1, 4, 5, 7]
    assert reported == paths
    storage.verify_persisted_index(candidate)
    catalog = json.loads((candidate / "source_pages.json").read_text(encoding="utf-8"))
    assert [page["document_key"] for page in catalog["pages"]] == [path.name for path in paths]


def test_time_checkpoint_resets_source_quota_for_following_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llama_index.core import Document, Settings
    from llama_index.core.embeddings import MockEmbedding

    from deeptutor.services.rag.pipelines.llamaindex import storage

    raw = tmp_path / "raw"
    raw.mkdir()
    paths = [raw / f"source-{number}.txt" for number in range(1, 10)]
    documents = []
    for idx, path in enumerate(paths):
        text = f"Contents of {path.name}" if idx != 4 else ("Large source-5 body. " * 20)
        path.write_text(text, encoding="utf-8")
        documents.append(Document(text=text, metadata={"file_path": str(path)}))

    candidate = tmp_path / "version-1"
    saved_counts: list[int] = []
    window_sizes: list[int] = []
    now = 0.0
    original_snapshot = storage._write_embedding_snapshot
    original_chunk = storage.ingestion.documents_to_nodes

    def record_snapshot(*args, **kwargs):
        original_snapshot(*args, **kwargs)
        saved_counts.append(len(kwargs["completed_keys"]))

    def chunk(source_documents, **kwargs):
        nonlocal now
        window_sizes.append(len(source_documents))
        if source_documents[0].metadata["file_path"] == str(paths[4]):
            now = 31.0
        return original_chunk(source_documents, **kwargs)

    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(storage, "_EMBEDDING_CHECKPOINT_SOURCE_LIMIT", 3)
    monkeypatch.setattr(storage, "_EMBEDDING_WINDOW_CHAR_LIMIT", 200)
    monkeypatch.setattr(storage, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(storage, "_write_embedding_snapshot", record_snapshot)
    monkeypatch.setattr(storage.ingestion, "documents_to_nodes", chunk)
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    storage.create_resumable_index(
        documents,
        candidate,
        source_records=_records(tmp_path, [path.name for path in paths]),
        signature=_signature(),
        show_progress=False,
    )

    # After source-5 triggers the 30s checkpoint, the next window must regain the
    # full 3-source quota (not 3 - 1 = 2), followed by the 1-source tail flush.
    assert window_sizes == [1, 3, 1, 3, 1]
    assert saved_counts == [1, 4, 5, 8, 9]


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupted_swap", [False, True])
@pytest.mark.parametrize("blocked_preflights", [0, 2])
async def test_rebuild_resumes_completed_documents_after_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupted_swap: bool,
    blocked_preflights: int,
) -> None:
    from llama_index.core import Settings
    from llama_index.core.embeddings import MockEmbedding

    from deeptutor.knowledge.indexing_run import IndexingBusyError, IndexingRun, load_run
    from deeptutor.services.rag.pipelines.llamaindex import storage
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    raw.mkdir(parents=True)
    first, second = raw / "first.txt", raw / "second.txt"
    first.write_text("The first source explains Fourier transforms.", encoding="utf-8")
    second.write_text("The second source explains sampling.", encoding="utf-8")

    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )
    original_snapshot = storage._write_embedding_snapshot
    snapshots = 0

    def fail_second_snapshot(*args, **kwargs):
        nonlocal snapshots
        snapshots += 1
        if snapshots == 2:
            raise OSError("simulated power loss boundary")
        return original_snapshot(*args, **kwargs)

    def make_pipeline() -> LlamaIndexPipeline:
        pipeline = LlamaIndexPipeline(str(tmp_path), signature_provider=_signature)
        monkeypatch.setattr(pipeline, "_configure_settings", lambda: None)

        async def verify_embedding() -> None:
            return None

        monkeypatch.setattr(
            pipeline,
            "_verify_embedding_connectivity",
            verify_embedding,
        )
        return pipeline

    monkeypatch.setattr(storage, "_write_embedding_snapshot", fail_second_snapshot)
    with pytest.raises(OSError, match="simulated power loss"):
        async with IndexingRun(kb_dir, [str(first), str(second)], provider="llamaindex"):
            await make_pipeline().initialize("kb", [str(first), str(second)])

    failed_run = load_run(kb_dir)
    candidate = Path(failed_run["candidate_storage"])
    checkpoint = json.loads((candidate / ".embedding-checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["sources"]["first.txt"]["completed"] is True
    assert checkpoint["sources"]["second.txt"]["completed"] is False
    assert failed_run["documents"]["first.txt"]["status"] == "completed"
    assert failed_run["documents"]["first.txt"]["embedding_reused"] is False

    if interrupted_swap:
        candidate.rename(candidate.with_name(f".{candidate.name}.previous-crash"))

    for attempt in range(blocked_preflights):
        with pytest.raises(IndexingBusyError, match="previous worker"):
            async with IndexingRun(
                kb_dir,
                [str(first), str(second)],
                provider="llamaindex",
                task_id=f"blocked-{attempt}",
            ):
                raise IndexingBusyError("A previous worker is still running.")

    monkeypatch.setattr(storage, "_write_embedding_snapshot", original_snapshot)
    embedded_sources: list[str] = []
    original_documents_to_nodes = storage.ingestion.documents_to_nodes

    def track_documents(documents, **kwargs):
        embedded_sources.extend(Path(document.metadata["file_path"]).name for document in documents)
        return original_documents_to_nodes(documents, **kwargs)

    monkeypatch.setattr(storage.ingestion, "documents_to_nodes", track_documents)
    async with IndexingRun(kb_dir, [str(first), str(second)], provider="llamaindex") as run:
        assert await make_pipeline().initialize("kb", [str(first), str(second)])
        assert run.data["candidate_storage"] == str(candidate)
        run.finish("completed", version=candidate.name)

    resumed_run = load_run(kb_dir)
    assert resumed_run["state"] == "completed"
    assert resumed_run["documents"]["first.txt"]["embedding_reused"] is True
    assert resumed_run["documents"]["second.txt"]["embedding_reused"] is False
    assert embedded_sources == [second.name]
    storage.verify_persisted_index(candidate)
    # Shape validation alone does not detect silently replacing the old index
    # with one containing only the remaining sources.
    restored = storage.vector_store.load_index(candidate)
    retained = {
        Path(node.metadata["file_path"]).name
        for node in restored.docstore.docs.values()
        if node.metadata.get("file_path")
    }
    assert retained == {first.name, second.name}
    retained_text = "\n".join(node.get_content() for node in restored.docstore.docs.values())
    assert "Fourier transforms" in retained_text
    assert "sampling" in retained_text
    assert checkpoint["signature"] == _signature().hash()


def test_resume_requires_exact_source_hashes_and_checkpoint(
    tmp_path: Path,
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import storage

    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    raw.mkdir(parents=True)
    source = raw / "book.txt"
    source.write_text("stable source", encoding="utf-8")
    candidate = kb_dir / "version-1"
    candidate.mkdir()
    (candidate / ".building.json").write_text('{"state":"building"}', encoding="utf-8")

    records = _records(kb_dir, ["book.txt"])
    previous = {
        "state": "interrupted",
        "action": "rebuild",
        "provider": "llamaindex",
        "usable_version": None,
        "candidate_storage": str(candidate),
    }
    assert (
        storage.resolve_resumable_rebuild_dir(
            kb_dir, _signature(), previous_run=previous, source_records=records
        )
        is None
    )

    manifest = {
        "schema": 1,
        "provider": "llamaindex",
        "action": "rebuild",
        "signature": _signature().hash(),
        "sources": {
            key: {
                "path": str(record.path),
                "source_hash": record.source_hash,
                "completed": True,
            }
            for key, record in records.items()
        },
    }
    (candidate / ".embedding-checkpoint.json").write_text(json.dumps(manifest), encoding="utf-8")
    resolved = storage.resolve_resumable_rebuild_dir(
        kb_dir,
        _signature(),
        previous_run=previous,
        source_records=records,
    )
    assert resolved == candidate
    for changed_signature in (
        EmbeddingSignature("test", "other-model", 4, "https://embedding.test", ""),
        EmbeddingSignature("test", "embedding-resume", 8, "https://embedding.test", ""),
        EmbeddingSignature("test", "embedding-resume", 4, "https://other.test", ""),
    ):
        assert (
            storage.resolve_resumable_rebuild_dir(
                kb_dir, changed_signature, previous_run=previous, source_records=records
            )
            is None
        )
    interrupted = {**previous, "state": "interrupted"}
    assert (
        storage.resolve_resumable_rebuild_dir(
            kb_dir,
            _signature(),
            previous_run=interrupted,
            source_records=records,
        )
        == candidate
    )
    (candidate / "meta.json").write_text('{"state":"published"}', encoding="utf-8")
    assert (
        storage.resolve_resumable_rebuild_dir(
            kb_dir,
            _signature(),
            previous_run=interrupted,
            source_records=records,
        )
        is None
    )
    (candidate / "meta.json").unlink()

    source.write_text("changed source", encoding="utf-8")
    changed_records = _records(kb_dir, ["book.txt"])
    assert (
        storage.resolve_resumable_rebuild_dir(
            kb_dir,
            _signature(),
            previous_run=previous,
            source_records=changed_records,
        )
        is None
    )


@pytest.mark.asyncio
async def test_empty_rebuild_preserves_existing_published_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.rag.index_versioning import (
        list_kb_versions,
        resolve_storage_dir_for_read,
        write_version_meta,
    )
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    published = kb_dir / "version-1"
    published.mkdir()
    (published / "docstore.json").write_text("{}", encoding="utf-8")
    write_version_meta(tmp_path / "kb", _signature(), published)

    class Loader:
        async def load(self, *_args, **_kwargs):
            return []

    pipeline = LlamaIndexPipeline(
        str(tmp_path),
        signature_provider=_signature,
        document_loader=Loader(),  # type: ignore[arg-type]
    )
    monkeypatch.setattr(pipeline, "_configure_settings", lambda: None)

    async def verify_embedding() -> None:
        return None

    monkeypatch.setattr(pipeline, "_verify_embedding_connectivity", verify_embedding)
    assert await pipeline.initialize("kb", [str(kb_dir / "raw" / "empty.txt")]) is False
    assert resolve_storage_dir_for_read(kb_dir, _signature()) == published
    assert (
        next(row for row in list_kb_versions(kb_dir) if row["version"] == "version-1")["ready"]
        is True
    )


def _make_fake_embedding_client(
    *,
    batch_size: int = 64,
    dim: int = 4,
    fail_on_call: int | None = None,
):
    from deeptutor.services.embedding.adapters.base import EmbeddingResponse
    from deeptutor.services.embedding.client import EmbeddingClient
    from deeptutor.services.embedding.config import EmbeddingConfig

    calls: list[list[str]] = []

    class _FakeAdapter:
        SUPPORTS_INPUT_TYPE = False

        async def embed(self, request):
            calls.append(list(request.texts))
            if fail_on_call is not None and len(calls) == fail_on_call:
                raise RuntimeError(f"simulated provider error on call {len(calls)}")
            vectors = [[float(idx + 1)] * dim for idx in range(len(request.texts))]
            return EmbeddingResponse(
                embeddings=vectors,
                model=request.model,
                dimensions=dim,
                usage={},
            )

        def get_model_info(self):
            return {"model": "fake-embed", "dimensions": dim, "multimodal": False}

    client = EmbeddingClient.__new__(EmbeddingClient)
    client.config = EmbeddingConfig(
        binding="openai",
        model="fake-embed",
        api_key="test-key",
        base_url="https://embedding.test/v1/embeddings",
        dim=dim,
        batch_size=batch_size,
        batch_delay=0.0,
    )
    client.adapter = _FakeAdapter()
    client.logger = SimpleNamespace(
        debug=lambda *_a, **_k: None,
        info=lambda *_a, **_k: None,
        warning=lambda *_a, **_k: None,
        error=lambda *_a, **_k: None,
    )
    return client, calls


def test_rebuild_batches_200_small_files_across_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llama_index.core import Document, Settings
    from llama_index.core.schema import NodeRelationship

    from deeptutor.services.rag.pipelines.llamaindex import embedding_adapter, storage
    from deeptutor.services.rag.source_pages import SOURCE_SCHEMA_VERSION

    raw = tmp_path / "raw"
    raw.mkdir()
    names = [f"doc-{idx:03d}.txt" for idx in range(200)]
    documents = []
    for idx, name in enumerate(names):
        path = raw / name
        text = f"Short source {idx} covering topic {idx} for cross-file batching."
        path.write_text(text, encoding="utf-8")
        documents.append(
            Document(
                text=text,
                metadata={
                    "file_path": str(path),
                    "document_key": name,
                    "page_index": 0,
                    "source_schema_version": SOURCE_SCHEMA_VERSION,
                },
            )
        )

    client, embed_calls = _make_fake_embedding_client(batch_size=64, dim=4)
    monkeypatch.setattr(embedding_adapter, "get_embedding_client", lambda _cfg=None: client)
    adapter = embedding_adapter.CustomEmbedding()
    loop_bridge_calls = 0
    original_run = adapter._run_in_new_loop

    def counting_run(coro):
        nonlocal loop_bridge_calls
        loop_bridge_calls += 1
        return original_run(coro)

    monkeypatch.setattr(adapter, "_run_in_new_loop", counting_run)
    monkeypatch.setattr(Settings, "_embed_model", adapter)
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    ingestion_windows: list[int] = []
    original_to_nodes = storage.ingestion.documents_to_nodes

    def record_windows(window_docs, **kwargs):
        ingestion_windows.append(len(window_docs))
        return original_to_nodes(window_docs, **kwargs)

    monkeypatch.setattr(storage.ingestion, "documents_to_nodes", record_windows)

    candidate = tmp_path / "version-1"
    count = storage.create_resumable_index(
        documents,
        candidate,
        source_records=_records(tmp_path, names),
        signature=_signature(),
        show_progress=False,
    )

    assert count == 200
    # 1 early checkpoint window + ceil(199 / 16) = 13 batched windows = 14 total.
    assert ingestion_windows == [1] + [16] * 12 + [7]
    assert len(embed_calls) == 14
    assert loop_bridge_calls == 14

    storage.verify_persisted_index(candidate)
    checkpoint = json.loads((candidate / ".embedding-checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["schema"] == 1
    assert checkpoint["provider"] == "llamaindex"
    assert checkpoint["action"] == "rebuild"
    assert set(checkpoint["sources"]) == set(names)
    assert all(row["completed"] is True for row in checkpoint["sources"].values())

    loaded = storage.vector_store.load_index(candidate)
    nodes_by_key = {}
    for node in loaded.docstore.docs.values():
        key = node.metadata["document_key"]
        nodes_by_key[key] = node
        assert node.metadata["page_index"] == 0
        assert Path(node.metadata["file_path"]).name == key
        assert NodeRelationship.SOURCE in node.relationships
    assert set(nodes_by_key) == set(names)
    for idx, name in enumerate(names):
        assert f"Short source {idx}" in nodes_by_key[name].get_content()


def test_rebuild_respects_window_char_doc_and_unreadable_budgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llama_index.core import Document, Settings
    from llama_index.core.embeddings import MockEmbedding

    from deeptutor.services.rag.pipelines.llamaindex import storage

    raw = tmp_path / "raw"
    raw.mkdir()

    def write_source(name: str, text: str) -> Path:
        path = raw / name
        path.write_text(text, encoding="utf-8")
        return path

    p0 = write_source("s0-first.txt", "a" * 10)
    # Exact char limit pair: 60 + 40 == 100 (should batch together).
    p1 = write_source("s1-exact-a.txt", "b" * 60)
    p2 = write_source("s2-exact-b.txt", "c" * 40)
    # Exceeding by 1 char starts a new window.
    p3 = write_source("s3-over-char.txt", "d" * 1)
    # Multi-page source exceeding doc limit (4 pages > limit 3) must run alone.
    p4 = write_source("s4-multipage.txt", "page text")
    # Unreadable-length object must be isolated in its own window.
    p5 = write_source("s5-unreadable.txt", "unreadable content")
    # Trailing short files batch together again.
    p6 = write_source("s6-tail-a.txt", "e" * 20)
    p7 = write_source("s7-tail-b.txt", "f" * 20)

    class _ExplodingContentDoc(Document):
        @property
        def text(self):  # type: ignore[override]
            return None

        def get_content(self, *args, **kwargs):  # type: ignore[override]
            raise RuntimeError("cannot inspect length")

    documents = [
        Document(text="a" * 10, metadata={"file_path": str(p0)}),
        Document(text="b" * 60, metadata={"file_path": str(p1)}),
        Document(text="c" * 40, metadata={"file_path": str(p2)}),
        Document(text="d" * 1, metadata={"file_path": str(p3)}),
        *[
            Document(text=f"page {page}", metadata={"file_path": str(p4), "page_index": page})
            for page in range(4)
        ],
        _ExplodingContentDoc(metadata={"file_path": str(p5)}),
        Document(text="e" * 20, metadata={"file_path": str(p6)}),
        Document(text="f" * 20, metadata={"file_path": str(p7)}),
    ]

    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(storage, "_EMBEDDING_CHECKPOINT_SOURCE_LIMIT", 16)
    monkeypatch.setattr(storage, "_EMBEDDING_WINDOW_CHAR_LIMIT", 100)
    monkeypatch.setattr(storage, "_EMBEDDING_WINDOW_DOC_LIMIT", 3)
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    seen_windows: list[list[str]] = []
    original_to_nodes = storage.ingestion.documents_to_nodes

    def record_windows(window_docs, **kwargs):
        names_in_window = list(
            dict.fromkeys(Path(doc.metadata["file_path"]).name for doc in window_docs)
        )
        seen_windows.append(names_in_window)
        sanitized = [
            Document(text="fallback text", metadata=doc.metadata)
            if isinstance(doc, _ExplodingContentDoc)
            else doc
            for doc in window_docs
        ]
        return original_to_nodes(sanitized, **kwargs)

    monkeypatch.setattr(storage.ingestion, "documents_to_nodes", record_windows)

    names = [p.name for p in (p0, p1, p2, p3, p4, p5, p6, p7)]
    candidate = tmp_path / "version-1"
    storage.create_resumable_index(
        documents,
        candidate,
        source_records=_records(tmp_path, names),
        signature=_signature(),
        show_progress=False,
    )

    assert seen_windows == [
        ["s0-first.txt"],
        ["s1-exact-a.txt", "s2-exact-b.txt"],
        ["s3-over-char.txt"],
        ["s4-multipage.txt"],
        ["s5-unreadable.txt"],
        ["s6-tail-a.txt", "s7-tail-b.txt"],
    ]


def test_rebuild_resumes_precisely_after_mid_window_provider_batch_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llama_index.core import Document, Settings

    from deeptutor.services.rag.pipelines.llamaindex import embedding_adapter, storage

    raw = tmp_path / "raw"
    raw.mkdir()
    names = [f"file-{idx:02d}.txt" for idx in range(40)]
    documents = []
    for idx, name in enumerate(names):
        path = raw / name
        text = f"Document {idx} discusses linear algebra concepts."
        path.write_text(text, encoding="utf-8")
        documents.append(Document(text=text, metadata={"file_path": str(path)}))

    # batch_size=4 splits each 10-file window into 4 + 4 + 2 = 3 provider calls.
    # Window 1 (1 file): call 1 -> checkpoint (1 completed).
    # Window 2 (10 files): calls 2, 3, 4 -> checkpoint (11 completed).
    # Window 3 (10 files): call 5 succeeds, call 6 fails mid-window.
    failing_client, failing_calls = _make_fake_embedding_client(batch_size=4, dim=4, fail_on_call=6)
    monkeypatch.setattr(embedding_adapter, "get_embedding_client", lambda _cfg=None: failing_client)
    monkeypatch.setattr(Settings, "_embed_model", embedding_adapter.CustomEmbedding())
    monkeypatch.setattr(storage, "_EMBEDDING_CHECKPOINT_SOURCE_LIMIT", 10)
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    candidate = tmp_path / "version-1"
    source_records = _records(tmp_path, names)
    with pytest.raises(RuntimeError, match="simulated provider error on call 6"):
        storage.create_resumable_index(
            documents,
            candidate,
            source_records=source_records,
            signature=_signature(),
            show_progress=False,
        )

    assert len(failing_calls) == 6
    checkpoint = json.loads((candidate / ".embedding-checkpoint.json").read_text(encoding="utf-8"))
    completed_after_fail = sorted(
        key for key, row in checkpoint["sources"].items() if row["completed"]
    )
    assert completed_after_fail == names[:11]

    # Resume with a healthy client: remaining 29 files batch as 10 + 10 + 9 without
    # re-running an early 1-file window.
    healthy_client, healthy_calls = _make_fake_embedding_client(batch_size=4, dim=4)
    monkeypatch.setattr(embedding_adapter, "get_embedding_client", lambda _cfg=None: healthy_client)
    monkeypatch.setattr(Settings, "_embed_model", embedding_adapter.CustomEmbedding())

    resumed_windows: list[int] = []
    original_to_nodes = storage.ingestion.documents_to_nodes

    def track_resumed(window_docs, **kwargs):
        resumed_windows.append(len(window_docs))
        return original_to_nodes(window_docs, **kwargs)

    monkeypatch.setattr(storage.ingestion, "documents_to_nodes", track_resumed)

    reused_paths: list[str] = []
    fresh_paths: list[str] = []
    storage.create_resumable_index(
        documents,
        candidate,
        source_records=source_records,
        signature=_signature(),
        show_progress=False,
        checkpoint_callback=lambda p, reused: (reused_paths if reused else fresh_paths).append(
            p.name
        ),
    )

    assert resumed_windows == [10, 10, 9]
    assert len(healthy_calls) == 9  # 3 + 3 + 3 provider calls for 10 + 10 + 9 files
    assert reused_paths == names[:11]
    assert fresh_paths == names[11:]
    storage.verify_persisted_index(candidate)
    loaded = storage.vector_store.load_index(candidate)
    indexed_names = {
        Path(node.metadata["file_path"]).name for node in loaded.docstore.docs.values()
    }
    assert indexed_names == set(names)


@pytest.mark.parametrize("failure_mode", ["second_window_embed", "insert_nodes_error"])
def test_unflushed_window_or_insert_failure_preserves_last_valid_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_mode: str
) -> None:
    from llama_index.core import Document, Settings
    from llama_index.core.embeddings import MockEmbedding

    from deeptutor.services.rag.pipelines.llamaindex import storage

    raw = tmp_path / "raw"
    raw.mkdir()
    names = ["w0.txt", "w1-a.txt", "w2-b.txt"]
    documents = []
    for name in names:
        path = raw / name
        text = f"Content for {name} " * 4  # ~76 chars each
        path.write_text(text, encoding="utf-8")
        documents.append(Document(text=text, metadata={"file_path": str(path)}))

    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    # Checkpoint limit = 4, char limit = 100 -> w0 (checkpointed), w1-a (unflushed), w2-b (fails).
    monkeypatch.setattr(storage, "_EMBEDDING_CHECKPOINT_SOURCE_LIMIT", 4)
    monkeypatch.setattr(storage, "_EMBEDDING_WINDOW_CHAR_LIMIT", 100)
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    original_to_nodes = storage.ingestion.documents_to_nodes
    embed_calls = 0

    def maybe_fail_embed(window_docs, **kwargs):
        nonlocal embed_calls
        embed_calls += 1
        if failure_mode == "second_window_embed" and embed_calls == 3:
            raise RuntimeError("window B embedding failed")
        return original_to_nodes(window_docs, **kwargs)

    monkeypatch.setattr(storage.ingestion, "documents_to_nodes", maybe_fail_embed)

    if failure_mode == "insert_nodes_error":
        original_insert = storage.VectorStoreIndex.insert_nodes
        insert_calls = 0

        def fail_second_insert(self, nodes, **kwargs):
            nonlocal insert_calls
            insert_calls += 1
            if insert_calls == 2:
                raise RuntimeError("insert_nodes failed mid-batch")
            return original_insert(self, nodes, **kwargs)

        monkeypatch.setattr(storage.VectorStoreIndex, "insert_nodes", fail_second_insert)

    candidate = tmp_path / "version-1"
    source_records = _records(tmp_path, names)
    expected_match = (
        "window B embedding failed"
        if failure_mode == "second_window_embed"
        else "insert_nodes failed mid-batch"
    )
    with pytest.raises(RuntimeError, match=expected_match):
        storage.create_resumable_index(
            documents,
            candidate,
            source_records=source_records,
            signature=_signature(),
            show_progress=False,
        )

    # Disk snapshot must still load cleanly with only w0.txt completed; w1-a.txt
    # (unflushed) and w2-b.txt (failed) are retried on resume.
    resumed = storage._resume_candidate(candidate, source_records)
    assert resumed is not None
    assert resumed.completed_keys == frozenset({"w0.txt"})


def test_mixed_preembedded_and_zero_node_sources_keep_checkpoint_resumable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llama_index.core import Document, Settings
    from llama_index.core.schema import TextNode

    from deeptutor.services.rag.pipelines.llamaindex import embedding_adapter, storage

    raw = tmp_path / "raw"
    raw.mkdir()
    p_first = raw / "first.txt"
    p_text = raw / "text.txt"
    p_blank = raw / "blank.txt"
    p_pre = raw / "preembedded.png"
    p_first.write_text("First source text.", encoding="utf-8")
    p_text.write_text("Second text source.", encoding="utf-8")
    p_blank.write_text("   \n\t  ", encoding="utf-8")
    p_pre.write_bytes(b"fake-image-bytes")

    preembedded_node = TextNode(
        id_="pre-node-1",
        text="diagram caption",
        embedding=[0.25, 0.5, 0.75, 1.0],
        metadata={"file_path": str(p_pre)},
    )
    documents = [
        Document(text="First source text.", metadata={"file_path": str(p_first)}),
        Document(text="Second text source.", metadata={"file_path": str(p_text)}),
        Document(text="   \n\t  ", metadata={"file_path": str(p_blank)}),
        preembedded_node,
    ]

    client, embed_calls = _make_fake_embedding_client(batch_size=64, dim=4)
    monkeypatch.setattr(embedding_adapter, "get_embedding_client", lambda _cfg=None: client)
    monkeypatch.setattr(Settings, "_embed_model", embedding_adapter.CustomEmbedding())
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    candidate = tmp_path / "version-1"
    names = [p.name for p in (p_first, p_text, p_blank, p_pre)]
    source_records = _records(tmp_path, names)
    storage.create_resumable_index(
        documents,
        candidate,
        source_records=source_records,
        signature=_signature(),
        show_progress=False,
    )

    # Pre-embedded node must never be sent to the text embedding adapter.
    flattened_embedded = [text for batch in embed_calls for text in batch]
    assert all("diagram caption" not in text for text in flattened_embedded)
    assert len(flattened_embedded) == 2
    assert len(embed_calls) == 2  # window 1: first.txt; window 2: text.txt (+ blank/pre)

    # Checkpoint must stay loadable by _resume_candidate(): blank.txt emitted 0 nodes
    # so it is not falsely marked completed.
    resumed = storage._resume_candidate(candidate, source_records)
    assert resumed is not None
    assert resumed.completed_keys == frozenset({"first.txt", "text.txt", "preembedded.png"})
    assert "pre-node-1" in resumed.index.docstore.docs


def test_indexed_window_keys_deduplicates_path_resolve_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llama_index.core.schema import TextNode

    from deeptutor.services.rag.pipelines.llamaindex import storage

    raw = tmp_path / "raw"
    raw.mkdir()
    doc_a = raw / "a.txt"
    doc_b = raw / "b.txt"
    doc_a.write_text("alpha", encoding="utf-8")
    doc_b.write_text("beta", encoding="utf-8")
    source_records = _records(tmp_path, ["a.txt", "b.txt"])

    nodes = [
        TextNode(text=f"chunk-{idx}", metadata={"file_path": str(doc_a)}) for idx in range(25)
    ] + [TextNode(text="bad-path", metadata={"file_path": ""})]

    resolve_calls: list[Path] = []
    original_resolve = Path.resolve

    def counting_resolve(self: Path, *args, **kwargs) -> Path:
        resolve_calls.append(self)
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", counting_resolve)

    indexed = storage._indexed_window_keys(nodes, ["a.txt", "b.txt"], source_records)

    assert indexed == ["a.txt"]
    # 1 resolve for the deduplicated raw path of 25 nodes + 2 resolves for window_keys.
    assert len(resolve_calls) == 3

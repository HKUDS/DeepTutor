from __future__ import annotations

import asyncio
import json
from pathlib import Path
import time

import pytest

from deeptutor.services.config.knowledge_base_config import KnowledgeBaseConfigService
from deeptutor.services.rag.index_versioning import EmbeddingSignature
from deeptutor.services.rag.pipelines.llamaindex.indexing_params import (
    IndexingOverridesError,
    IndexingParams,
    normalize_overrides,
    params_status,
    read_published_params,
    resolve_params,
)


def _signature() -> EmbeddingSignature:
    return EmbeddingSignature(
        binding="test",
        model="per-kb-params",
        dimension=4,
        base_url="https://embedding.test",
        api_version="",
    )


def test_normalize_and_resolve_overrides_clamp_cross_field_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import indexing_params as params_mod

    monkeypatch.setattr(params_mod, "chunk_geometry", lambda: (512, 200))

    assert normalize_overrides(None) == {}
    assert (
        normalize_overrides({"chunk_size": None, "chunk_overlap": None, "parse_engine": ""}) == {}
    )
    assert normalize_overrides(
        {"chunk_size": 256, "chunk_overlap": 32, "parse_engine": "  MinerU "}
    ) == {
        "chunk_size": 256,
        "chunk_overlap": 32,
        "parse_engine": "mineru",
    }

    # Global overlap is 200, per-KB size is 128 -> effective overlap clamps to 127.
    resolved = resolve_params({"chunk_size": 128})
    assert resolved == IndexingParams(chunk_size=128, chunk_overlap=127, parse_engine=None)

    for invalid in (
        "not-a-dict",
        {"unknown_knob": 1},
        {"chunk_size": True},
        {"chunk_size": 32},
        {"chunk_size": 9000},
        {"chunk_overlap": -1},
        {"chunk_size": 128, "chunk_overlap": 128},
        {"parse_engine": "nonexistent_parser"},
    ):
        with pytest.raises(IndexingOverridesError):
            normalize_overrides(invalid)


@pytest.mark.asyncio
async def test_concurrent_kb_initializations_isolate_chunk_and_parser_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("llama_index.core")
    from llama_index.core import Settings
    from llama_index.core.embeddings import MockEmbedding

    import deeptutor.services.parsing as parsing
    from deeptutor.services.parsing.types import ParsedDocument
    from deeptutor.services.rag.pipelines.llamaindex import storage
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    config_service = KnowledgeBaseConfigService(tmp_path / "kb_config.json")
    config_service.set_kb_config(
        "kb_small",
        {
            "rag_provider": "llamaindex",
            "indexing_overrides": {
                "chunk_size": 128,
                "chunk_overlap": 16,
                "parse_engine": "mineru",
            },
        },
    )
    config_service.set_kb_config(
        "kb_large",
        {
            "rag_provider": "llamaindex",
            "indexing_overrides": {
                "chunk_size": 1024,
                "chunk_overlap": 32,
                "parse_engine": "docling",
            },
        },
    )

    prose = " ".join(
        f"Sentence number {idx} explains signal processing fundamentals clearly."
        for idx in range(1, 35)
    )
    observed_engines: dict[str, str | None] = {}

    class _RecordingParseService:
        def parse(self, source_path: str | Path, engine: str | None = None, **_kwargs):
            name = Path(source_path).name
            observed_engines[name] = engine
            # Yield across threads so concurrent builds overlap in time.
            time.sleep(0.02)
            return ParsedDocument(markdown=prose, engine=engine or "text_only")

    monkeypatch.setattr(parsing, "get_parse_service", lambda: _RecordingParseService())
    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    files: dict[str, Path] = {}
    for kb_name, doc_name in (("kb_small", "small.docx"), ("kb_large", "large.docx")):
        raw_dir = tmp_path / kb_name / "raw"
        raw_dir.mkdir(parents=True)
        doc_path = raw_dir / doc_name
        doc_path.write_bytes(b"stub-docx")
        files[kb_name] = doc_path

    def make_pipeline() -> LlamaIndexPipeline:
        pipeline = LlamaIndexPipeline(str(tmp_path), signature_provider=_signature)
        monkeypatch.setattr(pipeline, "_configure_settings", lambda: None)

        async def _noop_verify() -> None:
            return None

        monkeypatch.setattr(pipeline, "_verify_embedding_connectivity", _noop_verify)
        return pipeline

    results = await asyncio.gather(
        make_pipeline().initialize("kb_small", [str(files["kb_small"])]),
        make_pipeline().initialize("kb_large", [str(files["kb_large"])]),
    )
    assert results == [True, True]
    assert observed_engines == {"small.docx": "mineru", "large.docx": "docling"}

    small_version = tmp_path / "kb_small" / "version-1"
    large_version = tmp_path / "kb_large" / "version-1"
    assert read_published_params(small_version) == IndexingParams(128, 16, "mineru")
    assert read_published_params(large_version) == IndexingParams(1024, 32, "docling")

    small_index = storage.vector_store.load_index(small_version)
    large_index = storage.vector_store.load_index(large_version)
    assert len(small_index.docstore.docs) > len(large_index.docstore.docs)
    assert len(large_index.docstore.docs) == 1


@pytest.mark.asyncio
async def test_incremental_upload_keeps_published_params_until_reindex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("llama_index.core")
    from llama_index.core import Settings
    from llama_index.core.embeddings import MockEmbedding

    from deeptutor.services.rag.pipelines.llamaindex import indexing_params as params_mod
    from deeptutor.services.rag.pipelines.llamaindex import storage
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    monkeypatch.setattr(params_mod, "chunk_geometry", lambda: (1024, 32))
    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    config_service = KnowledgeBaseConfigService(tmp_path / "kb_config.json")
    config_service.set_kb_config("notes", {"rag_provider": "llamaindex", "status": "ready"})

    kb_dir = tmp_path / "notes"
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True)
    prose = " ".join(
        f"Paragraph sentence {idx} about linear algebra eigenvalues and eigenvectors."
        for idx in range(1, 30)
    )
    doc1 = raw_dir / "part1.txt"
    doc2 = raw_dir / "part2.txt"
    doc1.write_text(prose, encoding="utf-8")
    doc2.write_text(prose, encoding="utf-8")

    pipeline = LlamaIndexPipeline(str(tmp_path), signature_provider=_signature)
    monkeypatch.setattr(pipeline, "_configure_settings", lambda: None)

    async def _noop_verify() -> None:
        return None

    monkeypatch.setattr(pipeline, "_verify_embedding_connectivity", _noop_verify)

    # 1. Initial build uses global 1024/32 -> 1 chunk for doc1.
    assert await pipeline.initialize("notes", [str(doc1)])
    initial_status = params_status(kb_dir, config_service.get_kb_config("notes"))
    assert initial_status["reindex_recommended"] is False
    assert initial_status["published"] == {
        "chunk_size": 1024,
        "chunk_overlap": 32,
        "parse_engine": None,
    }

    # 2. Override KB to 128/16; KB remains usable (not locked into needs_reindex),
    #    and status recommends a rebuild.
    saved = config_service.update_preferences(
        "notes", {"indexing_overrides": {"chunk_size": 128, "chunk_overlap": 16}}
    )
    assert saved["needs_reindex"] is False
    after_edit = params_status(kb_dir, saved)
    assert after_edit["reindex_recommended"] is True

    # 3. Incremental upload before re-indexing reuses published 1024/32 -> 1 new chunk.
    assert await pipeline.add_documents("notes", [str(doc2)])
    version2 = kb_dir / "version-2"
    assert read_published_params(version2) == IndexingParams(1024, 32, None)
    appended_index = storage.vector_store.load_index(version2)
    assert len(appended_index.docstore.docs) == 2
    assert (
        params_status(kb_dir, config_service.get_kb_config("notes"))["reindex_recommended"] is True
    )

    # 4. Full re-index applies the 128/16 override across all documents.
    assert await pipeline.initialize("notes", [str(doc1), str(doc2)])
    version3 = kb_dir / "version-3"
    assert read_published_params(version3) == IndexingParams(128, 16, None)
    rebuilt_index = storage.vector_store.load_index(version3)
    assert len(rebuilt_index.docstore.docs) > 4
    final_status = params_status(kb_dir, config_service.get_kb_config("notes"))
    assert final_status["reindex_recommended"] is False


@pytest.mark.asyncio
async def test_interrupted_rebuild_discards_checkpoint_when_chunk_params_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("llama_index.core")
    from llama_index.core import Settings
    from llama_index.core.embeddings import MockEmbedding

    from deeptutor.knowledge.indexing_run import IndexingRun, load_run
    from deeptutor.services.rag.pipelines.llamaindex import storage
    from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

    config_service = KnowledgeBaseConfigService(tmp_path / "kb_config.json")
    config_service.set_kb_config(
        "kb",
        {
            "rag_provider": "llamaindex",
            "indexing_overrides": {"chunk_size": 1024, "chunk_overlap": 32},
        },
    )

    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    raw.mkdir(parents=True)
    prose = " ".join(
        f"Detailed sentence {idx} covering differential equations and boundary conditions."
        for idx in range(1, 28)
    )
    first, second = raw / "first.txt", raw / "second.txt"
    first.write_text(prose, encoding="utf-8")
    second.write_text(prose, encoding="utf-8")

    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=4))
    monkeypatch.setattr(
        storage.retrievers, "persist_bm25_retriever", lambda *_args, **_kwargs: False
    )

    def make_pipeline() -> LlamaIndexPipeline:
        pipeline = LlamaIndexPipeline(str(tmp_path), signature_provider=_signature)
        monkeypatch.setattr(pipeline, "_configure_settings", lambda: None)

        async def _noop_verify() -> None:
            return None

        monkeypatch.setattr(pipeline, "_verify_embedding_connectivity", _noop_verify)
        return pipeline

    original_snapshot = storage._write_embedding_snapshot
    snapshots = 0

    def fail_second_snapshot(*args, **kwargs):
        nonlocal snapshots
        snapshots += 1
        if snapshots == 2:
            raise OSError("simulated interruption")
        return original_snapshot(*args, **kwargs)

    monkeypatch.setattr(storage, "_write_embedding_snapshot", fail_second_snapshot)
    with pytest.raises(OSError, match="simulated interruption"):
        async with IndexingRun(kb_dir, [str(first), str(second)], provider="llamaindex"):
            await make_pipeline().initialize("kb", [str(first), str(second)])

    failed_run = load_run(kb_dir)
    old_candidate = Path(failed_run["candidate_storage"])
    checkpoint = json.loads(
        (old_candidate / ".embedding-checkpoint.json").read_text(encoding="utf-8")
    )
    assert checkpoint["indexing_params"] == IndexingParams(1024, 32, None).fingerprint()

    # Change chunk_size before retrying -> checkpoint fingerprint no longer matches.
    config_service.update_preferences(
        "kb", {"indexing_overrides": {"chunk_size": 128, "chunk_overlap": 16}}
    )
    monkeypatch.setattr(storage, "_write_embedding_snapshot", original_snapshot)

    embedded_sources: list[str] = []
    original_to_nodes = storage.ingestion.documents_to_nodes

    def track_embedded(documents, **kwargs):
        embedded_sources.extend(Path(doc.metadata["file_path"]).name for doc in documents)
        return original_to_nodes(documents, **kwargs)

    monkeypatch.setattr(storage.ingestion, "documents_to_nodes", track_embedded)
    async with IndexingRun(kb_dir, [str(first), str(second)], provider="llamaindex") as run:
        assert await make_pipeline().initialize("kb", [str(first), str(second)])
        new_candidate = Path(run.data["candidate_storage"])
        run.finish("completed", version=new_candidate.name)

    assert new_candidate != old_candidate
    # Both sources had to be re-chunked with chunk_size=128; first.txt was NOT reused.
    assert embedded_sources == ["first.txt", "second.txt"]
    assert read_published_params(new_candidate) == IndexingParams(128, 16, None)


def test_indexing_params_api_and_create_form_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import deeptutor.api.routers.knowledge as knowledge_router
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    kb_root = tmp_path / "knowledge_bases"
    (kb_root / "llama_kb").mkdir(parents=True)
    (kb_root / "graph_kb").mkdir(parents=True)
    manager = KnowledgeBaseManager(base_dir=str(kb_root))
    manager.config_service.set_kb_config(
        "llama_kb", {"rag_provider": "llamaindex", "status": "ready"}
    )
    manager.config_service.set_kb_config(
        "graph_kb", {"rag_provider": "graphrag", "status": "ready"}
    )

    # Simulate an existing published version on llama_kb so reindex_recommended triggers.
    version_dir = kb_root / "llama_kb" / "version-1"
    version_dir.mkdir(parents=True)
    (version_dir / "docstore.json").write_text("{}", encoding="utf-8")
    (version_dir / "index_store.json").write_text("{}", encoding="utf-8")
    (version_dir / "meta.json").write_text(
        json.dumps({"version": "version-1", "provider": "llamaindex", "state": "published"}),
        encoding="utf-8",
    )

    monkeypatch.setattr(knowledge_router, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router, "_overridden_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router, "_current_kb_base_dir", lambda: kb_root)
    monkeypatch.setattr(
        knowledge_router,
        "resolve_kb",
        lambda name: type(
            "_Res",
            (),
            {"name": name, "base_dir": kb_root, "assigned": False},
        )(),
    )
    monkeypatch.setattr(knowledge_router, "manager_for_resource", lambda _res: manager)

    app = fastapi.FastAPI()
    app.include_router(knowledge_router.router, prefix="/api")
    client = TestClient(app)

    # Read initial defaults.
    res = client.get("/api/knowledge-bases/llama_kb/indexing-params")
    assert res.status_code == 200
    body = res.json()
    assert body["supported"] is True
    assert body["overrides"] == {}
    assert body["reindex_recommended"] is False

    # Save per-KB overrides -> recommends re-index.
    res = client.put(
        "/api/knowledge-bases/llama_kb/indexing-params",
        json={"chunk_size": 256, "chunk_overlap": 24, "parse_engine": "markitdown"},
    )
    assert res.status_code == 200
    updated = res.json()
    assert updated["overrides"] == {
        "chunk_size": 256,
        "chunk_overlap": 24,
        "parse_engine": "markitdown",
    }
    assert updated["effective"]["chunk_size"] == 256
    assert updated["effective"]["chunk_overlap"] == 24
    assert updated["effective"]["parse_engine"] == "markitdown"
    assert updated["reindex_recommended"] is True

    # Resetting back to all-null clears overrides from kb_config.json.
    res = client.put(
        "/api/knowledge-bases/llama_kb/indexing-params",
        json={"chunk_size": None, "chunk_overlap": None, "parse_engine": None},
    )
    assert res.status_code == 200
    assert res.json()["overrides"] == {}
    assert "indexing_overrides" not in manager.config_service.get_kb_config("llama_kb")

    # Invalid geometry -> 422.
    res = client.put(
        "/api/knowledge-bases/llama_kb/indexing-params",
        json={"chunk_size": 100, "chunk_overlap": 120},
    )
    assert res.status_code == 422

    # Unknown KB -> 404.
    assert client.get("/api/knowledge-bases/missing_kb/indexing-params").status_code == 404

    # Non-LlamaIndex KB rejects non-empty overrides.
    assert client.get("/api/knowledge-bases/graph_kb/indexing-params").json()["supported"] is False
    res = client.put(
        "/api/knowledge-bases/graph_kb/indexing-params",
        json={"chunk_size": 256},
    )
    assert res.status_code == 422

    # Form parser helper used by POST /api/knowledge-bases.
    assert knowledge_router._parse_indexing_overrides_form(
        '{"chunk_size": 384, "chunk_overlap": 48, "parse_engine": "liteparse"}',
        "llamaindex",
    ) == {"chunk_size": 384, "chunk_overlap": 48, "parse_engine": "liteparse"}
    with pytest.raises(fastapi.HTTPException) as bad_json:
        knowledge_router._parse_indexing_overrides_form("{invalid", "llamaindex")
    assert bad_json.value.status_code == 400

    with pytest.raises(fastapi.HTTPException) as wrong_provider:
        knowledge_router._parse_indexing_overrides_form('{"chunk_size": 256}', "lightrag")
    assert wrong_provider.value.status_code == 400


def test_per_kb_missing_parser_on_pdf_logs_primary_error_without_false_ocr_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    pytest.importorskip("llama_index.core")
    import deeptutor.services.parsing as parsing
    from deeptutor.services.parsing.types import ParserError
    from deeptutor.services.rag.pipelines.llamaindex.document_loader import (
        LlamaIndexDocumentLoader,
    )
    from deeptutor.services.rag.pipelines.llamaindex.indexing_params import use_params

    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 stub")
    calls: list[tuple[str, str | None]] = []

    class _MissingMarkitdownService:
        def parse(self, source_path: str | Path, engine: str | None = None, **_kwargs):
            calls.append((Path(source_path).name, engine))
            raise ParserError(f"{engine} isn't installed")

    monkeypatch.setattr(parsing, "get_parse_service", lambda: _MissingMarkitdownService())

    with caplog.at_level("WARNING"), use_params(IndexingParams(256, 32, "markitdown")):
        documents = asyncio.run(LlamaIndexDocumentLoader().load([str(pdf_path)]))

    assert documents == []
    # Only the requested primary engine ran; no misleading OCR fallback attempt.
    assert calls == [("resume.pdf", "markitdown")]
    assert "the 'markitdown' document-parsing engine could not handle it" in caplog.text
    assert "Automatic OCR fallback failed" not in caplog.text
    assert "Skipped scanned PDF" not in caplog.text

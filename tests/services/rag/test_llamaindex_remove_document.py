"""Tests for single-document vector removal on flat FAISS LlamaIndex KBs (#3395)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.testclient import TestClient
from llama_index.core import Document, Settings, VectorStoreIndex
from llama_index.core.embeddings import BaseEmbedding
from llama_index.core.schema import ImageNode, NodeRelationship, RelatedNodeInfo, TextNode
import numpy as np
import pytest

from deeptutor.api.routers import knowledge as knowledge_router
from deeptutor.knowledge.indexing_run import IndexingBusyError, IndexingRun
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.services.config.knowledge_base_config import KnowledgeBaseConfigService
from deeptutor.services.rag import embedding_binding as binding
from deeptutor.services.rag.index_versioning import (
    EmbeddingSignature,
    list_kb_versions,
    resolve_storage_dir_for_read,
    write_version_meta,
)
from deeptutor.services.rag.pipelines.lightrag.write_lock import write_ownership
from deeptutor.services.rag.pipelines.llamaindex import retrievers, vector_store
from deeptutor.services.rag.pipelines.llamaindex import storage as storage_module
from deeptutor.services.rag.pipelines.llamaindex.config import (
    HYBRID_PROFILE,
    VECTOR_PROFILE,
    RetrievalConfig,
    VectorIndexConfig,
)
from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

faiss = pytest.importorskip("faiss")
pytest.importorskip("llama_index.vector_stores.faiss")

_DIM = 8
_VECTORS: dict[str, list[float]] = {
    # Normalizing these float32 vectors twice changes their stored bits.
    "alpha": [1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "beta": [0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "gamma": [0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "delta": [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0],
}
_SIG = EmbeddingSignature(
    binding="openai",
    model="test-embed",
    dimension=_DIM,
    base_url="https://example.invalid/v1",
    api_version="",
)


class _DeterministicEmbed(BaseEmbedding):
    def _vec(self, text: str) -> list[float]:
        for key, vec in _VECTORS.items():
            if key in text:
                return list(vec)
        return [0.0] * (_DIM - 1) + [1.0]

    def _get_text_embedding(self, text: str) -> list[float]:
        return self._vec(text)

    def _get_query_embedding(self, query: str) -> list[float]:
        return self._vec(query)

    async def _aget_text_embedding(self, text: str) -> list[float]:
        return self._vec(text)

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return self._vec(query)


@pytest.fixture(autouse=True)
def _reset_caches(monkeypatch):
    monkeypatch.setattr(Settings, "_embed_model", _DeterministicEmbed())
    storage_module.clear_index_cache()
    yield
    storage_module.clear_index_cache()


def _text_node(
    kb_dir: Path, rel_path: str, node_id: str, text: str, *, document_key: str | None = None
) -> TextNode:
    meta: dict[str, Any] = {
        "file_name": Path(rel_path).name,
        "file_path": str(kb_dir / "raw" / rel_path),
    }
    if document_key is not None:
        meta["document_key"] = document_key
    return TextNode(id_=node_id, text=text, metadata=meta)


def _seed_kb(
    base_dir: Path,
    kb_name: str,
    nodes: list[Any],
    raw_files: dict[str, str],
    *,
    load_files: bool = False,
    index_config: VectorIndexConfig | None = None,
    use_simple: bool = False,
    source_pages: list[dict[str, Any]] | None = None,
) -> tuple[Path, Path]:
    kb_dir, version_dir = base_dir / kb_name, base_dir / kb_name / "version-1"
    version_dir.mkdir(parents=True, exist_ok=True)
    for rel, content in raw_files.items():
        path = kb_dir / "raw" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    if load_files:
        from deeptutor.services.rag.pipelines.llamaindex.ingestion import documents_to_nodes

        ids = {node.metadata["file_path"]: node.node_id for node in nodes}
        loader = _pipeline(base_dir).document_loader
        nodes = documents_to_nodes(asyncio.run(loader.load(list(ids), kb_dir=kb_dir)))
        for node in nodes:
            node.id_ = ids[node.metadata["file_path"]]

    embed = _DeterministicEmbed()
    for node in nodes:
        if node.embedding is None:
            node.embedding = embed.get_text_embedding(node.get_content())

    ctx = None if use_simple else vector_store.new_faiss_storage_context(_DIM, index_config)
    assert use_simple or ctx is not None
    index = VectorStoreIndex(nodes=nodes, storage_context=ctx, embed_model=embed)
    index.storage_context.persist(persist_dir=str(version_dir))
    storage_module._persist_bm25_sidecar(index, version_dir, record_snapshot=True)
    if source_pages is not None:
        (version_dir / "source_pages.json").write_text(
            json.dumps({"schema_version": 1, "pages": source_pages}), encoding="utf-8"
        )
    write_version_meta(kb_dir, _SIG, storage_dir=version_dir)
    return kb_dir, version_dir


def _pipeline(base_dir: Path) -> LlamaIndexPipeline:
    return LlamaIndexPipeline(kb_base_dir=str(base_dir), signature_provider=lambda: _SIG)


@pytest.mark.asyncio
async def test_remove_document_reuses_vectors_without_reembedding_and_updates_bm25(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    kb_dir = tmp_path / "kb"
    keep = _text_node(kb_dir, "keep.md", "n-keep", "alpha thermodynamics notes")
    drop = _text_node(kb_dir, "delete_me.md", "n-del", "beta obsolete lecture")
    keep.relationships[NodeRelationship.SOURCE] = RelatedNodeInfo(node_id="keep-ref")
    drop.relationships[NodeRelationship.SOURCE] = RelatedNodeInfo(node_id="drop-ref")
    _, v1 = _seed_kb(
        tmp_path, "kb", [keep, drop], {"keep.md": keep.text, "delete_me.md": drop.text}
    )
    original = vector_store.load_index(v1, embed_model=_DeterministicEmbed())
    original.docstore.set_document_hash("keep-ref", "original-hash")
    original.docstore.set_document_hash("drop-ref", "deleted-hash")
    original.docstore.persist(str(v1 / "docstore.json"))
    orig_vec = original.vector_store.client.reconstruct(0).copy()

    def _forbid_embed(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("remove_document must never invoke an embedding model")

    with monkeypatch.context() as patch:
        patch.setattr(_DeterministicEmbed, "_vec", _forbid_embed)
        patch.setattr(
            "deeptutor.services.rag.pipelines.llamaindex.embedding_adapter.current_embedding",
            _forbid_embed,
        )
        assert await _pipeline(tmp_path).remove_document("kb", "delete_me.md") is True

    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active is not None and active.name == "version-2"
    pruned = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert pruned.vector_store.client.ntotal == 1
    assert pruned.docstore.get_document_hash("keep-ref") == "original-hash"
    assert pruned.docstore.get_document_hash("drop-ref") is None
    assert dict(pruned.index_struct.nodes_dict) == {"0": "n-keep"}
    np.testing.assert_array_equal(pruned.vector_store.client.reconstruct(0), orig_vec)

    dense_hits = retrievers.build_retriever(
        pruned, active, top_k=5, config=RetrievalConfig(profile=VECTOR_PROFILE)
    ).retrieve("beta obsolete lecture")
    assert [h.node.node_id for h in dense_hits] == ["n-keep"]

    if retrievers.bm25_available():
        assert retrievers.has_complete_bm25_sidecar(pruned, active)
        hybrid_hits = retrievers.build_retriever(
            pruned, active, top_k=5, config=RetrievalConfig(profile=HYBRID_PROFILE)
        ).retrieve("alpha thermodynamics")
        assert [h.node.node_id for h in hybrid_hits] == ["n-keep"]
        bm25 = retrievers.build_bm25_retriever(pruned, active, top_k=5)
        assert bm25 is not None and [row["node_id"] for row in bm25.corpus] == ["n-keep"]


@pytest.mark.asyncio
async def test_remove_document_compacts_interleaved_chunks_and_isolates_subfolders(
    tmp_path: Path,
) -> None:
    kb_dir = tmp_path / "kb"
    _, v1 = _seed_kb(
        tmp_path,
        "kb",
        [
            _text_node(kb_dir, "dir1/notes.md", "a0", "alpha chunk zero"),
            _text_node(kb_dir, "dir2/notes.md", "b0", "beta sibling folder"),
            _text_node(kb_dir, "dir1/notes.md", "a1", "gamma chunk one"),
            _text_node(kb_dir, "keep.md", "k0", "delta root keep"),
        ],
        {"dir1/notes.md": "alpha gamma", "dir2/notes.md": "beta", "keep.md": "delta"},
    )
    orig = vector_store.load_index(v1, embed_model=_DeterministicEmbed()).vector_store.client
    expected = [orig.reconstruct(1).copy(), orig.reconstruct(3).copy()]

    assert await _pipeline(tmp_path).remove_document("kb", "dir1/notes.md") is True
    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active is not None
    pruned = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert dict(pruned.index_struct.nodes_dict) == {"0": "b0", "1": "k0"}
    for idx, vec in enumerate(expected):
        np.testing.assert_array_equal(pruned.vector_store.client.reconstruct(idx), vec)


@pytest.mark.asyncio
async def test_remove_document_handles_images_and_source_pages(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    img_path = kb_dir / "raw" / "images" / "diagram.png"
    img_node = ImageNode(
        id_="n-img",
        text="[Image] diagram.png\n\nbeta diagram",
        image_path=str(img_path),
        image_mimetype="image/png",
        metadata={"file_name": "diagram.png", "file_path": str(img_path), "content_type": "image"},
        embedding=list(_VECTORS["beta"]),
    )
    _seed_kb(
        tmp_path,
        "kb",
        [
            _text_node(kb_dir, "keep.pdf", "n-pdf", "alpha pdf", document_key="keep.pdf"),
            _text_node(kb_dir, "drop.pdf", "n-drop", "gamma drop", document_key="drop.pdf"),
            img_node,
        ],
        {"keep.pdf": "keep", "drop.pdf": "drop", "images/diagram.png": "png"},
        source_pages=[
            {"document_key": "keep.pdf", "page_index": 0, "source_schema_version": 1},
            {"document_key": "drop.pdf", "page_index": 0, "source_schema_version": 1},
        ],
    )
    pipe = _pipeline(tmp_path)
    assert await pipe.remove_document("kb", "images/diagram.png") is True
    assert await pipe.remove_document("kb", "drop.pdf") is True

    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active is not None and active.name == "version-3"
    pruned = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert set(pruned.docstore.docs.keys()) == {"n-pdf"}
    pages = json.loads((active / "source_pages.json").read_text(encoding="utf-8"))["pages"]
    assert [p["document_key"] for p in pages] == ["keep.pdf"]


@pytest.mark.asyncio
async def test_remove_last_document_publishes_empty_index_and_allows_insert(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    _seed_kb(
        tmp_path, "kb", [_text_node(kb_dir, "only.md", "n-only", "alpha")], {"only.md": "alpha"}
    )

    assert await _pipeline(tmp_path).remove_document("kb", "only.md") is True
    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active is not None and active.name == "version-2"
    empty = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert empty.vector_store.client.ntotal == 0 and empty.docstore.docs == {}
    assert not (active / retrievers.BM25_PERSIST_DIRNAME).exists()
    assert storage_module.retrieve_nodes(active, "alpha", top_k=3) == []

    v3 = kb_dir / "version-3"
    v3.mkdir()
    assert storage_module.insert_documents(active, v3, [Document(text="gamma new")]) == 1
    assert (
        vector_store.load_index(v3, embed_model=_DeterministicEmbed()).vector_store.client.ntotal
        == 1
    )


@pytest.mark.asyncio
async def test_remove_document_validation_failure_and_unsupported_fallbacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pipe = _pipeline(tmp_path)
    hnsw = VectorIndexConfig(type="hnsw", hnsw_m=8, hnsw_ef_construction=32, hnsw_ef_search=16)
    for name, options in (("kb-hnsw", {"index_config": hnsw}), ("kb-simple", {"use_simple": True})):
        node = _text_node(tmp_path / name, "a.md", "n1", "alpha")
        kb_dir, _ = _seed_kb(tmp_path, name, [node], {"a.md": "alpha"}, **options)
        assert await pipe.remove_document(name, "a.md") is False
        assert not (kb_dir / "version-2").exists()

    (tmp_path / "kb-empty" / "raw").mkdir(parents=True)
    assert await pipe.remove_document("kb-empty", "missing.pdf") is False

    kb_dir = tmp_path / "kb-fail"
    _seed_kb(
        tmp_path,
        "kb-fail",
        [_text_node(kb_dir, "keep.md", "k", "alpha"), _text_node(kb_dir, "drop.md", "d", "beta")],
        {"keep.md": "alpha", "drop.md": "beta"},
    )
    monkeypatch.setattr(
        storage_module,
        "_validate_pruned_candidate",
        lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("simulated validation failure")),
    )
    with pytest.raises(ValueError, match="simulated validation failure"):
        await pipe.remove_document("kb-fail", "drop.md")
    assert not (kb_dir / "version-2").exists()
    assert [v["version"] for v in list_kb_versions(kb_dir)] == ["version-1"]

    candidate = kb_dir / "version-2"
    iterdir = Path.iterdir

    def fail_listing(path):
        if path == candidate:
            raise OSError("candidate listing failed")
        return iterdir(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "iterdir", fail_listing)
        with pytest.raises(ValueError, match="simulated validation failure"):
            await pipe.remove_document("kb-fail", "drop.md")
    assert any(
        r.levelname == "WARNING" and "candidate listing failed" in r.message for r in caplog.records
    )
    assert (candidate / ".building.json").is_file()
    assert {v["version"]: v["ready"] for v in list_kb_versions(kb_dir)} == {
        "version-1": True,
        "version-2": False,
    }
    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active == kb_dir / "version-1"
    original = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert set(original.docstore.docs) == {"k", "d"}


def _seed_api_kb(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    files: dict[str, tuple[str, str]],
    *,
    base_dir: Path | None = None,
    node_paths: dict[str, str] | None = None,
    load_files: bool = False,
) -> tuple[FastAPI, Path]:
    base_dir = base_dir or tmp_path / "kbs"
    manager = KnowledgeBaseManager(base_dir=str(base_dir.resolve()))
    monkeypatch.setattr(knowledge_router, "get_kb_manager", lambda: manager)
    monkeypatch.setattr("deeptutor.services.pocketbase_client.is_pocketbase_enabled", lambda: False)
    for target in (
        "deeptutor.services.rag.embedding_signature.signature_from_embedding_config",
        "deeptutor.services.rag.pipelines.llamaindex.pipeline.signature_from_embedding_config",
    ):
        monkeypatch.setattr(target, lambda: _SIG)

    kb_dir = base_dir / "kb"
    nodes = [_text_node(kb_dir, rel, nid, txt) for rel, (nid, txt) in files.items()]
    for node in nodes:
        if node_paths and node.node_id in node_paths:
            node.metadata["file_path"] = node_paths[node.node_id]
    _seed_kb(
        base_dir,
        "kb",
        nodes,
        {rel: txt for rel, (_, txt) in files.items()},
        load_files=load_files,
    )
    (kb_dir / "metadata.json").write_text(
        json.dumps({"file_hashes": {rel: f"h-{nid}" for rel, (nid, _) in files.items()}}),
        encoding="utf-8",
    )
    manager.config.setdefault("knowledge_bases", {})["kb"] = {
        "path": "kb",
        "rag_provider": "llamaindex",
        "status": "ready",
    }
    manager._save_config()
    app = FastAPI()
    app.include_router(knowledge_router.router, prefix="/api")
    return app, kb_dir


@pytest.mark.parametrize("status", ["ready", "changed"])
def test_delete_kb_file_api_respects_embedding_binding(monkeypatch, tmp_path, status):
    app, kb_dir = _seed_api_kb(monkeypatch, tmp_path, {"drop.md": ("n-drop", "beta")})
    selection = {"profile_id": "p", "model_id": "a"}
    model = {"id": "a", "model": "bound", "dimension": str(_DIM)}
    profile = {
        "id": "p",
        "binding": "openai",
        "api_key": "test",
        "base_url": _SIG.base_url,
        "models": [model],
    }
    catalog = {"services": {"embedding": {"profiles": [profile]}}}
    monkeypatch.setattr(binding, "load_catalog", lambda: catalog)
    config = binding.get_embedding_config(selection, catalog=catalog)
    bound = binding.signature_from_config(config)
    write_version_meta(kb_dir, bound, storage_dir=kb_dir / "version-1")
    manager = knowledge_router.get_kb_manager()
    entry = manager.config["knowledge_bases"]["kb"]
    stored = replace(config, model="previous") if status == "changed" else config
    model["model"] = stored.model
    entry.update(binding.binding_fields(selection, stored))
    manager._save_config()
    resolve = knowledge_router._resolve_raw_file_or_404

    def change_catalog(*args, **kwargs):
        target = resolve(*args, **kwargs)
        # Change the catalog after the route has checked writability.
        model["model"] = config.model
        assert binding.binding_status(entry, kb_dir=kb_dir)[0] == status
        return target

    monkeypatch.setattr(knowledge_router, "_resolve_raw_file_or_404", change_catalog)
    with TestClient(app) as client:
        res = client.delete("/api/knowledge-bases/kb/files/drop.md")

    assert res.status_code == 200
    assert res.json() == {"status": "ok", "path": "drop.md", "was_indexed": status == "changed"}
    assert not (kb_dir / "raw" / "drop.md").exists()
    active = resolve_storage_dir_for_read(kb_dir, bound)
    if status == "changed":
        assert active == kb_dir / "version-1"
        assert not (kb_dir / "version-2").exists()
    else:
        assert active == kb_dir / "version-2"


_WHITESPACE_FILES = {
    "a.md": ("n-plain", "alpha plain filename"),
    " a.md": ("n-space", "beta leading space filename"),
}


@pytest.mark.parametrize(
    ("files", "delete_rel"),
    [
        (
            {
                "keep.md": ("n-keep", "alpha unique surviving theorem"),
                "delete_me.md": ("n-del", "beta unique deleted postulate"),
            },
            "delete_me.md",
        ),
        (
            {
                "dir1/notes.md": ("n-dir1", "beta unique deleted postulate"),
                "dir2/notes.md": ("n-dir2", "alpha unique surviving theorem"),
            },
            "dir1/notes.md",
        ),
        (_WHITESPACE_FILES, " a.md"),
        (_WHITESPACE_FILES, "a.md"),
    ],
)
def test_delete_kb_file_api_prunes_vectors_and_reloads_cleanly_for_vector_and_hybrid(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    files: dict[str, tuple[str, str]],
    delete_rel: str,
) -> None:
    (surviving_rel,) = files.keys() - {delete_rel}
    surviving_id, surviving_query = files[surviving_rel]
    _, deleted_query = files[delete_rel]
    _, deleted_phrase = deleted_query.split(" ", 1)
    app, kb_dir = _seed_api_kb(monkeypatch, tmp_path, files)
    with TestClient(app) as client:
        res = client.delete(f"/api/knowledge-bases/kb/files/{quote(delete_rel)}")

    assert res.status_code == 200
    assert res.json() == {"status": "ok", "path": delete_rel, "was_indexed": False}
    assert not (kb_dir / "raw" / delete_rel).exists()
    assert (kb_dir / "raw" / surviving_rel).is_file()
    assert json.loads((kb_dir / "metadata.json").read_text(encoding="utf-8"))["file_hashes"] == {
        surviving_rel: f"h-{surviving_id}"
    }

    # Drop in-memory caches so retrieval must reload the persisted copy from disk.
    storage_module.clear_index_cache()
    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active is not None and active.name == "version-2"
    reloaded = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert set(reloaded.docstore.docs) == {surviving_id}
    if retrievers.bm25_available():
        assert retrievers.has_complete_bm25_sidecar(reloaded, active)

    profiles = [VECTOR_PROFILE] + ([HYBRID_PROFILE] if retrievers.bm25_available() else [])
    for profile in profiles:
        retriever = retrievers.build_retriever(
            reloaded, active, top_k=5, config=RetrievalConfig(profile=profile)
        )
        kept_hits = retriever.retrieve(surviving_query)
        assert [h.node.node_id for h in kept_hits] == [surviving_id]
        assert kept_hits[0].node.get_content() == surviving_query

        deleted_hits = retriever.retrieve(deleted_query)
        assert [h.node.node_id for h in deleted_hits] == [surviving_id]
        assert all(deleted_phrase not in h.node.get_content() for h in deleted_hits)


@pytest.mark.parametrize(
    ("broken_file", "contents", "was_indexed"),
    [
        ("docstore.json", b"{", False),
        ("docstore.json", b"{", True),
        ("docstore.json", b"false", False),
        ("docstore.json", b'{"docstore/data": {"n-keep": {}}}', False),
        (
            "index_store.json",
            b'{"index_store/data": {"bad": {"__type__": "unsupported", "__data__": "{}"}}}',
            False,
        ),
        (vector_store.DEFAULT_VECTOR_STORE_FILENAME, b"invalid FAISS index", False),
    ],
)
def test_delete_kb_file_api_falls_back_when_source_index_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    broken_file: str,
    contents: bytes,
    was_indexed: bool,
) -> None:
    files = {"keep.md": ("n-keep", "alpha")}
    if was_indexed:
        files["drop.md"] = ("n-drop", "beta")
    app, kb_dir = _seed_api_kb(monkeypatch, tmp_path, files)
    target = kb_dir / "raw" / "drop.md"
    if not was_indexed:
        target.write_text("never indexed", encoding="utf-8")
    broken_source = kb_dir / "version-1" / broken_file
    _assert_unreadable_fallback(app, kb_dir, broken_source, contents, was_indexed)


def _assert_unreadable_fallback(app, kb_dir, broken_source, contents, was_indexed):
    broken_source.write_bytes(contents)
    with TestClient(app) as client:
        response = client.delete("/api/knowledge-bases/kb/files/drop.md")

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "ok", "path": "drop.md", "was_indexed": was_indexed}
    assert not (kb_dir / "raw" / "drop.md").exists()
    assert (kb_dir / "raw" / "keep.md").is_file()
    assert json.loads((kb_dir / "metadata.json").read_text(encoding="utf-8"))["file_hashes"] == {
        "keep.md": "h-n-keep"
    }
    assert broken_source.read_bytes() == contents
    assert not (kb_dir / "version-2").exists()


@pytest.mark.parametrize(
    "broken_field", ["source_relationship", "docstore/ref_doc_info", "docstore/metadata"]
)
def test_delete_kb_file_api_falls_back_when_source_document_metadata_is_unreadable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, broken_field: str
) -> None:
    app, kb_dir = _seed_api_kb(
        monkeypatch, tmp_path, {"keep.md": ("n-keep", "alpha"), "drop.md": ("n-drop", "beta")}
    )
    source = kb_dir / "version-1" / "docstore.json"
    persisted = json.loads(source.read_bytes())
    ref_info = RelatedNodeInfo(node_id="kept-ref").to_dict()
    source_relationship = [ref_info] if broken_field == "source_relationship" else ref_info
    persisted["docstore/data"]["n-keep"]["__data__"]["relationships"] = {
        NodeRelationship.SOURCE.value: source_relationship
    }
    if broken_field != "source_relationship":
        persisted[broken_field] = {"kept-ref": []}
    _assert_unreadable_fallback(app, kb_dir, source, json.dumps(persisted).encode(), True)


def test_delete_kb_file_api_failure_and_lock_conflict_preserve_file_and_index(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app, kb_dir = _seed_api_kb(
        monkeypatch, tmp_path, {"keep.md": ("n-keep", "alpha"), "delete_me.md": ("n-del", "beta")}
    )
    with write_ownership(kb_dir), TestClient(app) as client:
        conflict = client.delete("/api/knowledge-bases/kb/files/delete_me.md")
    assert conflict.status_code == 409 and (kb_dir / "raw" / "delete_me.md").exists()

    monkeypatch.setattr(
        storage_module,
        "_validate_pruned_candidate",
        lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("corrupted candidate")),
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        failed = client.delete("/api/knowledge-bases/kb/files/delete_me.md")
    assert failed.status_code == 500 and "corrupted candidate" in failed.json()["detail"]
    assert (kb_dir / "raw" / "delete_me.md").exists() and not (kb_dir / "version-2").exists()
    assert resolve_storage_dir_for_read(kb_dir, _SIG).name == "version-1"


def test_delete_kb_file_api_raw_delete_failure_aborts_staged_index_and_allows_retry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """If raw-file deletion fails after staging, the pruned candidate must not be published."""
    app, kb_dir = _seed_api_kb(
        monkeypatch,
        tmp_path,
        {"keep.md": ("n-keep", "alpha kept"), "delete_me.md": ("n-del", "beta locked")},
    )

    real_remove_raw = knowledge_router.remove_raw_document

    def _fail_unlink(*_args: Any, **_kwargs: Any) -> Any:
        raise PermissionError("simulated filesystem lock on raw file")

    monkeypatch.setattr(knowledge_router, "remove_raw_document", _fail_unlink)
    with TestClient(app, raise_server_exceptions=False) as client:
        failed = client.delete("/api/knowledge-bases/kb/files/delete_me.md")

    assert failed.status_code == 500
    # Raw file, file_hashes, and published version-1 all remain consistent (both still include delete_me.md).
    assert (kb_dir / "raw" / "delete_me.md").exists()
    assert json.loads((kb_dir / "metadata.json").read_text(encoding="utf-8"))["file_hashes"] == {
        "keep.md": "h-n-keep",
        "delete_me.md": "h-n-del",
    }
    assert not (kb_dir / "version-2").exists()
    active_after_fail = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active_after_fail is not None and active_after_fail.name == "version-1"
    still_full = vector_store.load_index(active_after_fail, embed_model=_DeterministicEmbed())
    assert set(still_full.docstore.docs) == {"n-keep", "n-del"}

    # Worker ownership was released on abort, so retrying once the lock clears succeeds cleanly.
    monkeypatch.setattr(knowledge_router, "remove_raw_document", real_remove_raw)
    with TestClient(app) as client:
        retried = client.delete("/api/knowledge-bases/kb/files/delete_me.md")
    assert retried.status_code == 200
    assert retried.json() == {"status": "ok", "path": "delete_me.md", "was_indexed": False}
    assert not (kb_dir / "raw" / "delete_me.md").exists()
    active_after_retry = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active_after_retry is not None and active_after_retry.name == "version-2"
    pruned = vector_store.load_index(active_after_retry, embed_model=_DeterministicEmbed())
    assert set(pruned.docstore.docs) == {"n-keep"}


@pytest.mark.asyncio
async def test_remove_document_leaves_older_embedding_signature_versions_untouched(
    tmp_path: Path,
) -> None:
    """Per #3395 first-cut scope, non-active embedding-signature versions stay untouched."""
    old_sig = replace(_SIG, model="legacy-embed")
    kb_dir = tmp_path / "kb"
    nodes = [
        _text_node(kb_dir, "keep.md", "n-keep", "alpha keep"),
        _text_node(kb_dir, "delete_me.md", "n-del", "beta drop"),
    ]
    _seed_kb(tmp_path, "kb", nodes, {"keep.md": "alpha keep", "delete_me.md": "beta drop"})
    # Re-stamp version-1 under old_sig, and seed version-2 under active _SIG.
    write_version_meta(kb_dir, old_sig, storage_dir=kb_dir / "version-1")
    v2 = kb_dir / "version-2"
    v2.mkdir()
    ctx = vector_store.new_faiss_storage_context(_DIM)
    assert ctx is not None
    idx = VectorStoreIndex(nodes=nodes, storage_context=ctx, embed_model=_DeterministicEmbed())
    idx.storage_context.persist(persist_dir=str(v2))
    write_version_meta(kb_dir, _SIG, storage_dir=v2)

    assert await _pipeline(tmp_path).remove_document("kb", "delete_me.md") is True

    active_dir = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active_dir is not None and active_dir.name == "version-3"
    assert set(
        vector_store.load_index(active_dir, embed_model=_DeterministicEmbed()).docstore.docs
    ) == {"n-keep"}

    legacy_dir = resolve_storage_dir_for_read(kb_dir, old_sig)
    assert legacy_dir is not None and legacy_dir.name == "version-1"
    assert set(
        vector_store.load_index(legacy_dir, embed_model=_DeterministicEmbed()).docstore.docs
    ) == {"n-keep", "n-del"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delete_name", "surviving_id"), [(" a.md", "n-plain"), ("a.md", "n-space")]
)
async def test_remove_document_fallback_filename_preserves_leading_whitespace(
    tmp_path: Path, delete_name: str, surviving_id: str
) -> None:
    kb_dir = tmp_path / "kb"
    nodes = [
        TextNode(id_="n-plain", text="alpha plain", metadata={"file_name": "a.md"}),
        TextNode(id_="n-space", text="beta spaced", metadata={"file_name": " a.md"}),
    ]
    _seed_kb(tmp_path, "kb", nodes, {"a.md": "alpha plain", " a.md": "beta spaced"})

    assert await _pipeline(tmp_path).remove_document("kb", delete_name) is True
    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active is not None and active.name == "version-2"
    assert set(
        vector_store.load_index(active, embed_model=_DeterministicEmbed()).docstore.docs
    ) == {surviving_id}


@pytest.mark.parametrize("another_file,with_hashes", [(False, True), (True, True), (True, False)])
def test_publish_failure_preserves_raw_and_allows_retry(
    monkeypatch, tmp_path, another_file, with_hashes
):
    files = {"a.md": ("a", "alpha")}
    if another_file:
        files["b.md"] = ("b", "beta")
    app, kb_dir = _seed_api_kb(monkeypatch, tmp_path, files)
    url = "/api/knowledge-bases/kb/files/"
    raw = kb_dir / "raw/a.md"
    metadata = kb_dir / "metadata.json"
    if not with_hashes:
        metadata.write_text("{}", encoding="utf-8")
    before = json.loads(metadata.read_bytes())
    attempted = False

    def reject_write(*args, **kwargs):
        raise OSError("disk full")

    def fail_publish(*args, **kwargs):
        nonlocal attempted
        attempted = True
        # The same disk cannot accept a second JSON write during rollback.
        patch.setattr("deeptutor.services.file_io._sync_to_disk", reject_write)
        raise OSError("simulated meta.json write failure")

    with TestClient(app, raise_server_exceptions=False) as client:
        with monkeypatch.context() as patch:
            patch.setattr(
                "deeptutor.services.rag.pipelines.llamaindex.pipeline.write_version_meta",
                fail_publish,
            )
            assert client.delete(url + "a.md").status_code == 500
        assert attempted
        assert raw.read_text() == "alpha" and not list(kb_dir.glob(".deleting-*"))
        assert json.loads(metadata.read_bytes()) == before
        assert not (kb_dir / "version-2").exists()
        active = resolve_storage_dir_for_read(kb_dir, _SIG)
        assert active == kb_dir / "version-1"
        reloaded = vector_store.load_index(active, embed_model=_DeterministicEmbed())
        hits = retrievers.build_retriever(
            reloaded, active, top_k=1, config=RetrievalConfig(profile=VECTOR_PROFILE)
        ).retrieve("alpha")
        assert [h.node.node_id for h in hits] == ["a"]

        if another_file:
            second = client.delete(url + "b.md")
            assert second.status_code == 200 and second.json()["was_indexed"] is False
            assert raw.exists() and not (kb_dir / "raw/b.md").exists()
            storage_module.clear_index_cache()
            active = resolve_storage_dir_for_read(kb_dir, _SIG)
            assert active == kb_dir / "version-2"
            kept = vector_store.load_index(active, embed_model=_DeterministicEmbed())
            assert set(kept.docstore.docs) == {"a"} and kept.vector_store.client.ntotal == 1

        retry = client.delete(url + "a.md")
    assert retry.status_code == 200 and retry.json()["was_indexed"] is False
    assert not raw.exists() and not list(kb_dir.glob(".deleting-*"))
    assert json.loads(metadata.read_bytes()) == ({"file_hashes": {}} if with_hashes else {})
    storage_module.clear_index_cache()
    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active == kb_dir / ("version-3" if another_file else "version-2")
    empty = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert empty.vector_store.client.ntotal == 0 and empty.docstore.docs == {}
    assert not (active / retrievers.BM25_PERSIST_DIRNAME).exists()


def test_pending_cleanup_failure_after_publish_still_removes_assets(monkeypatch, tmp_path):
    from deeptutor.services.rag.visual_assets import VisualAssetStore
    from tests.knowledge.test_visual_asset_cleanup import _publish_figure

    app, kb_dir = _seed_api_kb(monkeypatch, tmp_path, {"only.md": ("only", "alpha")})
    raw = kb_dir / "raw/only.md"
    figure = _publish_figure(kb_dir, raw, tag="only")
    source = raw.stat()
    unlink = os.unlink
    blocked = []

    def refuse_source_cleanup(path, *, dir_fd=None):
        try:
            current = os.stat(path, dir_fd=dir_fd)
        except FileNotFoundError:
            return unlink(path, dir_fd=dir_fd)
        if os.path.samestat(current, source):
            blocked.append(path)
            raise PermissionError("pending source locked")
        return unlink(path, dir_fd=dir_fd)

    with TestClient(app, raise_server_exceptions=False) as client, monkeypatch.context() as patch:
        patch.setattr(os, "unlink", refuse_source_cleanup)
        response = client.delete("/api/knowledge-bases/kb/files/only.md")
    assert blocked and response.status_code == 200
    assert response.json()["was_indexed"] is False and not raw.exists()
    assert figure not in VisualAssetStore(kb_dir).records()
    assert resolve_storage_dir_for_read(kb_dir, _SIG) == kb_dir / "version-2"


@pytest.fixture
def offline_embeddings(monkeypatch):
    async def offline(*_args, **_kwargs):
        pass

    monkeypatch.setattr(LlamaIndexPipeline, "_configure_settings_async", offline)
    monkeypatch.setattr(LlamaIndexPipeline, "_verify_embedding_connectivity", offline)
    for module in ("embedding_adapter", "ingestion"):
        monkeypatch.setattr(
            f"deeptutor.services.rag.pipelines.llamaindex.{module}.current_embedding",
            _DeterministicEmbed,
        )


@pytest.mark.asyncio
async def test_remove_document_preserves_source_indexing_params_across_delete_then_append(
    offline_embeddings, tmp_path: Path
) -> None:
    """Pruned versions inherit source indexing_params.json so later appends keep chunk/parser rules."""
    from deeptutor.services.rag.pipelines.llamaindex.indexing_params import (
        PARAMS_FILENAME,
        IndexingParams,
        read_published_params,
        write_params,
    )

    custom_params = IndexingParams(chunk_size=128, chunk_overlap=0, parse_engine="text_only")
    long_markdown = "\n\n".join(
        f"Section {i}: alpha calculus theorem proof with detailed derivation steps " * 6
        for i in range(12)
    )

    # Seed two identical KBs with custom published indexing_params.json:
    # one control KB (append directly) and one pruned KB (delete first, then append).
    for name in ("kb-control", "kb-pruned"):
        kb_dir = tmp_path / name
        _, v1 = _seed_kb(
            tmp_path,
            name,
            [
                _text_node(kb_dir, "keep.md", "n-keep", "alpha keep"),
                _text_node(kb_dir, "delete_me.md", "n-del", "beta delete"),
            ],
            {"keep.md": "alpha keep", "delete_me.md": "beta delete"},
        )
        write_params(v1, custom_params)

    # Change KB-level settings after build to confirm pruning reads the source version, not KB config.
    service = KnowledgeBaseConfigService(tmp_path / "kb_config.json")
    service.set_kb_config("kb-pruned", {"path": "kb-pruned", "rag_provider": "llamaindex"})
    override = IndexingParams(chunk_size=512, chunk_overlap=50, parse_engine="pymupdf4llm")
    service.update_preferences("kb-pruned", {"indexing_overrides": override.to_dict()})

    pipe = _pipeline(tmp_path)
    assert pipe._effective_params("kb-pruned") == override
    assert await pipe.remove_document("kb-pruned", "delete_me.md") is True
    pruned_dir = resolve_storage_dir_for_read(tmp_path / "kb-pruned", _SIG)
    assert pruned_dir is not None and pruned_dir.name == "version-2"
    assert read_published_params(pruned_dir) == custom_params

    # Append the same long Markdown file to both KBs and verify identical chunk counts.
    chunk_counts: dict[str, int] = {}
    for name in ("kb-control", "kb-pruned"):
        append_file = tmp_path / name / "raw" / "append.md"
        append_file.write_text(long_markdown, encoding="utf-8")
        assert await pipe.add_documents(name, [str(append_file)]) is True
        latest = resolve_storage_dir_for_read(tmp_path / name, _SIG)
        assert latest is not None
        assert read_published_params(latest) == custom_params
        loaded = vector_store.load_index(latest, embed_model=_DeterministicEmbed())
        chunk_counts[name] = sum(
            1
            for node in loaded.docstore.docs.values()
            if (node.metadata or {}).get("file_name") == "append.md"
        )

    assert chunk_counts["kb-pruned"] == chunk_counts["kb-control"]
    assert chunk_counts["kb-pruned"] >= 8

    # Legacy indexes without indexing_params.json keep their existing fallback (no file synthesized).
    legacy_dir = tmp_path / "kb-legacy"
    _seed_kb(
        tmp_path,
        "kb-legacy",
        [
            _text_node(legacy_dir, "keep.md", "n-keep", "alpha keep"),
            _text_node(legacy_dir, "drop.md", "n-drop", "beta drop"),
        ],
        {"keep.md": "alpha keep", "drop.md": "beta drop"},
    )
    assert await pipe.remove_document("kb-legacy", "drop.md") is True
    legacy_v2 = resolve_storage_dir_for_read(legacy_dir, _SIG)
    assert legacy_v2 is not None and legacy_v2.name == "version-2"
    assert not (legacy_v2 / PARAMS_FILENAME).exists()


@pytest.mark.parametrize("stage", ["load", "insert"])
def test_upload_and_delete_share_ownership_through_index_publication(
    monkeypatch, tmp_path, stage, offline_embeddings
):
    app, kb_dir = _seed_api_kb(
        monkeypatch,
        tmp_path,
        {
            "keep.md": ("n-keep", "alpha surviving theorem"),
            "drop.md": ("n-drop", "beta deleted postulate"),
        },
    )

    monkeypatch.setattr(knowledge_router, "_assert_provider_ready", lambda *_: None)
    conflicts = []
    url = "/api/knowledge-bases/kb/files/drop.md"

    def try_delete():
        with TestClient(app) as other:
            conflicts.append(other.delete(url).status_code)

    if stage == "load":
        from deeptutor.services.rag.pipelines.llamaindex.document_loader import (
            LlamaIndexDocumentLoader,
        )

        load = LlamaIndexDocumentLoader.load

        async def delete_during_load(self, *args, **kwargs):
            # The source is pinned, but insert_documents has not taken its worker guard yet.
            try_delete()
            return await load(self, *args, **kwargs)

        monkeypatch.setattr(LlamaIndexDocumentLoader, "load", delete_during_load)
    else:
        insert = storage_module.insert_documents

        def delete_during_insert(*args, **kwargs):
            try_delete()
            return insert(*args, **kwargs)

        monkeypatch.setattr(storage_module, "insert_documents", delete_during_insert)

    with TestClient(app) as client:
        response = client.post(
            "/api/knowledge-bases/kb/upload",
            files={"files": ("new.md", b"gamma new lemma", "text/markdown")},
        )
        assert response.status_code == 200, response.text
        assert conflicts == [409]
        assert (kb_dir / "raw/drop.md").is_file()
        retried = client.delete(url)
        assert retried.status_code == 200 and not retried.json()["was_indexed"]

    storage_module.clear_index_cache()
    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active is not None
    index = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert "n-drop" not in index.docstore.docs
    assert "n-keep" in index.docstore.docs
    assert any("new lemma" in node.get_content() for node in index.docstore.docs.values())
    profiles = [VECTOR_PROFILE] + ([HYBRID_PROFILE] if retrievers.bm25_available() else [])
    for profile in profiles:
        retriever = retrievers.build_retriever(
            index, active, top_k=5, config=RetrievalConfig(profile=profile)
        )
        assert all(
            "deleted postulate" not in hit.node.get_content()
            for hit in retriever.retrieve("beta deleted postulate")
        )


def test_delete_and_indexing_run_exclude_each_other_through_publication(monkeypatch, tmp_path):
    app, kb_dir = _seed_api_kb(
        monkeypatch,
        tmp_path,
        {"drop.md": ("drop", "beta deleted"), "keep.md": ("keep", "alpha kept")},
    )
    url = "/api/knowledge-bases/kb/files/drop.md"
    with TestClient(app) as client:
        # CLI uploads use IndexingRun without the HTTP worker lease.
        with IndexingRun(kb_dir, [], action="upload", provider="llamaindex") as run:
            assert client.delete(url).status_code == 409
            assert (kb_dir / "raw/drop.md").is_file()
            assert not (kb_dir / "version-2").exists()
            run.finish("completed", version="version-1")

        journal = kb_dir / ".indexing-run.json"
        previous = journal.read_bytes()
        publish = LlamaIndexPipeline._publish_pruned_version

        def check_publication(*args, **kwargs):
            with pytest.raises(IndexingBusyError), IndexingRun(kb_dir, [], action="upload"):
                pytest.fail("upload started while the deletion was publishing")
            return publish(*args, **kwargs)

        monkeypatch.setattr(LlamaIndexPipeline, "_publish_pruned_version", check_publication)
        response = client.delete(url)
        assert response.status_code == 200 and not response.json()["was_indexed"]
        assert not (kb_dir / "raw/drop.md").exists()
        assert journal.read_bytes() == previous
        with IndexingRun(kb_dir, [], action="upload") as retry:
            retry.finish("completed", version="version-2")


@pytest.mark.skipif(os.name == "nt", reason="POSIX permits literal backslashes in filenames")
@pytest.mark.parametrize(
    "case",
    ["nested", "literal", "absolute-lookalike", "cwd-relative", "parent-relative", "symlink"],
)
def test_delete_preserves_distinct_posix_paths(monkeypatch, tmp_path, case, offline_embeddings):
    base_dir = None
    if case in {"cwd-relative", "parent-relative"}:
        base_dir = Path("data/knowledge_bases")
        if case == "parent-relative":
            (tmp_path / "worker").mkdir()
            monkeypatch.chdir(tmp_path / "worker")
            base_dir = Path("..") / base_dir
        else:
            monkeypatch.chdir(tmp_path)
        drop, keep = "a.md", "data/knowledge_bases/kb/raw/a.md"
    elif case == "symlink":
        (tmp_path / "real").mkdir()
        base_dir = tmp_path / "link"
        base_dir.symlink_to(tmp_path / "real", target_is_directory=True)
        drop, keep = "drop.md", "keep.md"
    elif case == "absolute-lookalike":
        root = (tmp_path / "kbs/kb/raw").resolve()
        drop, keep = (root / "a.md").as_posix().lstrip("/"), "a.md"
    else:
        drop, keep = "a/b.md", r"a\b.md"
        if case == "literal":
            drop, keep = keep, drop
    app, kb_dir = _seed_api_kb(
        monkeypatch,
        tmp_path,
        {drop: ("drop", "beta deleted"), keep: ("keep", "alpha kept")},
        base_dir=base_dir,
        load_files=case in {"cwd-relative", "parent-relative"},
    )
    pages = [{"document_key": key, "page_index": 0} for key in (drop, keep)]
    (kb_dir / "version-1/source_pages.json").write_text(json.dumps({"pages": pages}))
    with TestClient(app) as client:
        result = client.delete(f"/api/knowledge-bases/kb/files/{quote(drop)}")
    assert result.status_code == 200 and not result.json()["was_indexed"]
    assert (kb_dir / "raw" / keep).is_file()
    assert not (kb_dir / "raw" / drop).exists()
    assert set(json.loads((kb_dir / "metadata.json").read_text())["file_hashes"]) == {keep}
    storage_module.clear_index_cache()
    active = resolve_storage_dir_for_read(kb_dir, _SIG)
    assert active is not None
    index = vector_store.load_index(active, embed_model=_DeterministicEmbed())
    assert set(index.docstore.docs) == {"keep"}
    assert index.vector_store.client.ntotal == 1
    assert json.loads((active / "source_pages.json").read_text())["pages"] == [pages[1]]
    if retrievers.bm25_available():
        assert retrievers.has_complete_bm25_sidecar(index, active)
        bm25 = retrievers.build_bm25_retriever(index, active, top_k=1)
        assert {row["node_id"] for row in bm25.corpus} == {"keep"}


@pytest.mark.asyncio
@pytest.mark.parametrize("symlink", [False, True])
async def test_delete_after_reopening_from_another_directory(
    monkeypatch, tmp_path, offline_embeddings, symlink
):
    monkeypatch.chdir(tmp_path)
    base = Path("data/knowledge_bases")
    if symlink:
        base = tmp_path / base
        base.parent.mkdir()
        (tmp_path / "storage").mkdir()
        base.symlink_to(tmp_path / "storage", target_is_directory=True)
    # A legacy node with a relative file_path must not block deletion of a different source.
    app, kb = _seed_api_kb(monkeypatch, tmp_path, {"other.md": ("other", "delta")}, base_dir=base)
    kb = kb.resolve()
    # The nested filename looks exactly like the loader's relative path to the root file.
    drop = "drop.md" if symlink else "data/knowledge_bases/kb/raw/a.md"
    keep = "a.md"
    raw = base / "kb/raw"
    (raw / drop).parent.mkdir(parents=True, exist_ok=True)
    (raw / drop).write_text("beta delete")
    (raw / keep).write_text("alpha keep")
    assert await _pipeline(base).add_documents("kb", [str(raw / keep), str(raw / drop)])

    monkeypatch.chdir(kb)
    storage_module.clear_index_cache()
    scoped = await _pipeline(kb.parent).search("beta", "kb", document_keys=[drop])
    assert scoped["content"] == "beta delete"
    from deeptutor.tools.builtin import _split_scoped_sources

    sources = scoped["sources"]
    assert _split_scoped_sources(sources, drop, str(kb / "raw" / drop)) == (sources, [])
    assert sources[0]["document_key"] == sources[0]["source"] == drop
    assert "page_index" not in sources[0]
    with TestClient(app) as client:
        result = client.delete(f"/api/knowledge-bases/kb/files/{drop}")
    assert result.status_code == 200 and not result.json()["was_indexed"]
    assert (kb / "raw" / keep).is_file() and not (kb / "raw" / drop).exists()
    storage_module.clear_index_cache()
    active = resolve_storage_dir_for_read(kb, _SIG)
    index = vector_store.load_index(active)
    nodes = {node.get_content(): node for node in index.docstore.docs.values()}
    assert set(nodes) == {"alpha keep", "delta"}
    assert nodes["alpha keep"].metadata["document_key"] == keep
    if retrievers.bm25_available():
        bm25 = retrievers.build_bm25_retriever(index, active, top_k=2)
        assert {row["node_id"] for row in bm25.corpus} == {node.node_id for node in nodes.values()}


@pytest.mark.parametrize(
    "drop,keep,paths",
    [
        (
            "library/kb/raw/a.md",
            "a.md",
            {"keep": "library/kb/raw/a.md", "drop": "library/kb/raw/library/kb/raw/a.md"},
        ),
        ("raw/a.md", "a.md", {"keep": "raw/a.md", "drop": "raw/raw/a.md"}),
        # Absolute root path mixed with a relative path from raw/sub or raw.
        ("a.md", "sub/a.md", {"keep": "a.md"}),
        ("a.md", "raw/a.md", {"keep": "raw/a.md"}),
    ],
)
def test_delete_refuses_ambiguous_legacy_paths_after_chdir(
    monkeypatch, tmp_path, drop, keep, paths
):
    base = tmp_path / "library"
    files = {keep: ("keep", "alpha keep"), drop: ("drop", "beta delete")}
    app, kb = _seed_api_kb(monkeypatch, tmp_path, files, base_dir=base, node_paths=paths)
    monkeypatch.chdir(kb if drop == "a.md" else base)
    with TestClient(app) as client:
        response = client.delete(f"/api/knowledge-bases/kb/files/{drop}")
    assert response.status_code == 500 and "re-index" in response.json()["detail"].lower()
    assert all((kb / "raw" / name).is_file() for name in files)
    assert set(json.loads((kb / "metadata.json").read_text())["file_hashes"]) == set(files)
    assert resolve_storage_dir_for_read(kb, _SIG) == kb / "version-1"

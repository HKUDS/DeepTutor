"""Regression tests for relocating KB documents and keeping index metadata in sync."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from llama_index.core import Document
from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.storage.docstore import SimpleDocumentStore
import pymupdf
import pytest

from deeptutor.knowledge.add_documents import (
    relocate_raw_document_metadata,
    remove_raw_document,
)
from deeptutor.multi_user import knowledge_access
import deeptutor.services.config as config_package
from deeptutor.services.config import loader as config_loader
from deeptutor.services.rag.pipelines.llamaindex import retrievers, storage
from deeptutor.services.rag.source_pages import SourceRef, resolve_source, source_digest
from deeptutor.services.rag.visual_assets import VisualAssetStore


class _FakeKBManager:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.config: dict[str, dict] = {"knowledge_bases": {}}

    def _load_config(self) -> dict:
        return self.config

    def list_knowledge_bases(self) -> list[str]:
        return sorted(self.config.get("knowledge_bases", {}).keys())

    def get_kb_entry(self, name: str) -> dict | None:
        return self.config.get("knowledge_bases", {}).get(name)

    def get_knowledge_base_path(self, name: str) -> Path:
        kb_dir = self.base_dir / name
        kb_dir.mkdir(parents=True, exist_ok=True)
        return kb_dir


def _load_knowledge_router(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    runtime_home = tmp_path / "runtime"
    settings_dir = runtime_home / "data" / "user" / "settings"
    settings_dir.mkdir(parents=True, exist_ok=True)
    (settings_dir / "main.yaml").write_text("system:\n  language: en\n", encoding="utf-8")
    monkeypatch.setenv("DEEPTUTOR_HOME", str(runtime_home))
    monkeypatch.setattr(config_package, "PROJECT_ROOT", runtime_home)
    monkeypatch.setattr(config_loader, "PROJECT_ROOT", runtime_home)
    from deeptutor.api.routers import knowledge as knowledge_router_module

    return knowledge_router_module


def _build_app(knowledge_router_module) -> FastAPI:
    app = FastAPI()
    app.include_router(knowledge_router_module.router, prefix="/api")
    return app


def _write_minimal_pdf(path: Path, text: str = "Sample PDF content") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()
    return source_digest(path)


def _persist_docstore(storage_dir: Path, documents: list[Document]) -> SimpleDocumentStore:
    nodes = SentenceSplitter().get_nodes_from_documents(documents)
    docstore = SimpleDocumentStore()
    docstore.add_documents(nodes)
    docstore.persist(str(storage_dir / "docstore.json"))
    return docstore


def _write_visual_manifest(kb_dir: Path, entries: dict[str, str]) -> None:
    store = VisualAssetStore(kb_dir)
    store.root.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "assets": {
            asset_id: {"asset_id": asset_id, "source_path": source_path, "mime_type": "image/png"}
            for asset_id, source_path in entries.items()
        },
    }
    store.manifest_path.write_text(json.dumps(payload), encoding="utf-8")


def _pdf_doc(
    raw_dir: Path, rel_path: str, digest: str, text: str = "Sample PDF content"
) -> Document:
    path = raw_dir / rel_path
    return Document(
        id_=f"pdf-{digest[:12]}-0",
        text=text,
        metadata={
            "file_name": path.name,
            "file_path": str(path),
            "document_key": rel_path,
            "source_digest": digest,
            "page_index": 0,
            "source_schema_version": 1,
        },
    )


@pytest.mark.parametrize("retry_write", [False, True])
def test_move_indexed_pdf_keeps_source_pages_and_resolve_source_working(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, retry_write: bool
) -> None:
    knowledge_router_module = _load_knowledge_router(tmp_path, monkeypatch)
    base_dir = tmp_path / "knowledge_bases"
    manager = _FakeKBManager(base_dir)
    manager.config["knowledge_bases"]["kb"] = {
        "path": "kb",
        "rag_provider": "llamaindex",
        "needs_reindex": False,
        "status": "ready",
    }

    kb_dir = base_dir / "kb"
    raw_dir = kb_dir / "raw"
    (raw_dir / "subfolder").mkdir(parents=True)
    pdf_path = raw_dir / "example.pdf"
    digest = _write_minimal_pdf(pdf_path)

    (kb_dir / "metadata.json").write_text(
        json.dumps({"file_hashes": {"example.pdf": digest}}, indent=2),
        encoding="utf-8",
    )
    _write_visual_manifest(kb_dir, {"asset_01": "example.pdf"})

    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True)
    (version_dir / "meta.json").write_text(
        json.dumps({"version": "version-1", "signature": "sig1", "state": "published"}),
        encoding="utf-8",
    )
    (version_dir / "source_pages.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "pages": [
                    {
                        "document_key": "example.pdf",
                        "file_name": "example.pdf",
                        "source_digest": digest,
                        "page_index": 0,
                        "source_schema_version": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _persist_docstore(version_dir, [_pdf_doc(raw_dir, "example.pdf", digest)])

    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", base_dir)
    monkeypatch.setattr(
        knowledge_access,
        "resolve_kb",
        lambda kb_ref, require_write=False: SimpleNamespace(base_dir=base_dir, name=kb_ref),
    )
    monkeypatch.setattr(knowledge_access, "_manager_for", lambda _base: manager)

    with TestClient(_build_app(knowledge_router_module), raise_server_exceptions=False) as client:
        if retry_write:
            import deeptutor.knowledge.add_documents as move_metadata

            original = move_metadata.atomic_write_json

            def interrupt(path, payload):
                if path.name == "source_pages.json":
                    raise OSError("Temporary disk write failure")
                return original(path, payload)

            with monkeypatch.context() as patch:
                patch.setattr(move_metadata, "atomic_write_json", interrupt)
                failed = client.post(
                    "/api/knowledge-bases/kb/files/move",
                    json={
                        "source": "example.pdf",
                        "dest_folder": "subfolder",
                    },
                )
                assert failed.status_code == 500
                assert (raw_dir / "subfolder/example.pdf").is_file()
        response = client.post(
            "/api/knowledge-bases/kb/files/move",
            json={"source": "example.pdf", "dest_folder": "subfolder"},
        )

    assert response.status_code == 200
    assert response.json()["path"] == "subfolder/example.pdf"

    pages = json.loads((version_dir / "source_pages.json").read_text(encoding="utf-8"))["pages"]
    ref = SourceRef(
        kb_ref="kb",
        document_key=pages[0]["document_key"],
        source_digest=pages[0]["source_digest"],
        page_index=pages[0]["page_index"],
    )
    moved_pdf = raw_dir / "subfolder" / "example.pdf"
    assert resolve_source(ref) == moved_pdf.resolve()
    assert pages[0]["document_key"] == "subfolder/example.pdf"

    file_hashes = json.loads((kb_dir / "metadata.json").read_text(encoding="utf-8"))["file_hashes"]
    assert file_hashes == {"subfolder/example.pdf": digest}

    manifest = json.loads((kb_dir / "visual_assets" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["assets"]["asset_01"]["source_path"] == "subfolder/example.pdf"

    docstore_json = json.loads((version_dir / "docstore.json").read_text(encoding="utf-8"))
    node_data = next(iter(docstore_json["docstore/data"].values()))["__data__"]
    assert node_data["metadata"]["document_key"] == "subfolder/example.pdf"
    assert node_data["metadata"]["file_path"] == str(moved_pdf.resolve())
    rel_info = next(iter(node_data["relationships"].values()))
    assert rel_info["metadata"]["document_key"] == "subfolder/example.pdf"
    assert rel_info["metadata"]["file_path"] == str(moved_pdf.resolve())
    ref_doc = next(iter(docstore_json["docstore/ref_doc_info"].values()))
    assert ref_doc["metadata"]["document_key"] == "subfolder/example.pdf"
    assert ref_doc["metadata"]["file_path"] == str(moved_pdf.resolve())

    removal = remove_raw_document(kb_dir, moved_pdf)
    assert removal.was_indexed is True
    assert removal.rel_path == "subfolder/example.pdf"


def test_move_folder_updates_pdf_and_plain_text_without_touching_sibling_prefix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    knowledge_router_module = _load_knowledge_router(tmp_path, monkeypatch)
    base_dir = tmp_path / "knowledge_bases"
    manager = _FakeKBManager(base_dir)
    manager.config["knowledge_bases"]["kb"] = {
        "path": "kb",
        "rag_provider": "llamaindex",
        "needs_reindex": False,
        "status": "ready",
    }

    kb_dir = base_dir / "kb"
    raw_dir = kb_dir / "raw"
    (raw_dir / "Archive").mkdir(parents=True)
    unit1_pdf = raw_dir / "Unit1" / "lecture.pdf"
    unit1_txt = raw_dir / "Unit1" / "notes.txt"
    sibling_pdf = raw_dir / "Unit10" / "other.pdf"
    digest_u1 = _write_minimal_pdf(unit1_pdf, "Unit 1 content")
    digest_u10 = _write_minimal_pdf(sibling_pdf, "Unit 10 content")
    unit1_txt.parent.mkdir(parents=True, exist_ok=True)
    unit1_txt.write_text("Plain text notes", encoding="utf-8")

    (kb_dir / "metadata.json").write_text(
        json.dumps(
            {
                "file_hashes": {
                    "Unit1/lecture.pdf": digest_u1,
                    "Unit1/notes.txt": "txt-hash",
                    "Unit10/other.pdf": digest_u10,
                }
            }
        ),
        encoding="utf-8",
    )
    _write_visual_manifest(
        kb_dir,
        {
            "asset_u1": "Unit1/lecture.pdf",
            "asset_u10": "Unit10/other.pdf",
        },
    )

    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True)
    (version_dir / "meta.json").write_text(
        json.dumps({"version": "version-1", "signature": "sig1", "state": "published"}),
        encoding="utf-8",
    )
    (version_dir / "source_pages.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "pages": [
                    {
                        "document_key": "Unit1/lecture.pdf",
                        "source_digest": digest_u1,
                        "page_index": 0,
                    },
                    {
                        "document_key": "Unit10/other.pdf",
                        "source_digest": digest_u10,
                        "page_index": 0,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    txt_doc = Document(
        id_="txt-1",
        text="Plain text notes",
        metadata={"file_name": "notes.txt", "file_path": str(unit1_txt)},
    )
    _persist_docstore(
        version_dir,
        [
            _pdf_doc(raw_dir, "Unit1/lecture.pdf", digest_u1, "Unit 1"),
            txt_doc,
            _pdf_doc(raw_dir, "Unit10/other.pdf", digest_u10, "Unit 10"),
        ],
    )

    monkeypatch.setattr(knowledge_router_module, "get_kb_manager", lambda: manager)
    monkeypatch.setattr(knowledge_router_module, "_kb_base_dir", base_dir)

    with TestClient(_build_app(knowledge_router_module)) as client:
        response = client.post(
            "/api/knowledge-bases/kb/files/move",
            json={"source": "Unit1", "dest_folder": "Archive"},
        )

    assert response.status_code == 200
    assert response.json()["path"] == "Archive/Unit1"

    hashes = json.loads((kb_dir / "metadata.json").read_text(encoding="utf-8"))["file_hashes"]
    assert hashes == {
        "Archive/Unit1/lecture.pdf": digest_u1,
        "Archive/Unit1/notes.txt": "txt-hash",
        "Unit10/other.pdf": digest_u10,
    }

    pages = json.loads((version_dir / "source_pages.json").read_text(encoding="utf-8"))["pages"]
    assert [p["document_key"] for p in pages] == ["Archive/Unit1/lecture.pdf", "Unit10/other.pdf"]

    manifest = json.loads((kb_dir / "visual_assets" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["assets"]["asset_u1"]["source_path"] == "Archive/Unit1/lecture.pdf"
    assert manifest["assets"]["asset_u10"]["source_path"] == "Unit10/other.pdf"

    reloaded = SimpleDocumentStore.from_persist_path(str(version_dir / "docstore.json"))
    all_nodes = list(reloaded.docs.values())
    assert retrievers._scope_matcher(("Archive/Unit1/lecture.pdf",), raw_dir)(all_nodes[0])
    assert retrievers._scope_matcher(("Archive/Unit1/notes.txt",), raw_dir)(all_nodes[1])
    assert retrievers._scope_matcher(("Unit10/other.pdf",), raw_dir)(all_nodes[2])
    assert not retrievers._scope_matcher(("Unit1/lecture.pdf",), raw_dir)(all_nodes[0])
    assert not retrievers._scope_matcher(("Unit1/notes.txt",), raw_dir)(all_nodes[1])


def test_move_updates_scoped_retrieval_matcher_and_clears_index_cache(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    raw_dir = kb_dir / "raw"
    pdf_path = raw_dir / "example.pdf"
    digest = _write_minimal_pdf(pdf_path)

    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True)
    (version_dir / "meta.json").write_text(
        json.dumps({"version": "version-1", "signature": "sig1", "state": "published"}),
        encoding="utf-8",
    )
    _persist_docstore(version_dir, [_pdf_doc(raw_dir, "example.pdf", digest)])

    storage.clear_index_cache()
    with storage._INDEX_CACHE_LOCK:
        storage._INDEX_CACHE[(str(version_dir.resolve()), (1, 2))] = storage._CachedIndex(
            index=object(), last_used=0.0
        )

    moved_pdf = raw_dir / "subfolder" / "example.pdf"
    moved_pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.rename(moved_pdf)
    relocate_raw_document_metadata(kb_dir, "example.pdf", "subfolder/example.pdf")

    with storage._INDEX_CACHE_LOCK:
        assert len(storage._INDEX_CACHE) == 0

    reloaded = SimpleDocumentStore.from_persist_path(str(version_dir / "docstore.json"))
    node = next(iter(reloaded.docs.values()))
    assert retrievers._scope_matcher(("subfolder/example.pdf",), raw_dir)(node) is True
    assert retrievers._scope_matcher(("example.pdf",), raw_dir)(node) is False


def test_move_updates_bm25_sidecar_snapshot_and_mmap_corpus(tmp_path: Path) -> None:
    pytest.importorskip("bm25s")
    pytest.importorskip("llama_index.retrievers.bm25")
    from llama_index.retrievers.bm25 import BM25Retriever

    kb_dir = tmp_path / "kb"
    raw_dir = kb_dir / "raw"
    pdf_path = raw_dir / "讲义.pdf"
    digest = _write_minimal_pdf(pdf_path, "Eigenvalues and eigenvectors theorem")

    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True)
    (version_dir / "meta.json").write_text(
        json.dumps({"version": "version-1", "signature": "sig1", "state": "published"}),
        encoding="utf-8",
    )
    docstore = _persist_docstore(
        version_dir,
        [_pdf_doc(raw_dir, "讲义.pdf", digest, "Eigenvalues and eigenvectors theorem")],
    )
    fake_index = SimpleNamespace(docstore=docstore)
    assert retrievers.persist_bm25_retriever(fake_index, version_dir, top_k=4) is True
    persist_dir = version_dir / retrievers.BM25_PERSIST_DIRNAME
    retrievers.record_bm25_snapshot(version_dir, persist_dir)

    moved_pdf = raw_dir / "数学" / "讲义.pdf"
    moved_pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.rename(moved_pdf)
    relocate_raw_document_metadata(kb_dir, "讲义.pdf", "数学/讲义.pdf")

    updated_docstore = SimpleDocumentStore.from_persist_path(str(version_dir / "docstore.json"))
    updated_index = SimpleNamespace(docstore=updated_docstore)
    assert retrievers.has_complete_bm25_sidecar(updated_index, version_dir) is True

    bm25 = BM25Retriever.from_persist_dir(str(persist_dir), mmap=True)
    hits = bm25.retrieve("Eigenvalues")
    assert len(hits) == 1
    assert hits[0].node.metadata["document_key"] == "数学/讲义.pdf"
    assert hits[0].node.metadata["file_path"] == str(moved_pdf.resolve())

    # Also verify legacy sidecars without snapshot.json stay byte-consistent.
    (persist_dir / "snapshot.json").unlink()
    assert retrievers.has_complete_bm25_sidecar(updated_index, version_dir) is True


def test_move_drops_corrupt_bm25_sidecar_instead_of_failing(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    raw_dir = kb_dir / "raw"
    pdf_path = raw_dir / "example.pdf"
    digest = _write_minimal_pdf(pdf_path)

    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True)
    (version_dir / "meta.json").write_text(
        json.dumps({"version": "version-1", "signature": "sig1", "state": "published"}),
        encoding="utf-8",
    )
    _persist_docstore(version_dir, [_pdf_doc(raw_dir, "example.pdf", digest)])
    persist_dir = version_dir / retrievers.BM25_PERSIST_DIRNAME
    persist_dir.mkdir(parents=True)
    (persist_dir / "corpus.jsonl").write_text("{not valid json\n", encoding="utf-8")

    moved_pdf = raw_dir / "subfolder" / "example.pdf"
    moved_pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.rename(moved_pdf)

    relocate_raw_document_metadata(kb_dir, "example.pdf", "subfolder/example.pdf")

    assert not persist_dir.exists()
    reloaded = SimpleDocumentStore.from_persist_path(str(version_dir / "docstore.json"))
    node = next(iter(reloaded.docs.values()))
    assert node.metadata["document_key"] == "subfolder/example.pdf"


def test_move_updates_multiple_versions_and_legacy_storage(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    raw_dir = kb_dir / "raw"
    pdf_path = raw_dir / "example.pdf"
    digest = _write_minimal_pdf(pdf_path)

    storage_dirs = [
        kb_dir / "version-1",
        kb_dir / "version-2",
        kb_dir / "llamaindex_storage",
    ]
    for sdir in storage_dirs:
        sdir.mkdir(parents=True)
        if sdir.name.startswith("version-"):
            (sdir / "meta.json").write_text(
                json.dumps({"version": sdir.name, "signature": "sig", "state": "published"}),
                encoding="utf-8",
            )
        (sdir / "source_pages.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "pages": [
                        {
                            "document_key": "example.pdf",
                            "source_digest": digest,
                            "page_index": 0,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        _persist_docstore(sdir, [_pdf_doc(raw_dir, "example.pdf", digest)])

    moved_pdf = raw_dir / "sub" / "example.pdf"
    moved_pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.rename(moved_pdf)
    relocate_raw_document_metadata(kb_dir, "example.pdf", "sub/example.pdf")

    for sdir in storage_dirs:
        pages = json.loads((sdir / "source_pages.json").read_text(encoding="utf-8"))["pages"]
        assert pages[0]["document_key"] == "sub/example.pdf"
        reloaded = SimpleDocumentStore.from_persist_path(str(sdir / "docstore.json"))
        node = next(iter(reloaded.docs.values()))
        assert node.metadata["document_key"] == "sub/example.pdf"


def test_retry_repairs_bm25_offsets_after_corpus_was_written(tmp_path, monkeypatch):
    from deeptutor.knowledge import add_documents as docs

    persist = tmp_path / "bm25"
    persist.mkdir()
    corpus = persist / "corpus.jsonl"
    corpus.write_text('{"document_key":"a.pdf"}\n{"document_key":"b.pdf"}\n')
    offsets = persist / "corpus.mmindex.json"
    offsets.write_text("[0,25]")
    write = docs.atomic_write_text

    def interrupt(path, text):
        if path == offsets:
            raise OSError("temporary write failure")
        write(path, text)

    with monkeypatch.context() as patch:
        patch.setattr(docs, "atomic_write_text", interrupt)
        with pytest.raises(OSError):
            docs._relocate_bm25_sidecar(tmp_path, persist, tmp_path, "a.pdf", "long/folder/a.pdf")
    docs._relocate_bm25_sidecar(tmp_path, persist, tmp_path, "a.pdf", "long/folder/a.pdf")
    assert json.loads(offsets.read_text()) == [
        0,
        len(corpus.read_bytes().splitlines(keepends=True)[0]),
    ]

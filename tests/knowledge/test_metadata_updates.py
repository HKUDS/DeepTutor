"""Metadata writers beyond source registration and per-file indexing."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading

import pytest

from deeptutor.knowledge import manager as manager_module
from deeptutor.knowledge.add_documents import remove_raw_document
from deeptutor.knowledge.initializer import KnowledgeBaseInitializer
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.metadata_lock import edit_metadata, metadata_update


@pytest.fixture
def manager(tmp_path: Path) -> KnowledgeBaseManager:
    base = tmp_path / "kbs"
    entries = {name: {"path": name, "rag_provider": "llamaindex"} for name in ("kb", "other")}
    for name in entries:
        (base / name / "raw").mkdir(parents=True)
    (base / "kb_config.json").write_text(json.dumps({"knowledge_bases": entries}), encoding="utf-8")
    return KnowledgeBaseManager(base_dir=str(base))


@pytest.fixture
def lock_requested(manager, monkeypatch):
    kb_dir = manager.base_dir / "kb"
    requested = threading.Event()

    def observe_lock(directory):
        if directory == kb_dir:
            requested.set()
        return metadata_update(directory)

    monkeypatch.setattr(manager_module, "metadata_update", observe_lock)
    return requested


def test_waiting_for_metadata_leaves_other_kbs_writable(manager, lock_requested, tmp_path):
    with ThreadPoolExecutor(max_workers=2) as pool:
        with metadata_update(manager.base_dir / "kb"):
            link = pool.submit(manager.record_linked_folder, "kb", tmp_path, 0)
            assert lock_requested.wait(5)
            other = pool.submit(manager.add_github_source, "other", "owner/repo")
            assert other.result(timeout=5)["repo"] == "owner/repo"
            assert not link.done()
        assert link.result(timeout=5)["path"] == str(tmp_path)


def test_writer_does_not_recreate_a_kb_deleted_while_waiting(manager, lock_requested):
    kb_dir = manager.base_dir / "kb"
    with ThreadPoolExecutor(max_workers=1) as pool:
        with metadata_update(kb_dir):
            add = pool.submit(manager.add_github_source, "kb", "owner/repo")
            assert lock_requested.wait(5)
            assert manager.delete_knowledge_base("kb", confirm=True)
        with pytest.raises(ValueError, match="not found"):
            add.result(timeout=5)
    assert not kb_dir.exists()


def test_creation_preserves_metadata_saved_after_catalog_claim(manager):
    source = manager.add_github_source("kb", "owner/repo")
    initializer = KnowledgeBaseInitializer("kb", base_dir=str(manager.base_dir))
    initializer.create_directory_structure()
    path = initializer.kb_dir / "metadata.json"
    data = json.loads(path.read_bytes())
    assert data["github_sources"] == [source]
    assert data["name"] == "kb"
    data["description"] = "Existing description"
    data["needs_reindex"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    initializer.create_directory_structure()
    assert json.loads(path.read_bytes()) == data


@pytest.mark.parametrize("original", [b'{"broken":', b"[]", b"null", b"\xff"])
def test_unreadable_metadata_is_never_treated_as_an_empty_registration(manager, original):
    initializer = KnowledgeBaseInitializer("kb", base_dir=str(manager.base_dir))
    path = initializer.kb_dir / "metadata.json"
    path.write_bytes(original)
    doc = initializer.raw_dir / "doc.md"
    doc.write_text("original", encoding="utf-8")

    for update in (
        initializer.create_directory_structure,
        lambda: initializer._update_metadata_with_provider("llamaindex"),
        lambda: manager.unlink_folder("kb", "missing"),
        lambda: manager.update_folder_sync_state("kb", "missing", []),
        lambda: manager.remove_web_source("kb", "missing"),
        lambda: manager.update_github_source_state("kb", "missing", last_synced_sha="sha"),
        lambda: manager.update_zotero_source_state("kb", "missing", files_synced=1),
        lambda: remove_raw_document(initializer.kb_dir, doc),
    ):
        with pytest.raises(ValueError):
            update()
        assert path.read_bytes() == original
    assert doc.read_text(encoding="utf-8") == "original"


def test_missing_entries_and_failed_serialization_do_not_publish(manager):
    kb_dir = manager.base_dir / "kb"
    path = kb_dir / "metadata.json"
    assert not manager.remove_web_source("kb", "missing")
    manager.update_folder_sync_state("kb", "missing", [])
    assert not path.exists()

    source = manager.add_web_source("kb", "https://example.invalid")
    original = path.read_bytes()
    with pytest.raises(TypeError):
        manager.update_web_source_state("kb", source["id"], page_hashes=object())
    assert path.read_bytes() == original
    with metadata_update(kb_dir), edit_metadata(kb_dir) as (metadata, save):
        metadata["file_hashes"] = {"doc.md": "hash"}
        save()
    assert manager.get_web_sources("kb") == [source]
    assert json.loads(path.read_bytes())["file_hashes"] == {"doc.md": "hash"}

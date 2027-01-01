"""Archiving notebook pages (#2962): subtree cascade, restore, pin clearing."""

from pathlib import Path

from deeptutor.co_writer.storage import CoWriterStorage


class _StubPathService:
    def __init__(self, root: Path):
        self.root = root

    def get_co_writer_docs_dir(self) -> Path:
        return self.root / "documents"

    def get_co_writer_doc_root(self, doc_id: str) -> Path:
        return self.get_co_writer_docs_dir() / f"doc_{doc_id}"

    def get_co_writer_doc_manifest(self, doc_id: str) -> Path:
        return self.get_co_writer_doc_root(doc_id) / "manifest.json"


def _tree(storage):
    root = storage.create_document(title="Root", content="root")
    child = storage.create_document(title="Child", content="child", parent_id=root.id)
    leaf = storage.create_document(title="Leaf", content="leaf", parent_id=child.id)
    other = storage.create_document(title="Other", content="other")
    return root, child, leaf, other


def test_archive_cascades_to_subtree_and_clears_pin(tmp_path):
    storage = CoWriterStorage(path_service=_StubPathService(tmp_path))
    root, child, leaf, other = _tree(storage)
    storage.update_document(root.id, pinned=True)

    archived = storage.update_document(root.id, archived=True)

    assert archived is not None and archived.archived is True
    assert archived.pinned is False
    summaries = {s.id: s for s in storage.list_documents()}
    assert summaries[root.id].archived is True
    assert summaries[child.id].archived is True
    assert summaries[leaf.id].archived is True
    assert summaries[other.id].archived is False
    # Content and hierarchy survive archiving.
    assert storage.load_document(leaf.id).parent_id == child.id


def test_restore_cascades_back(tmp_path):
    storage = CoWriterStorage(path_service=_StubPathService(tmp_path))
    root, child, leaf, _other = _tree(storage)
    storage.update_document(root.id, archived=True)

    restored = storage.update_document(root.id, archived=False)

    assert restored is not None and restored.archived is False
    summaries = {s.id: s for s in storage.list_documents()}
    assert not any(s.archived for s in summaries.values())


def test_new_page_under_archived_parent_starts_archived(tmp_path):
    storage = CoWriterStorage(path_service=_StubPathService(tmp_path))
    root, _child, _leaf, _other = _tree(storage)
    storage.update_document(root.id, archived=True)

    created = storage.create_document(title="New", content="", parent_id=root.id)

    assert created.archived is True


def test_legacy_manifest_without_archived_field_loads_unarchived(tmp_path):
    storage = CoWriterStorage(path_service=_StubPathService(tmp_path))
    doc = storage.create_document(title="Old", content="body")
    manifest = storage.manifest_path(doc.id)
    import json

    data = json.loads(manifest.read_text(encoding="utf-8"))
    data.pop("archived", None)
    manifest.write_text(json.dumps(data), encoding="utf-8")

    loaded = storage.load_document(doc.id)
    assert loaded is not None and loaded.archived is False

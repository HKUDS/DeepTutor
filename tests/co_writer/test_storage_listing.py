"""Listing Co-Writer documents when the docs root holds stray folders."""

from __future__ import annotations

from deeptutor.co_writer.storage import CoWriterStorage
from deeptutor.services.path_service import PathService


def test_list_documents_skips_stray_doc_folders(tmp_path) -> None:
    # A manual backup or sync artifact named doc_backup used to make
    # list_documents raise ValueError, hiding every real document.
    storage = CoWriterStorage(path_service=PathService(workspace_root=tmp_path))
    document = storage.create_document(title="Real doc", content="hello")

    docs_root = storage.docs_root()
    (docs_root / "doc_backup").mkdir()
    (docs_root / "doc_123").mkdir()  # suffix too short to be an id
    (docs_root / "doc_ZZZZZZZZ").mkdir()  # suffix is not hex
    (docs_root / "doc_abcdef12").mkdir()  # valid id shape, no manifest

    assert set(storage.list_doc_ids()) == {document.id, "abcdef12"}
    summaries = storage.list_documents()
    assert [summary.id for summary in summaries] == [document.id]
    assert summaries[0].title == "Real doc"

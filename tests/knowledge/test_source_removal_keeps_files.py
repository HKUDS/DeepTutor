"""Removing a KB source forgets the source and leaves what it imported."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deeptutor.knowledge.manager import KnowledgeBaseManager


@pytest.mark.parametrize("kind", ["github", "web", "zotero"])
def test_removing_a_source_keeps_imported_files_and_metadata(tmp_path: Path, kind: str) -> None:
    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    kb_dir = manager.base_dir / "kb"
    (kb_dir / "raw").mkdir(parents=True)
    manager.register_knowledge_base("kb")
    imported = kb_dir / "raw" / "imported.md"
    imported.write_text("already imported", encoding="utf-8")
    metadata_file = kb_dir / "metadata.json"
    metadata_file.write_text(json.dumps({"file_hashes": {"imported.md": "hash"}}), encoding="utf-8")

    if kind == "github":
        source = manager.add_github_source("kb", "owner/repo")
        removed = manager.remove_github_source("kb", source["id"])
    elif kind == "web":
        source = manager.add_web_source("kb", "https://example.invalid/docs/")
        removed = manager.remove_web_source("kb", source["id"])
    else:
        source = manager.add_zotero_source("kb", library_type="user", library_id="12345")
        removed = manager.remove_zotero_source("kb", source["id"])

    assert removed is True
    assert imported.read_text(encoding="utf-8") == "already imported"
    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    assert metadata[f"{kind}_sources"] == []
    assert metadata["file_hashes"] == {"imported.md": "hash"}

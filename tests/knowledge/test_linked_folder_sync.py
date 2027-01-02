"""Persistence of linked-folder sync state (``metadata.json``).

``update_folder_sync_state()`` used to mutate the loaded metadata dict and
return without writing it back, so ``last_sync``/``synced_files`` silently
vanished while the API layer logged success. These tests pin the write-back.
The atomicity contract of the shared writer lives in
``tests/services/test_file_io.py``.
"""

from __future__ import annotations

import errno
import json
import logging
import os
from pathlib import Path

import pytest

from deeptutor.api.routers.knowledge import LinkedFolderInfo
from deeptutor.knowledge import manager as manager_module
from deeptutor.knowledge.linked_folders import LinkedFolderUnavailableError
from deeptutor.knowledge.manager import KnowledgeBaseManager


def _manager_with_linked_folder(tmp_path: Path) -> tuple[KnowledgeBaseManager, Path, str, Path]:
    """A registered KB with one linked folder containing one markdown file."""
    manager = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))

    kb_dir = manager.base_dir / "kb"
    kb_dir.mkdir()
    manager.register_knowledge_base("kb")

    source = tmp_path / "notes"
    source.mkdir()
    doc = source / "note.md"
    doc.write_text("hello", encoding="utf-8")

    folder_info = manager.link_folder("kb", str(source))
    assert folder_info["last_sync"] is None
    return manager, kb_dir / "metadata.json", folder_info["id"], doc


def test_update_folder_sync_state_persists_to_disk(tmp_path: Path) -> None:
    manager, metadata_file, folder_id, doc = _manager_with_linked_folder(tmp_path)

    manager.update_folder_sync_state("kb", folder_id, [str(doc)])

    on_disk = json.loads(metadata_file.read_text(encoding="utf-8"))
    folder = on_disk["linked_folders"][0]
    assert "last_sync" in folder
    assert str(doc) in folder["synced_files"]
    assert folder["file_count"] == 1

    # A fresh manager (new process in real life) must see the sync state too.
    reloaded = KnowledgeBaseManager(base_dir=str(manager.base_dir))
    folder = reloaded.get_linked_folders("kb")[0]
    assert "last_sync" in folder
    assert str(doc) in folder["synced_files"]

    info = LinkedFolderInfo(**folder)
    assert info.last_sync == folder["last_sync"]


def test_update_folder_sync_state_unknown_folder_writes_nothing(tmp_path: Path) -> None:
    manager, metadata_file, _folder_id, doc = _manager_with_linked_folder(tmp_path)
    before = metadata_file.read_bytes()

    manager.update_folder_sync_state("kb", "no-such-id", [str(doc)])

    assert metadata_file.read_bytes() == before


def test_sync_snapshot_preserves_change_made_during_indexing(tmp_path: Path) -> None:
    manager, _metadata_file, folder_id, doc = _manager_with_linked_folder(tmp_path)
    staged_mtime = "2026-09-01T10:00:00"
    manager.update_folder_sync_state("kb", folder_id, [str(doc)], {str(doc): staged_mtime})

    changes = manager.detect_folder_changes("kb", folder_id)
    assert changes["modified_files"] == [str(doc)]


def test_empty_successful_sync_records_last_sync_without_changing_file_state(
    tmp_path: Path,
) -> None:
    manager, metadata_file, folder_id, doc = _manager_with_linked_folder(tmp_path)
    manager.update_folder_sync_state("kb", folder_id, [str(doc)])
    before = json.loads(metadata_file.read_text(encoding="utf-8"))["linked_folders"][0]

    manager.update_folder_sync_state("kb", folder_id, [])

    after = json.loads(metadata_file.read_text(encoding="utf-8"))["linked_folders"][0]
    assert after["last_sync"]
    assert after["last_sync"] >= before["last_sync"]
    assert after["synced_files"] == before["synced_files"]


def test_update_folder_sync_state_mtime_failure_is_visible_not_fake_synced(
    tmp_path: Path,
    caplog,
    monkeypatch,
) -> None:
    """A per-file mtime recording failure must surface, not vanish.

    ``update_folder_sync_state()`` used to swallow stat/fromtimestamp errors
    with ``except Exception: pass``. The sync then reported success while the
    file's state was never recorded, hiding the degradation. The failure must
    be logged and the file must stay un-recorded so the next scan re-syncs it.
    """
    manager, metadata_file, folder_id, doc = _manager_with_linked_folder(tmp_path)

    flavour = type(Path())  # PosixPath on POSIX, WindowsPath on Windows

    class _VanishedMidStatPath(flavour):
        """exists() wins the race, stat() loses it (source vanished mid-sync)."""

        def exists(self, **kwargs):
            return True

        def stat(self, **kwargs):
            raise OSError("source vanished before stat")

    monkeypatch.setattr(manager_module, "Path", _VanishedMidStatPath)

    with caplog.at_level(logging.WARNING, logger="deeptutor.knowledge.manager"):
        manager.update_folder_sync_state("kb", folder_id, [str(doc)])

    # Visibility: the swallowed failure is now a logged warning naming the file.
    warnings_for_doc = [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and str(doc) in record.getMessage()
    ]
    assert warnings_for_doc, f"expected a logged warning mentioning {doc}, got none"

    # Fallback semantics: the file is not marked synced, so the next scan
    # re-detects it instead of trusting a fabricated "already synced" state.
    on_disk = json.loads(metadata_file.read_text(encoding="utf-8"))
    folder = on_disk["linked_folders"][0]
    assert folder["last_sync"]
    assert str(doc) not in folder["synced_files"]
    assert folder["file_count"] == 0
    assert manager.detect_folder_changes("kb", folder_id)["new_files"] == [str(doc)]


def test_unlink_removes_only_the_source_registration(tmp_path: Path) -> None:
    manager, _metadata_file, folder_id, _doc = _manager_with_linked_folder(tmp_path)
    kb_dir = manager.base_dir / "kb"
    raw_file = kb_dir / "raw" / "note.md"
    index_marker = kb_dir / "version-1" / "index.marker"
    raw_file.parent.mkdir(parents=True)
    index_marker.parent.mkdir(parents=True)
    raw_file.write_text("imported", encoding="utf-8")
    index_marker.write_text("index", encoding="utf-8")

    assert manager.unlink_folder("kb", folder_id) is True

    assert manager.get_linked_folders("kb") == []
    assert raw_file.read_text(encoding="utf-8") == "imported"
    assert index_marker.read_text(encoding="utf-8") == "index"


def _deny_listing(monkeypatch: pytest.MonkeyPatch, denied: Path) -> None:
    """Refuse to list ``denied`` the way macOS privacy controls do.

    ``stat`` still succeeds, so ``exists()``/``is_dir()`` see a normal folder.
    """
    real_scandir = os.scandir
    denied_path = str(denied.resolve())

    def scandir(path="."):
        if os.fspath(path) == denied_path:
            raise PermissionError(errno.EPERM, "Operation not permitted", denied_path)
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)


def test_empty_folder_links_and_reports_no_changes(tmp_path: Path) -> None:
    manager, _metadata_file, _folder_id, _doc = _manager_with_linked_folder(tmp_path)
    empty = tmp_path / "empty"
    empty.mkdir()

    folder = manager.link_folder("kb", str(empty))

    assert folder["file_count"] == 0
    assert manager.detect_folder_changes("kb", folder["id"])["has_changes"] is False


def test_link_refuses_unreadable_folder_and_records_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, metadata_file, _folder_id, _doc = _manager_with_linked_folder(tmp_path)
    denied = tmp_path / "denied"
    denied.mkdir()
    before = metadata_file.read_bytes()
    _deny_listing(monkeypatch, denied)

    with pytest.raises(LinkedFolderUnavailableError, match="permission") as excinfo:
        manager.link_folder("kb", str(denied))

    assert str(denied.resolve()) in str(excinfo.value)
    assert metadata_file.read_bytes() == before


@pytest.mark.parametrize("denied_name", [".", "private"])
def test_scan_reports_unreadable_folder_instead_of_no_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, denied_name: str
) -> None:
    manager, metadata_file, folder_id, doc = _manager_with_linked_folder(tmp_path)
    denied = doc.parent / denied_name
    denied.mkdir(exist_ok=True)
    manager.update_folder_sync_state("kb", folder_id, [str(doc)])
    before = metadata_file.read_bytes()
    _deny_listing(monkeypatch, denied)

    with pytest.raises(LinkedFolderUnavailableError) as excinfo:
        manager.detect_folder_changes("kb", folder_id)

    assert str(denied.resolve()) in str(excinfo.value)
    assert metadata_file.read_bytes() == before


def test_scan_skips_unreadable_hidden_system_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A volume root holds folders like ``.Trashes`` nobody can list."""
    manager, _metadata_file, folder_id, doc = _manager_with_linked_folder(tmp_path)
    hidden = doc.parent / ".Trashes"
    hidden.mkdir()
    _deny_listing(monkeypatch, hidden)

    with caplog.at_level(logging.WARNING, logger="deeptutor.knowledge.linked_folders"):
        changes = manager.detect_folder_changes("kb", folder_id)

    assert changes["new_files"] == [str(doc)]
    assert ".Trashes" in caplog.text


def test_scan_reports_folder_removed_after_linking(tmp_path: Path) -> None:
    manager, _metadata_file, folder_id, doc = _manager_with_linked_folder(tmp_path)
    doc.unlink()
    doc.parent.rmdir()

    with pytest.raises(LinkedFolderUnavailableError, match="does not exist"):
        manager.detect_folder_changes("kb", folder_id)


def test_scan_recurses_and_ignores_broken_links_and_unsupported_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "deeptutor.services.parsing.service.load_document_parsing_settings",
        lambda: {"engine": "text_only"},
    )
    manager, _metadata_file, folder_id, doc = _manager_with_linked_folder(tmp_path)
    nested = doc.parent / "sub" / "deep.MD"
    nested.parent.mkdir()
    nested.write_text("deep", encoding="utf-8")
    (doc.parent / "program.exe").write_bytes(b"\x00")
    try:
        (doc.parent / "gone.md").symlink_to(tmp_path / "missing.md")
    except OSError:
        pass  # Windows without the symlink privilege

    assert manager.detect_folder_changes("kb", folder_id)["new_files"] == sorted(
        [str(doc), str(nested)]
    )


def test_link_and_rescan_follow_the_published_parser_over_the_global_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.rag.pipelines.llamaindex import indexing_params

    monkeypatch.setattr(
        "deeptutor.services.parsing.service.load_document_parsing_settings",
        lambda: {"engine": "tika"},
    )
    manager, _, folder_id, doc = _manager_with_linked_folder(tmp_path)
    unknown = doc.parent / "scan.vendor-format"
    unknown.write_bytes(b"\x00")
    assert manager.detect_folder_changes("kb", folder_id)["new_files"] == sorted(
        [str(doc), str(unknown)]
    )

    published = tmp_path / "published"
    published.mkdir()
    indexing_params.write_params(published, indexing_params.IndexingParams(512, 50, "text_only"))
    monkeypatch.setattr(indexing_params, "_active_published_storage", lambda *_args: published)
    assert manager.detect_folder_changes("kb", folder_id)["new_files"] == [str(doc)]
    manager.unlink_folder("kb", folder_id)
    assert manager.link_folder("kb", str(doc.parent))["file_count"] == 1


def test_restored_file_with_older_mtime_needs_sync(tmp_path: Path) -> None:
    manager, _, folder_id, doc = _manager_with_linked_folder(tmp_path)
    manager.update_folder_sync_state("kb", folder_id, [str(doc)])
    older = doc.stat().st_mtime - 86400
    doc.write_text("restored from backup", encoding="utf-8")
    os.utime(doc, (older, older))

    reloaded = KnowledgeBaseManager(base_dir=str(manager.base_dir))
    changes = reloaded.detect_folder_changes("kb", folder_id)
    assert changes["modified_files"] == [str(doc)]
    assert changes["new_files"] == []

    reloaded.update_folder_sync_state("kb", folder_id, [str(doc)])
    assert not reloaded.detect_folder_changes("kb", folder_id)["has_changes"]

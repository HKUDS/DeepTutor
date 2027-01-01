"""Batch metadata persistence and O(1) historical dedup for ``DocumentAdder``."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import json
from pathlib import Path
import threading
from typing import Any

import pytest

from deeptutor.knowledge import add_documents as add_module
from deeptutor.knowledge.add_documents import (
    DocumentAdder,
    remove_raw_document,
)
from deeptutor.knowledge.staging import content_hash
from deeptutor.services.rag.pipelines.lightrag.pipeline import BatchOutcome, LightRagBatchError


def _write_ready_version(kb_dir: Path, provider: str) -> None:
    version_dir = kb_dir / "version-1"
    version_dir.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {"provider": provider, "signature": provider, "version": "version-1"}
    if provider == "lightrag":
        (version_dir / "kv_store_doc_status.json").write_text(
            json.dumps({"doc": {"status": "processed", "chunks_list": ["chunk"]}}),
            encoding="utf-8",
        )
        meta.update(
            {
                "lightrag_adapter_schema": 2,
                "parser_bridge_schema": 1,
                "state": "published",
            }
        )
    else:
        (version_dir / "docstore.json").write_text("{}", encoding="utf-8")
        (version_dir / "index_store.json").write_text("{}", encoding="utf-8")
    (version_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _make_adder(
    tmp_path: Path,
    names: list[str],
    *,
    provider: str = "llamaindex",
) -> tuple[DocumentAdder, list[Path]]:
    kb_dir = tmp_path / "kb"
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    _write_ready_version(kb_dir, provider)
    files: list[Path] = []
    for name in names:
        path = raw_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"body:{name}", encoding="utf-8")
        files.append(path)
    kwargs: dict[str, Any] = {"kb_name": "kb", "base_dir": str(tmp_path), "rag_provider": provider}
    if provider == "lightrag":
        kwargs["accepted_indexing_snapshot"] = object()
    return DocumentAdder(**kwargs), files


def test_llamaindex_batch_writes_metadata_in_one_transaction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names = [f"sub_{i % 5}/doc_{i:03d}.md" for i in range(200)]
    adder, files = _make_adder(tmp_path, names, provider="llamaindex")

    class _BatchService:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, _kb_name: str, file_paths: list[str], **kwargs: Any) -> bool:
            kwargs["indexed_file_callback"](file_paths)
            return True

    edit_calls = 0
    write_calls = 0
    real_edit = add_module._edit_metadata
    real_write = add_module.atomic_write_json

    @contextmanager
    def _spy_edit(kb_dir: Path):
        nonlocal edit_calls
        edit_calls += 1
        with real_edit(kb_dir) as pair:
            yield pair

    def _spy_write(path: Path, payload: dict[str, Any]) -> None:
        nonlocal write_calls
        write_calls += 1
        real_write(path, payload)

    monkeypatch.setattr(add_module, "RAGService", _BatchService)
    monkeypatch.setattr(add_module, "_edit_metadata", _spy_edit)
    monkeypatch.setattr(add_module, "atomic_write_json", _spy_write)

    result = asyncio.run(adder.process_new_documents(files))

    assert result.processed_files == files
    assert result.failures == []
    assert edit_calls == 1
    assert write_calls == 1
    hashes = adder.get_ingested_hashes()
    assert len(hashes) == len(files)
    assert hashes["sub_0/doc_000.md"] == content_hash(files[0])
    assert hashes["sub_4/doc_199.md"] == content_hash(files[-1])


def test_lightrag_partial_and_empty_batches_write_metadata_once_or_never(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names = [f"doc_{i:02d}.md" for i in range(30)]
    adder, files = _make_adder(tmp_path, names, provider="lightrag")
    ok_names = [path.name for path in files[:18]]

    class _PartialLightRag:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, *_args: Any, **_kwargs: Any) -> bool:
            failed = {p.name: "partial failure" for p in files if p.name not in ok_names}
            outcome = BatchOutcome(
                requested=len(files),
                accepted=len(files),
                processed=tuple(ok_names),
                failed=failed,
            )
            raise LightRagBatchError(outcome)

    edit_calls = 0
    write_calls = 0
    real_edit = add_module._edit_metadata
    real_write = add_module.atomic_write_json

    @contextmanager
    def _spy_edit(kb_dir: Path):
        nonlocal edit_calls
        edit_calls += 1
        with real_edit(kb_dir) as pair:
            yield pair

    def _spy_write(path: Path, payload: dict[str, Any]) -> None:
        nonlocal write_calls
        write_calls += 1
        real_write(path, payload)

    monkeypatch.setattr(add_module, "RAGService", _PartialLightRag)
    monkeypatch.setattr(add_module, "_edit_metadata", _spy_edit)
    monkeypatch.setattr(add_module, "atomic_write_json", _spy_write)

    result = asyncio.run(adder.process_new_documents(files))

    assert result.processed_files == files[:18]
    assert [f.file_path for f in result.failures] == files[18:]
    assert edit_calls == 1
    assert write_calls == 1
    assert set(adder.get_ingested_hashes()) == set(ok_names)

    # Empty confirmed set must not touch metadata.json at all.
    ok_names.clear()
    result_empty = asyncio.run(adder.process_new_documents(files))
    assert result_empty.processed_files == []
    assert len(result_empty.failures) == len(files)
    assert edit_calls == 1
    assert write_calls == 1


def test_llamaindex_single_file_read_error_is_isolated_without_retrying_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adder, files = _make_adder(tmp_path, ["a.md", "b.md", "c.md"], provider="llamaindex")
    provider_calls = 0

    class _BatchService:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, _kb_name: str, file_paths: list[str], **kwargs: Any) -> bool:
            nonlocal provider_calls
            provider_calls += 1
            kwargs["indexed_file_callback"](file_paths)
            return True

    real_hash = adder._get_file_hash

    def _deny_b(path: Path) -> str:
        if path == files[1]:
            raise PermissionError("simulated read denial")
        return real_hash(path)

    write_calls = 0
    real_write = add_module.atomic_write_json

    def _spy_write(path: Path, payload: dict[str, Any]) -> None:
        nonlocal write_calls
        write_calls += 1
        real_write(path, payload)

    monkeypatch.setattr(add_module, "RAGService", _BatchService)
    monkeypatch.setattr(adder, "_get_file_hash", _deny_b)
    monkeypatch.setattr(add_module, "atomic_write_json", _spy_write)

    result = asyncio.run(adder.process_new_documents(files))

    assert provider_calls == 1
    assert write_calls == 1
    assert result.processed_files == [files[0], files[2]]
    assert [f.file_path for f in result.failures] == [files[1]]
    assert "simulated read denial" in result.failures[0].error
    assert set(adder.get_ingested_hashes()) == {"a.md", "c.md"}


def test_llamaindex_mixed_hash_and_commit_failures_preserve_original_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adder, files = _make_adder(
        tmp_path, ["skipped.md", "a.md", "b.md", "c.md"], provider="llamaindex"
    )

    class _PartialService:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, _kb_name: str, file_paths: list[str], **kwargs: Any) -> bool:
            kwargs["indexed_file_callback"](file_paths[1:])
            return True

    real_hash = adder._get_file_hash

    def _fail_b(path: Path) -> str:
        if path == files[2]:
            raise OSError("b unreadable")
        return real_hash(path)

    def _fail_write(_path: Path, _payload: dict[str, Any]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(add_module, "RAGService", _PartialService)
    monkeypatch.setattr(adder, "_get_file_hash", _fail_b)
    monkeypatch.setattr(add_module, "atomic_write_json", _fail_write)

    result = asyncio.run(adder.process_new_documents(files))

    assert result.processed_files == []
    assert [f.file_path for f in result.failures] == files
    assert result.failures[0].error == "Provider skipped this file."
    assert result.failures[1].error == "disk full"
    assert result.failures[2].error == "b unreadable"
    assert result.failures[3].error == "disk full"


def test_lightrag_single_file_missing_logs_warning_and_records_other_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    adder, files = _make_adder(tmp_path, ["a.md", "b.md", "c.md"], provider="lightrag")

    class _OkService:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, *_args: Any, **_kwargs: Any) -> bool:
            files[1].unlink()
            return True

    monkeypatch.setattr(add_module, "RAGService", _OkService)

    with caplog.at_level("WARNING", logger="deeptutor.knowledge.add_documents"):
        result = asyncio.run(adder.process_new_documents(files))

    assert result.processed_files == files
    assert result.failures == []
    assert set(adder.get_ingested_hashes()) == {"a.md", "c.md"}
    assert any("b.md" in rec.message for rec in caplog.records)


def test_concurrent_remove_raw_document_does_not_resurrect_deleted_hash(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adder, files = _make_adder(tmp_path, ["a.md", "b.md"], provider="llamaindex")
    hashed_a = threading.Event()
    removed_a = threading.Event()

    real_hash = adder._get_file_hash

    def _pause_after_a(path: Path) -> str:
        digest = real_hash(path)
        if path == files[0]:
            hashed_a.set()
            assert removed_a.wait(timeout=5)
        return digest

    monkeypatch.setattr(adder, "_get_file_hash", _pause_after_a)

    def _deleter() -> None:
        assert hashed_a.wait(timeout=5)
        remove_raw_document(adder.kb_dir, files[0])
        removed_a.set()

    thread = threading.Thread(target=_deleter, daemon=True)
    thread.start()
    recorded, failures = adder._record_successful_hashes(files)
    thread.join(timeout=5)

    assert not files[0].exists()
    assert recorded == [files[1]]
    assert [f.file_path for f in failures] == [files[0]]
    assert set(adder.get_ingested_hashes()) == {"b.md"}


@pytest.mark.parametrize("provider", ["llamaindex", "lightrag"])
def test_concurrent_replace_with_new_content_refuses_hash_so_new_content_is_not_skipped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: str
) -> None:
    adder, files = _make_adder(tmp_path, ["a.md", "b.md"], provider=provider)
    hashed_a = threading.Event()
    replaced_a = threading.Event()

    real_hash = adder._get_file_hash

    def _pause_after_a(path: Path) -> str:
        digest = real_hash(path)
        if path == files[0]:
            hashed_a.set()
            assert replaced_a.wait(timeout=5)
        return digest

    monkeypatch.setattr(adder, "_get_file_hash", _pause_after_a)

    def _replacer() -> None:
        assert hashed_a.wait(timeout=5)
        remove_raw_document(adder.kb_dir, files[0])
        files[0].write_text("brand-new-unindexed-content-B", encoding="utf-8")
        replaced_a.set()

    thread = threading.Thread(target=_replacer, daemon=True)
    thread.start()
    recorded, failures = adder._record_successful_hashes(files, warn_only=(provider == "lightrag"))
    thread.join(timeout=5)

    hashes = adder.get_ingested_hashes()
    assert set(hashes) == {"b.md"}
    assert content_hash(files[0]) not in hashes.values()
    if provider == "llamaindex":
        assert recorded == [files[1]]
        assert [f.file_path for f in failures] == [files[0]]
    else:
        assert failures == []

    # Re-adding content B later must NOT be skipped as already indexed.
    external_b = tmp_path / "incoming_b.md"
    external_b.write_text("brand-new-unindexed-content-B", encoding="utf-8")
    staged = adder.add_documents([str(external_b)], allow_duplicates=False)
    assert len(staged) == 1


@pytest.mark.parametrize("provider", ["llamaindex", "lightrag"])
def test_concurrent_replace_of_later_file_during_hashing_refuses_new_content_hash(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: str
) -> None:
    """Replacing b.md while a.md is still being hashed must not record unindexed b.md."""
    adder, files = _make_adder(tmp_path, ["a.md", "b.md"], provider=provider)
    hashing_a = threading.Event()
    replaced_b = threading.Event()

    class _OkService:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, _kb_name: str, file_paths: list[str], **kwargs: Any) -> bool:
            cb = kwargs.get("indexed_file_callback")
            if cb is not None:
                cb(file_paths)
            return True

    real_hash = adder._get_file_hash

    def _pause_on_a(path: Path) -> str:
        digest = real_hash(path)
        if path == files[0]:
            hashing_a.set()
            assert replaced_b.wait(timeout=5)
        return digest

    monkeypatch.setattr(add_module, "RAGService", _OkService)
    monkeypatch.setattr(adder, "_get_file_hash", _pause_on_a)

    def _replace_b() -> None:
        assert hashing_a.wait(timeout=5)
        remove_raw_document(adder.kb_dir, files[1])
        files[1].write_text("unindexed-replacement-for-b", encoding="utf-8")
        replaced_b.set()

    thread = threading.Thread(target=_replace_b, daemon=True)
    thread.start()
    result = asyncio.run(adder.process_new_documents(files))
    thread.join(timeout=5)

    hashes = adder.get_ingested_hashes()
    assert set(hashes) == {"a.md"}
    assert content_hash(files[1]) not in hashes.values()
    if provider == "llamaindex":
        assert result.processed_files == [files[0]]
        assert [f.file_path for f in result.failures] == [files[1]]
    else:
        assert result.processed_files == files
        assert result.failures == []

    external_b = tmp_path / "incoming_b_v2.md"
    external_b.write_text("unindexed-replacement-for-b", encoding="utf-8")
    staged = adder.add_documents([str(external_b)], allow_duplicates=False)
    assert len(staged) == 1


@pytest.mark.parametrize("provider", ["llamaindex", "lightrag"])
def test_missing_pre_index_snapshot_refuses_late_appearing_file_hash(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: str
) -> None:
    """A file missing before provider indexing must not have a later file's hash recorded."""
    adder, files = _make_adder(tmp_path, ["a.md", "b.md"], provider=provider)
    files[1].unlink()

    class _LateFileService:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, _kb_name: str, file_paths: list[str], **kwargs: Any) -> bool:
            files[1].write_text("appeared-after-snapshot", encoding="utf-8")
            cb = kwargs.get("indexed_file_callback")
            if cb is not None:
                cb(file_paths)
            return True

    monkeypatch.setattr(add_module, "RAGService", _LateFileService)

    result = asyncio.run(adder.process_new_documents(files))

    hashes = adder.get_ingested_hashes()
    assert set(hashes) == {"a.md"}
    assert content_hash(files[1]) not in hashes.values()
    if provider == "llamaindex":
        assert result.processed_files == [files[0]]
        assert [f.file_path for f in result.failures] == [files[1]]
    else:
        assert result.processed_files == files
        assert result.failures == []


def test_all_candidates_invalidated_in_lock_skips_metadata_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adder, files = _make_adder(tmp_path, ["a.md", "b.md"], provider="llamaindex")
    real_hash = adder._get_file_hash

    def _unlink_after_hash(path: Path) -> str:
        digest = real_hash(path)
        path.unlink()
        return digest

    edit_calls = 0
    write_calls = 0
    real_edit = add_module._edit_metadata
    real_write = add_module.atomic_write_json

    @contextmanager
    def _spy_edit(kb_dir: Path):
        nonlocal edit_calls
        edit_calls += 1
        with real_edit(kb_dir) as pair:
            yield pair

    def _spy_write(path: Path, payload: dict[str, Any]) -> None:
        nonlocal write_calls
        write_calls += 1
        real_write(path, payload)

    monkeypatch.setattr(adder, "_get_file_hash", _unlink_after_hash)
    monkeypatch.setattr(add_module, "_edit_metadata", _spy_edit)
    monkeypatch.setattr(add_module, "atomic_write_json", _spy_write)

    recorded, failures = adder._record_successful_hashes(files)

    assert recorded == []
    assert [f.file_path for f in failures] == files
    assert edit_calls == 0
    assert write_calls == 0


@pytest.mark.asyncio
async def test_batch_hash_write_does_not_stall_event_loop_while_waiting_for_metadata_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adder, files = _make_adder(tmp_path, ["a.md", "b.md"], provider="llamaindex")
    lock_requested = threading.Event()
    real_metadata_update = add_module.metadata_update

    def _watch_lock(kb_dir: Path):
        lock_requested.set()
        return real_metadata_update(kb_dir)

    class _BatchService:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, _kb_name: str, file_paths: list[str], **kwargs: Any) -> bool:
            kwargs["indexed_file_callback"](file_paths)
            return True

    monkeypatch.setattr(add_module, "RAGService", _BatchService)
    monkeypatch.setattr(add_module, "metadata_update", _watch_lock)

    ticks = 0

    async def _heartbeat() -> None:
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.005)

    # Hold the metadata lock on another thread, while also verifying concurrent write survives.
    holder_ready = threading.Event()
    release_holder = threading.Event()

    def _hold_and_write() -> None:
        with real_metadata_update(adder.kb_dir):
            holder_ready.set()
            assert release_holder.wait(timeout=5)
            path = adder.kb_dir / "metadata.json"
            path.write_text(json.dumps({"marker": "preserved"}), encoding="utf-8")

    holder = threading.Thread(target=_hold_and_write, daemon=True)
    holder.start()
    assert holder_ready.wait(timeout=5)

    heartbeat_task = asyncio.create_task(_heartbeat())
    try:
        batch_task = asyncio.create_task(adder.process_new_documents(files))
        assert await asyncio.to_thread(lock_requested.wait, 5)
        ticks_before = ticks
        await asyncio.sleep(0.04)
        assert ticks > ticks_before, "event loop stalled while waiting for metadata lock"
        release_holder.set()
        result = await batch_task
    finally:
        release_holder.set()
        heartbeat_task.cancel()
        holder.join(timeout=5)

    assert result.processed_files == files
    assert result.failures == []
    metadata = json.loads((adder.kb_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["marker"] == "preserved"
    assert set(metadata["file_hashes"]) == {"a.md", "b.md"}


def test_historical_set_dedup_preserves_batch_contract_and_tolerates_non_string_hashes(
    tmp_path: Path,
) -> None:
    adder, existing = _make_adder(tmp_path, ["existing.md"], provider="llamaindex")
    existing_hash = content_hash(existing[0])
    # Include malformed non-string entries alongside valid hashes.
    (adder.kb_dir / "metadata.json").write_text(
        json.dumps(
            {
                "file_hashes": {
                    "existing.md": existing_hash,
                    "corrupt_list": ["not", "a", "str"],
                    "corrupt_dict": {"nested": True},
                }
            }
        ),
        encoding="utf-8",
    )

    src_root = tmp_path / "linked"
    (src_root / "dir1").mkdir(parents=True)
    (src_root / "dir2").mkdir(parents=True)
    dup_of_existing = src_root / "dup.md"
    dup_of_existing.write_text("body:existing.md", encoding="utf-8")
    same_a = src_root / "dir1" / "shared.md"
    same_b = src_root / "dir2" / "shared.md"
    same_a.write_text("same-batch-content", encoding="utf-8")
    same_b.write_text("same-batch-content", encoding="utf-8")

    staged = adder.add_documents(
        [str(dup_of_existing), str(same_a), str(same_b)],
        allow_duplicates=False,
        source_root=src_root,
    )
    assert [p.relative_to(adder.raw_dir).as_posix() for p in staged] == [
        "dir1/shared.md",
        "dir2/shared.md",
    ]

    staged_allowed = adder.add_documents(
        [str(dup_of_existing)],
        allow_duplicates=True,
        source_root=src_root,
    )
    assert [p.relative_to(adder.raw_dir).as_posix() for p in staged_allowed] == ["dup.md"]


def test_llamaindex_no_callback_preserves_duplicate_paths_in_processed_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adder, files = _make_adder(tmp_path, ["a.md", "b.md"], provider="llamaindex")
    duplicated_input = [files[0], files[1], files[0]]

    class _SilentService:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def add_documents(self, *_args: Any, **_kwargs: Any) -> bool:
            return True

    monkeypatch.setattr(add_module, "RAGService", _SilentService)

    result = asyncio.run(adder.process_new_documents(duplicated_input))

    assert result.processed_files == duplicated_input
    assert result.failures == []
    assert set(adder.get_ingested_hashes()) == {"a.md", "b.md"}

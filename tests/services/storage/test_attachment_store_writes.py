"""Atomic attachment writes must own their temporary files."""

from concurrent.futures import ThreadPoolExecutor
import errno
from pathlib import Path
import sys
import threading

import pytest

from deeptutor.services.storage import attachment_store
from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore


def test_concurrent_writes_to_same_attachment_publish_complete_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "session" / "attachment_notes.txt"
    payloads = (b"first upload" * 1000, b"second upload" * 1000)
    ready = threading.Barrier(2)
    rename_lock = threading.Lock()
    replace = attachment_store.os.replace

    def replace_together(source: Path, destination: Path) -> None:
        ready.wait(timeout=5)
        # Prevent overlapping Windows source opens from hiding the old shared-path race.
        with rename_lock:
            replace(source, destination)

    monkeypatch.setattr(attachment_store.os, "replace", replace_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = [
            pool.submit(LocalDiskAttachmentStore._write_sync, target, data) for data in payloads
        ]
        for write in writes:
            write.result(timeout=10)

    assert target.read_bytes() in payloads
    assert list(target.parent.iterdir()) == [target]


def test_failed_replacement_preserves_attachment_and_cleans_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "attachment.txt"
    target.write_bytes(b"saved attachment")

    def fail_replace(source: Path, destination: Path) -> None:
        raise PermissionError("attachment is locked")

    monkeypatch.setattr(attachment_store.os, "replace", fail_replace)
    with pytest.raises(PermissionError, match="attachment is locked"):
        LocalDiskAttachmentStore._write_sync(target, b"replacement")

    assert target.read_bytes() == b"saved attachment"
    assert list(tmp_path.iterdir()) == [target]


def test_put_returns_resolvable_url(tmp_path: Path) -> None:
    import asyncio

    store = LocalDiskAttachmentStore(root=tmp_path)
    url = asyncio.run(
        store.put(
            session_id="session",
            attachment_id="attachment",
            filename="学习 notes.txt",
            data=b"notes",
        )
    )

    assert "/files/attachments/session/attachment/" in url
    path = store.resolve_path(
        session_id="session", attachment_id="attachment", filename="学习 notes.txt"
    )
    assert isinstance(path, Path)
    assert path.read_bytes() == b"notes"


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", ["a" * 240 + ".txt", "é" * 120 + ".pdf"])
async def test_put_shortens_names_that_exceed_the_filesystem_limit(
    tmp_path: Path, filename: str
) -> None:
    store = LocalDiskAttachmentStore(tmp_path)
    attachment_id = "x" * 32

    await store.put(session_id="s", attachment_id=attachment_id, filename=filename, data=b"abc")

    resolved = store.resolve_path(session_id="s", attachment_id=attachment_id, filename=filename)
    assert resolved is not None and resolved.read_bytes() == b"abc"
    assert len(resolved.name.encode()) <= 255
    assert resolved.suffix == Path(filename).suffix


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


@pytest.mark.asyncio
@pytest.mark.parametrize("root_chars", [0, 200], ids=["shallow-root", "deep-root"])
async def test_put_keeps_the_whole_path_inside_the_windows_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_chars: int
) -> None:
    """Windows limits the whole path, not only the name, while long paths are off."""
    monkeypatch.setattr(sys, "platform", "win32")
    root = tmp_path
    while len(str(root)) < root_chars:
        root = root / ("d" * 10)
    store = LocalDiskAttachmentStore(root)
    attachment_id = "x" * 32
    filename = "a" * 240 + ".txt"

    await store.put(session_id="s", attachment_id=attachment_id, filename=filename, data=b"abc")

    resolved = store.resolve_path(session_id="s", attachment_id=attachment_id, filename=filename)
    assert resolved is not None and resolved.read_bytes() == b"abc"
    # MAX_PATH holds the drive, every separator and a final NUL.
    assert _utf16_units(str(resolved)) <= 259
    assert resolved.suffix == ".txt"


@pytest.mark.asyncio
async def test_resolve_path_fits_a_legacy_name_with_the_legacy_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each location has its own room, so the name is fitted there again."""
    monkeypatch.setattr(sys, "platform", "win32")
    attachment_id = "x" * 32
    filename = "a" * 240 + ".txt"
    await LocalDiskAttachmentStore(tmp_path).put(
        session_id="s", attachment_id=attachment_id, filename=filename, data=b"abc"
    )
    deep_root = tmp_path / ("d" * 50) / ("d" * 50) / ("d" * 50)
    store = LocalDiskAttachmentStore(deep_root, legacy_root=tmp_path)

    resolved = store.resolve_path(session_id="s", attachment_id=attachment_id, filename=filename)

    assert resolved is not None and resolved.read_bytes() == b"abc"
    assert resolved.parent.parent == tmp_path


@pytest.mark.asyncio
async def test_materialize_keeps_a_legacy_upload_where_it_can_still_be_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name that no longer fits the workspace must not abort the move."""
    attachment_id, filename = "x" * 32, "a" * 240 + ".txt"
    await LocalDiskAttachmentStore(tmp_path).put(
        session_id="s", attachment_id=attachment_id, filename=filename, data=b"abc"
    )
    legacy_file = next((tmp_path / "s").iterdir())
    store = LocalDiskAttachmentStore(tmp_path / ("d" * 60), legacy_root=tmp_path)

    def too_long(source, destination):
        raise OSError(errno.ENAMETOOLONG, "File name too long")

    monkeypatch.setattr(attachment_store.shutil, "move", too_long)
    await store.materialize_session("s")

    assert legacy_file.is_file()
    resolve = dict(session_id="s", attachment_id=attachment_id, filename=filename)
    assert store.resolve_path(**resolve) == legacy_file


@pytest.mark.asyncio
async def test_materialize_still_reports_other_move_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "attachment.txt").write_bytes(b"abc")
    store = LocalDiskAttachmentStore(tmp_path / "workspace", legacy_root=tmp_path)

    def locked(source, destination):
        raise PermissionError("attachment is locked")

    monkeypatch.setattr(attachment_store.shutil, "move", locked)
    with pytest.raises(PermissionError, match="attachment is locked"):
        await store.materialize_session("s")

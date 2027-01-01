"""Cross-page PDF marks are created as independent page rows in one transaction."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pymupdf
import pytest

from deeptutor.api.routers import reading
from deeptutor.services.path_service import PathService


@pytest.fixture
def pdf_material(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    PathService.reset_instance()
    app = FastAPI()
    app.include_router(reading.router, prefix="/api/reading")
    with pymupdf.open() as doc:
        for word in ["ALPHA", "BRAVO", "CHARLIE"]:
            page = doc.new_page()
            page.insert_text((50, 50), word)
        pdf = doc.tobytes()
    with TestClient(app) as client:
        uploaded = client.post(
            "/api/reading/materials", files={"file": ("sample.pdf", pdf, "application/pdf")}
        )
        assert uploaded.status_code == 200
        yield client, f"/api/reading/materials/{uploaded.json()['material_id']}"
    PathService.reset_instance()


def parts():
    return [
        {
            "annotation_id": f"00000000-0000-4000-8000-{i:012d}",
            "locator": i,
            "quote": text,
            "rects": [[0.08, 0.04, 0.18, 0.07]],
            "color": "yellow",
        }
        for i, text in enumerate(["ALPHA", "BRAVO", "CHARLIE"], start=1)
    ]


def test_pdf_batch_atomic_and_idempotent(pdf_material):
    client, url = pdf_material
    marks = parts()
    data = {"revision": 1, "highlights": marks}
    endpoint = url + "/annotations/pdf-highlights"
    invalid = {"revision": 1, "highlights": [*marks[:2], {**marks[2], "locator": 4}]}
    assert client.put(endpoint, json=invalid).status_code == 400
    assert client.get(url + "/annotations").json() == []
    response = client.put(endpoint, json=data)
    assert response.status_code == 200
    saved = response.json()
    assert [(r["locator"], r["quote"]) for r in saved] == [
        (m["locator"], m["quote"]) for m in marks
    ]
    assert client.put(endpoint, json=data).json() == saved
    # All IDs match but a row no longer describes the same creation.
    conflict = {"revision": 1, "highlights": [{**marks[0], "quote": "DIFFERENT"}, *marks[1:]]}
    assert client.put(endpoint, json=conflict).status_code == 400
    assert client.get(url + "/annotations").json() == saved
    exported = client.get(url + "/export?fmt=pdf")
    assert exported.status_code == 200
    with pymupdf.open(stream=exported.content, filetype="pdf") as doc:
        assert [len(list(page.annots())) for page in doc] == [1, 1, 1]
    # An independent single-page create/delete still works.
    single = client.put(url + "/annotations", json={"locator": 1, "note": "single", "kind": "note"})
    assert single.status_code == 200
    assert client.delete(url + "/annotations/" + single.json()["annotation_id"]).status_code == 200
    assert client.delete(url + "/annotations/" + saved[1]["annotation_id"]).status_code == 200
    # A replay of a partial batch cannot resurrect a deliberately deleted row.
    assert client.put(endpoint, json=data).status_code == 400
    assert len(client.get(url + "/annotations").json()) == 2


def test_pdf_batch_rejects_invalid_requests_without_writing(pdf_material):
    client, url = pdf_material
    marks = parts()
    endpoint = url + "/annotations/pdf-highlights"
    for highlights in [
        [marks[0], {**marks[1], "locator": 1}],
        [marks[0], {**marks[1], "annotation_id": marks[0]["annotation_id"]}],
    ]:
        assert (
            client.put(endpoint, json={"revision": 1, "highlights": highlights}).status_code == 400
        )
    for invalid in [
        {**marks[1], "rects": [[0, 0, 1, 0]]},
        {**marks[1], "quote": "   "},
    ]:
        assert (
            client.put(
                endpoint, json={"revision": 1, "highlights": [marks[0], invalid]}
            ).status_code
            == 422
        )
    assert client.put(endpoint, json={"revision": 2, "highlights": marks}).status_code == 400
    assert client.get(url + "/annotations").json() == []


def test_pdf_batch_concurrent_duplicate_and_distinct_creates(pdf_material):
    client, url = pdf_material
    endpoint = url + "/annotations/pdf-highlights"
    a = parts()[:2]
    b = [
        {**row, "annotation_id": row["annotation_id"].replace("-8000-", "-9000-")}
        for row in parts()[1:]
    ]
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [
            pool.submit(client.put, endpoint, json={"revision": 1, "highlights": batch})
            for batch in [a, b, a, b, a, b]
        ]
        for future in futures:
            assert future.result().status_code == 200
    saved = client.get(url + "/annotations").json()
    assert len(saved) == 4
    assert {r["annotation_id"] for r in saved} == {r["annotation_id"] for r in [*a, *b]}


def test_pdf_batch_respects_material_access_policy(pdf_material, monkeypatch):
    client, url = pdf_material

    def deny(*args, **kwargs):
        raise PermissionError("fixture denied")

    with monkeypatch.context() as patch:
        patch.setattr(reading, "assert_learning_material", deny)
        response = client.put(
            url + "/annotations/pdf-highlights", json={"revision": 1, "highlights": parts()}
        )
        assert response.status_code == 403
    assert client.get(url + "/annotations").json() == []


def test_material_lock_serializes_store_instances_but_not_other_resources(tmp_path):
    """Per-content lock must be shared by distinct instances, not global."""
    import threading

    from deeptutor.reading import ReadingStore

    first = ReadingStore(tmp_path / "reader")
    peer = ReadingStore(tmp_path / "reader" / ".." / "reader")
    separate = ReadingStore(tmp_path / "other-reader")
    material_id = "a" * 16
    entered = threading.Event()
    trying = threading.Event()
    independent_content = threading.Event()
    independent_root = threading.Event()

    def acquire(store, key, reached):
        if reached is entered:
            trying.set()
        with store._locked(key):
            reached.set()

    threads = [
        threading.Thread(target=acquire, args=(peer, material_id, entered), daemon=True),
        threading.Thread(target=acquire, args=(peer, "b" * 16, independent_content), daemon=True),
        threading.Thread(
            target=acquire, args=(separate, material_id, independent_root), daemon=True
        ),
    ]
    try:
        with first._locked(material_id):
            for thread in threads:
                thread.start()
            assert trying.wait(2)
            assert independent_content.wait(2)
            assert independent_root.wait(2)
            assert not entered.wait(0.2), "another instance entered the same material write lock"
            # The owning thread can nest a call through a second store instance.
            with peer._locked(material_id):
                assert not entered.is_set()
    finally:
        for thread in threads:
            thread.join(3)
    assert entered.is_set()
    assert not any(thread.is_alive() for thread in threads)


def test_material_lock_rejects_symlinked_lock_directory(tmp_path):
    from deeptutor.reading import ReadingError, ReadingStore

    root = tmp_path / "reader"
    root.mkdir()
    other = tmp_path / "unrelated"
    other.mkdir()
    try:
        (root / ".reading-locks").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("symlink privilege unavailable")
    with pytest.raises(ReadingError):
        with ReadingStore(root)._locked("a" * 16):
            pytest.fail("followed an unrelated lock directory")
    assert list(other.iterdir()) == []


def _mixed_mark_worker(worker, url, seed_ids, gate, output):
    """Independent ASGI process, synchronized before each real request."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(reading.router, prefix="/api/reading")
    with TestClient(app) as client:
        for index, seed_id in enumerate(seed_ids):
            gate.wait(30)
            if worker in (0, 3):
                # Same exact two IDs replay concurrently every other round;
                # the other rounds are distinct page highlights.
                tag = 100 + index * 10 + (worker if index % 2 else 0)
                rows = [
                    {
                        **part,
                        "annotation_id": f"00000000-0000-4000-8000-{tag + n:012d}",
                    }
                    for n, part in enumerate(parts()[:2])
                ]
                response = client.put(
                    url + "/annotations/pdf-highlights",
                    json={"revision": 1, "highlights": rows},
                )
                ids = (
                    [r["annotation_id"] for r in response.json()]
                    if response.status_code == 200
                    else []
                )
            elif worker == 1:
                identifier = f"single-{index}"
                response = client.put(
                    url + "/annotations",
                    json={"annotation_id": identifier, "locator": 1, "quote": "single"},
                )
                ids = [identifier]
            else:
                response = client.delete(url + "/annotations/" + seed_id)
                ids = []
            output.put((worker, index, response.status_code, ids))


def test_material_lock_across_processes_preserves_acknowledged_creates_and_deletes(pdf_material):
    import multiprocessing

    client, url = pdf_material
    # These existing marks must survive unless explicitly deleted.
    seed_ids = [f"seed-{i}" for i in range(6)]
    for mark_id in [*seed_ids, "untouched"]:
        assert (
            client.put(
                url + "/annotations",
                json={"annotation_id": mark_id, "locator": 3, "quote": "seed"},
            ).status_code
            == 200
        )

    ctx = multiprocessing.get_context("spawn")
    gate = ctx.Barrier(4)
    output = ctx.Queue()
    workers = [
        ctx.Process(target=_mixed_mark_worker, args=(i, url, seed_ids, gate, output))
        for i in range(4)
    ]
    try:
        for worker in workers:
            worker.start()
        result = [output.get(timeout=60) for _ in range(len(workers) * len(seed_ids))]
        for worker in workers:
            worker.join(10)
            assert worker.exitcode == 0
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
            worker.join(10)
        output.close()
    assert all(code == 200 for _, _, code, _ in result), result
    expected = {"untouched", *(mark_id for _, _, _, ids in result for mark_id in ids)}
    saved = client.get(url + "/annotations").json()
    assert len(saved) == len(expected)
    assert {row["annotation_id"] for row in saved} == expected


def _forked_lock_worker(root, started, entered):
    from deeptutor.reading import ReadingStore

    started.set()
    with ReadingStore(root)._locked("a" * 16):
        entered.set()


def test_material_lock_does_not_inherit_thread_ownership_after_fork(tmp_path):
    import multiprocessing

    from deeptutor.reading import ReadingStore

    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("fork is not available on this platform")
    ctx = multiprocessing.get_context("fork")
    starting, entering = ctx.Event(), ctx.Event()
    worker = ctx.Process(target=_forked_lock_worker, args=(tmp_path, starting, entering))
    try:
        with ReadingStore(tmp_path)._locked("a" * 16):
            worker.start()
            assert starting.wait(4)
            assert not entering.wait(0.2)
        assert entering.wait(4)
        worker.join(4)
        assert worker.exitcode == 0
    finally:
        if worker.is_alive():
            worker.terminate()
        worker.join(4)


def test_material_lock_rejects_symlinked_lock_file(tmp_path):
    from deeptutor.reading import ReadingError, ReadingStore

    lock_dir = tmp_path / ".reading-locks"
    lock_dir.mkdir()
    other = tmp_path / "unrelated"
    other.write_text("existing")
    try:
        (lock_dir / ("a" * 16 + ".lock")).symlink_to(other)
    except OSError:
        pytest.skip("symlink privilege unavailable")
    with pytest.raises(ReadingError):
        with ReadingStore(tmp_path)._locked("a" * 16):
            pytest.fail("followed an unrelated lock file")
    assert other.read_text() == "existing"


def test_material_lock_rejects_hardlinked_lock_file(tmp_path):
    from deeptutor.reading import ReadingError, ReadingStore

    lock_dir = tmp_path / ".reading-locks"
    lock_dir.mkdir()
    other = tmp_path / "unrelated"
    other.write_text("existing")
    try:
        (lock_dir / ("a" * 16 + ".lock")).hardlink_to(other)
    except OSError:
        pytest.skip("hardlink privilege unavailable")
    with pytest.raises(ReadingError):
        with ReadingStore(tmp_path)._locked("a" * 16):
            pytest.fail("locked an unrelated hardlinked file")
    assert other.read_text() == "existing"


def test_windows_lock_protocol_initializes_retries_and_unlocks(tmp_path, monkeypatch):
    """Exercise the Windows branch with a fake msvcrt; not native Windows validation."""
    import errno
    import os
    import sys
    from types import SimpleNamespace

    from deeptutor.reading import store

    calls = []

    def locking(fd, mode, length):
        assert length == 1
        assert os.lseek(fd, 0, os.SEEK_CUR) == 0
        assert os.fstat(fd).st_size >= 1
        calls.append(mode)
        if calls == [1]:
            raise OSError(errno.EACCES, "fixture contention")

    fake = SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=locking)
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "msvcrt", fake)
        patch.setattr(sys, "platform", "win32")
        with store.ReadingStore(tmp_path)._locked("a" * 16):
            assert calls == [1, 1]
    assert calls == [1, 1, 2]

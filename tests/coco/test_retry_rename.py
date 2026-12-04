"""A folder rename retries while Windows briefly locks it."""

from pathlib import Path

import pytest

from deeptutor.coco.retry_rename import replace_with_retry


def test_rename_retries_until_the_lock_is_gone(tmp_path: Path, monkeypatch):
    source, target = tmp_path / "a", tmp_path / "b"
    source.mkdir()
    real = Path.replace
    failures = [PermissionError("locked"), PermissionError("locked")]

    def flaky(self, other):
        if failures:
            raise failures.pop()
        return real(self, other)

    monkeypatch.setattr(Path, "replace", flaky)
    slept = []
    replace_with_retry(source, target, sleep=slept.append)
    assert target.is_dir() and not source.exists()
    assert slept == [0.1, 0.2]


def test_rename_gives_up_after_the_last_attempt(tmp_path: Path, monkeypatch):
    def locked(self, other):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(PermissionError):
        replace_with_retry(tmp_path / "a", tmp_path / "b", delays=(0.0,), sleep=lambda _s: None)

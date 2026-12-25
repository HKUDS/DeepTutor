"""A file renamed upstream must not leave its old copy in the knowledge base.

GitHub's compare API reports a rename as one entry: ``filename`` is the new
path and ``previous_filename`` the old one.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from deeptutor.services.github_source import sync as sync_module
from deeptutor.services.github_source.client import GitHubClient


def _client(files: list[dict]) -> GitHubClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"files": files})
        return httpx.Response(200, content=f"new {request.url.path}".encode())

    return GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


def _sync(tmp_path: Path, monkeypatch, files: list[dict]) -> list[str]:
    """Run one incremental sync of ``docs/`` and return what is left in raw/."""
    raw_dir = tmp_path / "kb" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "old.md").write_text("old")

    async def _skip_index(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(sync_module, "_index_files", _skip_index)
    result = asyncio.run(
        sync_module._incremental_sync(
            _client(files), "kb", raw_dir, "o/r", "main", "docs", "*.md", "a", "b", str(tmp_path)
        )
    )
    assert result.ok
    return sorted(p.relative_to(raw_dir).as_posix() for p in raw_dir.rglob("*.md"))


def _renamed(new: str, old: str) -> dict:
    return {"filename": new, "previous_filename": old, "status": "renamed", "sha": "1"}


def test_rename_replaces_the_old_copy(tmp_path, monkeypatch) -> None:
    files = [_renamed("docs/new.md", "docs/old.md")]

    assert _sync(tmp_path, monkeypatch, files) == ["new.md"]


def test_move_out_of_the_synced_folder_removes_the_copy(tmp_path, monkeypatch) -> None:
    files = [_renamed("archive/old.md", "docs/old.md")]

    assert _sync(tmp_path, monkeypatch, files) == []


def test_old_path_reused_by_another_file_is_kept(tmp_path, monkeypatch) -> None:
    files = [
        _renamed("docs/new.md", "docs/old.md"),
        {"filename": "docs/old.md", "status": "added", "sha": "2"},
    ]

    assert _sync(tmp_path, monkeypatch, files) == ["new.md", "old.md"]


def test_case_only_rename_keeps_the_new_content(tmp_path, monkeypatch) -> None:
    raw_dir = tmp_path / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "guide.md").write_text("old")
    if not (raw_dir / "Guide.md").exists():
        # Case-sensitive disk: a link makes both names the same file here too.
        (raw_dir / "Guide.md").symlink_to("guide.md")

    _sync(tmp_path, monkeypatch, [_renamed("docs/guide.md", "docs/Guide.md")])

    assert (raw_dir / "guide.md").read_text().startswith("new ")

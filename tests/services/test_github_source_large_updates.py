"""An update that touches more files than GitHub's compare API lists.

The API returns at most 300 changed files and does not say that it stopped
there. The sync then stored the new commit as done, so later changes in the
list never reached the knowledge base.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from deeptutor.services.github_source import sync as sync_module
from deeptutor.services.github_source.client import GitHubClient


def _blob(path: str, sha: str) -> dict:
    return {"path": path, "sha": sha, "type": "blob"}


def test_partial_tree_listing_is_not_used() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"tree": [_blob("a.md", "1")], "truncated": True})

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    assert asyncio.run(client.diff_trees("o/r", "old", "new")) is None


def test_changes_past_the_compare_limit_are_synced(tmp_path: Path, monkeypatch) -> None:
    trees = {
        "old": [_blob(f"docs/{i:03}.md", "1") for i in range(301)]
        + [_blob("docs/gone.md", "1"), _blob("docs/same.md", "1")],
        "new": [_blob(f"docs/{i:03}.md", "2") for i in range(301)]
        + [_blob("docs/zzz.md", "1"), _blob("docs/same.md", "1")],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/compare/" in path:
            capped = [
                {"filename": item["path"], "status": "modified", "sha": item["sha"]}
                for item in trees["new"][:300]
            ]
            return httpx.Response(200, json={"files": capped})
        if "/git/trees/" in path:
            return httpx.Response(200, json={"tree": trees[path.rsplit("/", 1)[-1]]})
        return httpx.Response(200, content=b"new")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    async def _skip_index(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(sync_module, "_index_files", _skip_index)
    raw_dir = tmp_path / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    for item in trees["old"]:
        (raw_dir / Path(item["path"]).name).write_text("old")
    (raw_dir / "uploaded.md").write_text("mine")

    result = asyncio.run(
        sync_module._incremental_sync(
            client, "kb", raw_dir, "o/r", "main", "docs", "*.md", "old", "new", str(tmp_path)
        )
    )

    assert result.ok
    assert (raw_dir / "300.md").read_text() == "new"
    assert (raw_dir / "zzz.md").read_text() == "new"
    assert not (raw_dir / "gone.md").exists()
    # Unchanged files are not downloaded again, and uploads are left alone.
    assert (raw_dir / "same.md").read_text() == "old"
    assert (raw_dir / "uploaded.md").read_text() == "mine"

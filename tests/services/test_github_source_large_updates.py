"""Files deleted by an update that GitHub's compare API does not list completely.

The API returns at most 300 changed files. The sync then downloads the current
tree again, but a deleted file past the limit is in neither list, so its copy
stayed in the knowledge base.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from deeptutor.services.github_source import sync as sync_module
from deeptutor.services.github_source.client import GitHubClient

CHANGED = [f"docs/{i:03}.md" for i in range(300)]


@pytest.mark.parametrize(
    ("cut_tree", "left"),
    [
        (None, {"kept.md", "uploaded.md"}),
        # A file missing from a shortened listing is not a deleted file.
        ("old", {"kept.md", "gone.md", "uploaded.md"}),
        ("new", {"kept.md", "gone.md", "uploaded.md"}),
    ],
)
def test_deletion_past_the_compare_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut_tree: str | None, left: set[str]
) -> None:
    current = [*CHANGED, "docs/kept.md"]
    trees = {
        "old": [*current, "docs/gone.md", "other/uploaded.md"],
        "new": current,
        "main": current,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        ref = path.rsplit("/", 1)[-1]
        if "/compare/" in path:
            files = [{"filename": p, "status": "modified", "sha": "2"} for p in CHANGED]
            return httpx.Response(200, json={"files": files})
        if "/git/trees/" in path:
            tree = [{"path": p, "type": "blob", "sha": "1", "size": 3} for p in trees[ref]]
            return httpx.Response(200, json={"tree": tree, "truncated": ref == cut_tree})
        return httpx.Response(200, content=b"new")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    async def _skip_index(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(sync_module, "_index_files", _skip_index)
    raw_dir = tmp_path / "kb" / "raw"
    raw_dir.mkdir(parents=True)
    for name in ("kept.md", "gone.md", "uploaded.md"):
        (raw_dir / name).write_text("old")

    result = asyncio.run(
        sync_module._incremental_sync(
            client, "kb", raw_dir, "o/r", "main", "docs", "*.md", "old", "new", str(tmp_path)
        )
    )

    assert result.ok
    changed = {Path(p).name for p in CHANGED}
    assert {p.name for p in raw_dir.iterdir()} - changed == left
    assert (raw_dir / "kept.md").read_text() == "new"
    assert (raw_dir / "uploaded.md").read_text() == "old"

"""GitHub source URLs must percent-encode raw tree paths and refs (#3669).

The GitHub tree API answers with raw, unencoded names, so a repository file
such as ``pages.zh/common/%.md`` reaches ``GitHubClient.download_file`` as a
literal ``%``. Interpolated into the raw.githubusercontent.com URL as-is, the
request goes out with a bare ``%`` and GitHub rejects it with 400 Bad Request:
syncing a source like tldr-pages/tldr (branch ``main``, path ``pages.zh``,
glob ``*.md``) fails on the first such name. The same missing encoding lets
``#`` and ``?`` truncate a path into a fragment or query string, and git
allows ``%``, ``#`` and ``?`` in branch names too.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Callable

import httpx
import pytest

from deeptutor.services.github_source import sync as sync_module
from deeptutor.services.github_source.client import GitHubClient


def _recording_client(
    respond: Callable[[httpx.Request], httpx.Response] | None = None,
) -> tuple[GitHubClient, list[httpx.Request]]:
    """Build a GitHubClient whose transport records every request, offline."""
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if respond is not None:
            return respond(request)
        return httpx.Response(200, content=b"# Guide\n")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return client, requests


@pytest.mark.asyncio
async def test_download_file_encodes_literal_percent_in_raw_tree_path() -> None:
    client, requests = _recording_client()

    content = await client.download_file("tldr-pages/tldr", "pages.zh/common/%.md", "abc123")

    assert content == b"# Guide\n"
    sent = str(requests[0].url)
    assert sent == "https://raw.githubusercontent.com/tldr-pages/tldr/abc123/pages.zh/common/%25.md"
    assert "%.md" not in sent


@pytest.mark.asyncio
async def test_download_file_encodes_reserved_characters_and_keeps_path_separators() -> None:
    client, requests = _recording_client()

    await client.download_file("owner/repo", "pages.zh/common/c#1?/100% guide.md", "deadbeef")

    assert str(requests[0].url) == (
        "https://raw.githubusercontent.com/owner/repo/deadbeef/"
        "pages.zh/common/c%231%3F/100%25%20guide.md"
    )


@pytest.mark.asyncio
async def test_download_file_leaves_plain_paths_unchanged() -> None:
    client, requests = _recording_client()

    await client.download_file("owner/repo", "docs/guide/intro.md", "abc123")

    assert str(requests[0].url) == (
        "https://raw.githubusercontent.com/owner/repo/abc123/docs/guide/intro.md"
    )


@pytest.mark.asyncio
async def test_commit_tree_and_compare_urls_encode_ref_components() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if "/commits/" in request.url.path:
            return httpx.Response(200, json={"sha": "abc123"})
        if "/compare/" in request.url.path:
            return httpx.Response(200, json={"files": []})
        return httpx.Response(200, json={"tree": []})

    client, requests = _recording_client(respond)

    assert await client.get_latest_commit_sha("owner/repo", "release/100%") == "abc123"
    assert await client.get_tree("owner/repo", "fix#3669") == []
    assert await client.compare_commits("owner/repo", "100%base", "fix#head") == []

    assert str(requests[0].url) == "https://api.github.com/repos/owner/repo/commits/release/100%25"
    assert str(requests[1].url) == (
        "https://api.github.com/repos/owner/repo/git/trees/fix%233669?recursive=1"
    )
    assert str(requests[2].url) == (
        "https://api.github.com/repos/owner/repo/compare/100%25base...fix%23head"
    )


@pytest.mark.asyncio
async def test_full_sync_downloads_a_file_whose_name_contains_a_literal_percent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end reproduction: bare ``%`` is a 400, ``%25`` is a 200."""
    stray_percent = re.compile(r"%(?![0-9A-Fa-f]{2})")

    def github(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"path": "pages.zh/common/%.md", "type": "blob", "sha": "blob"},
                    ]
                },
            )
        raw_path = request.url.raw_path.decode("ascii")
        if stray_percent.search(raw_path.split("?")[0]):
            return httpx.Response(400, text="400 Bad Request")
        return httpx.Response(200, content=b"# percent page\n")

    client, requests = _recording_client(github)
    raw_dir = tmp_path / "kb" / "raw"
    raw_dir.mkdir(parents=True)

    async def no_index(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(sync_module, "_index_files", no_index)
    result = await sync_module._full_sync(
        client,
        "kb",
        raw_dir,
        "tldr-pages/tldr",
        "main",
        "pages.zh",
        "*.md",
        "abc123",
        str(tmp_path),
    )

    assert result.ok is True
    assert result.files_added == 1
    assert (raw_dir / "common" / "%.md").read_bytes() == b"# percent page\n"
    downloads = [str(r.url) for r in requests if r.url.host == "raw.githubusercontent.com"]
    assert downloads == [
        "https://raw.githubusercontent.com/tldr-pages/tldr/abc123/pages.zh/common/%25.md"
    ]

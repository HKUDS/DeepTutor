"""Tests for non-Markdown GitHub source sync, safety guards, and .ipynb extraction."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.services.github_source import sync as sync_module
from deeptutor.services.github_source.client import FileTooLargeError, GitHubClient, TreeEntry
from deeptutor.utils.file_types import FileTypeRouter
from deeptutor.utils.ipynb_converter import ipynb_to_markdown


def _setup_kb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, glob: str = "*"):
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    (tmp_path / "kb").mkdir()
    manager.register_knowledge_base("kb")
    manager.add_github_source("kb", "owner/repo", branch="main", path="", glob=glob)
    monkeypatch.setattr(
        "deeptutor.services.rag.provider_binding.resolve_bound_provider",
        lambda base_dir, kb_name: "llamaindex",
    )
    indexed: list[str] = []

    async def record_index(_kb_name, files, _base_dir):
        indexed.extend(files)

    monkeypatch.setattr(sync_module, "_index_files", record_index)
    return manager, indexed


@pytest.mark.asyncio
async def test_sync_all_supported_non_image_files_with_safety_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch, glob="*")
    tree_items = [
        {"path": "README.md", "type": "blob", "sha": "1", "size": 100},
        {"path": "src/app.py", "type": "blob", "sha": "2", "size": 120},
        {
            "path": "papers/Attention Is All You Need #1.pdf",
            "type": "blob",
            "sha": "3",
            "size": 500,
        },
        {"path": "notebooks/demo.ipynb", "type": "blob", "sha": "4", "size": 300},
        {"path": "notes/todo.txt", "type": "blob", "sha": "5", "size": 50},
        # Must be filtered out:
        {"path": "assets/logo.png", "type": "blob", "sha": "6", "size": 500},
        {"path": "node_modules/pkg/index.js", "type": "blob", "sha": "7", "size": 100},
        {"path": ".git/config", "type": "blob", "sha": "8", "size": 100},
        {"path": "dist/app.min.js", "type": "blob", "sha": "9", "size": 100},
        {"path": "package-lock.json", "type": "blob", "sha": "10", "size": 100},
        {"path": ".env", "type": "blob", "sha": "11", "size": 100},
        {
            "path": "src/huge.py",
            "type": "blob",
            "sha": "12",
            "size": sync_module.MAX_TEXT_FILE_BYTES + 1,
        },
        {"path": "src/fake_text.py", "type": "blob", "sha": "13", "size": 64},
    ]

    requested_urls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-1"})
        if "/git/trees/" in request.url.path:
            return httpx.Response(200, json={"tree": tree_items})
        if request.url.host == "raw.githubusercontent.com":
            requested_urls.append(str(request.url))
            if request.url.path.endswith("fake_text.py"):
                return httpx.Response(200, content=b"\x00\x01binary-payload")
            if request.url.path.endswith(".pdf"):
                return httpx.Response(200, content=b"%PDF-1.7\ncontent")
            return httpx.Response(200, content=b"print('hello')\n")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    source = manager.get_github_sources("kb")[0]

    result = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)

    assert result.ok is True
    assert result.files_added == 5
    assert result.files_skipped >= 8

    raw_dir = tmp_path / "kb" / "raw"
    synced_rel = sorted(Path(p).relative_to(raw_dir).as_posix() for p in indexed)
    assert synced_rel == [
        "README.md",
        "notebooks/demo.ipynb",
        "notes/todo.txt",
        "papers/Attention Is All You Need #1.pdf",
        "src/app.py",
    ]
    assert not (raw_dir / "src" / "fake_text.py").exists()
    assert not (raw_dir / "assets" / "logo.png").exists()
    assert any("Attention%20Is%20All%20You%20Need%20%231.pdf" in u for u in requested_urls)
    assert not any("huge.py" in u for u in requested_urls)


@pytest.mark.asyncio
async def test_comma_separated_globs_select_multiple_types() -> None:
    entries = [
        TreeEntry("README.md", "1", "blob", 10),
        TreeEntry("src/main.py", "2", "blob", 10),
        TreeEntry("docs/paper.pdf", "3", "blob", 10),
        TreeEntry("notes/plain.txt", "4", "blob", 10),
    ]
    kept = sync_module._filter_sync_entries(entries, "", "*.md, *.py, *.pdf")
    assert [e.path for e in kept] == ["README.md", "src/main.py", "docs/paper.pdf"]


@pytest.mark.asyncio
async def test_download_file_rejects_oversized_stream_without_truncating() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 2048)

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    with pytest.raises(FileTooLargeError):
        await client.download_file("owner/repo", "docs/big.pdf", "main", max_bytes=1024)


@pytest.mark.asyncio
async def test_incremental_sync_removes_old_path_on_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch, glob="*")
    raw_dir = tmp_path / "kb" / "raw"
    old_file = raw_dir / "src" / "old.py"
    old_file.parent.mkdir(parents=True, exist_ok=True)
    old_file.write_text("x = 1\n", encoding="utf-8")

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-2"})
        if "/compare/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "filename": "src/new.py",
                            "previous_filename": "src/old.py",
                            "status": "renamed",
                            "sha": "2",
                        }
                    ]
                },
            )
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=b"x = 2\n")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    manager.update_github_source_state(
        "kb", manager.get_github_sources("kb")[0]["id"], last_synced_sha="sha-1"
    )
    source = manager.get_github_sources("kb")[0]

    result = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)

    assert result.ok is True
    assert result.files_added == 1
    assert result.files_removed == 1
    assert not old_file.exists()
    assert (raw_dir / "src" / "new.py").read_text(encoding="utf-8") == "x = 2\n"
    assert indexed == [str(raw_dir / "src" / "new.py")]


@pytest.mark.asyncio
async def test_ipynb_extraction_strips_base64_images_and_keeps_code_and_markdown(
    tmp_path: Path,
) -> None:
    notebook = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"language_info": {"name": "python"}},
        "cells": [
            {"cell_type": "markdown", "source": ["# Intro\n", "Explain gradient descent."]},
            {
                "cell_type": "code",
                "source": ["print(1 + 1)\n"],
                "outputs": [
                    {"output_type": "stream", "name": "stdout", "text": ["2\n"]},
                    {
                        "output_type": "display_data",
                        "data": {
                            "image/png": "iVBORw0KGgoAAAANSUhEUgAAAAUA",
                            "text/plain": ["<Figure size 640x480>"],
                        },
                    },
                ],
            },
        ],
    }
    nb_file = tmp_path / "lesson.ipynb"
    nb_file.write_text(json.dumps(notebook), encoding="utf-8")

    assert ".ipynb" in FileTypeRouter.TEXT_EXTENSIONS
    rendered = await FileTypeRouter.read_text_file(str(nb_file))
    assert "# lesson" in rendered
    assert "Explain gradient descent." in rendered
    assert "```python\nprint(1 + 1)\n```" in rendered
    assert "<Figure size 640x480>" in rendered
    assert "iVBORw0KGgo" not in rendered
    assert ipynb_to_markdown("not-json") == "not-json"


@pytest.mark.asyncio
async def test_incremental_sync_chained_and_case_only_renames_preserve_new_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch, glob="*")
    raw_dir = tmp_path / "kb" / "raw"
    (raw_dir / "src").mkdir(parents=True, exist_ok=True)
    (raw_dir / "src" / "a.py").write_text("old a\n", encoding="utf-8")
    (raw_dir / "Readme.md").write_text("old readme\n", encoding="utf-8")

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-2"})
        if "/compare/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "filename": "src/b.py",
                            "previous_filename": "src/a.py",
                            "status": "renamed",
                            "sha": "1",
                        },
                        {
                            "filename": "src/a.py",
                            "status": "added",
                            "sha": "2",
                        },
                        {
                            "filename": "README.md",
                            "previous_filename": "Readme.md",
                            "status": "renamed",
                            "sha": "3",
                        },
                    ]
                },
            )
        if request.url.host == "raw.githubusercontent.com":
            if request.url.path.endswith("/src/b.py"):
                return httpx.Response(200, content=b"moved a -> b\n")
            if request.url.path.endswith("/src/a.py"):
                return httpx.Response(200, content=b"brand new a\n")
            if request.url.path.endswith("/README.md"):
                return httpx.Response(200, content=b"# New README\n")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    manager.update_github_source_state(
        "kb", manager.get_github_sources("kb")[0]["id"], last_synced_sha="sha-1"
    )
    source = manager.get_github_sources("kb")[0]

    result = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)

    assert result.ok is True
    assert result.files_added == 3
    assert result.files_removed == 2
    assert (raw_dir / "src" / "a.py").read_text(encoding="utf-8") == "brand new a\n"
    assert (raw_dir / "src" / "b.py").read_text(encoding="utf-8") == "moved a -> b\n"
    assert (raw_dir / "README.md").read_text(encoding="utf-8") == "# New README\n"
    assert sorted(Path(p).relative_to(raw_dir).as_posix() for p in indexed) == [
        "README.md",
        "src/a.py",
        "src/b.py",
    ]


@pytest.mark.asyncio
async def test_incremental_sync_falls_back_to_full_tree_when_compare_hits_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch, glob="*")
    raw_dir = tmp_path / "kb" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    stale_file = raw_dir / "obsolete.md"
    stale_file.write_text("old\n", encoding="utf-8")

    compare_files = [
        {"filename": "obsolete.md", "status": "removed", "sha": "0"},
        *(
            {"filename": f"docs/f{i}.md", "status": "modified", "sha": str(i)}
            for i in range(1, 300)
        ),
    ]
    assert len(compare_files) == 300

    tree_called = False

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal tree_called
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-2"})
        if "/compare/" in request.url.path:
            return httpx.Response(200, json={"files": compare_files})
        if "/git/trees/" in request.url.path:
            tree_called = True
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"path": "docs/kept.md", "type": "blob", "sha": "1", "size": 10},
                        {"path": "docs/missed_301.md", "type": "blob", "sha": "2", "size": 10},
                    ]
                },
            )
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=b"# content\n")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    manager.update_github_source_state(
        "kb", manager.get_github_sources("kb")[0]["id"], last_synced_sha="sha-1"
    )
    source = manager.get_github_sources("kb")[0]

    result = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)

    assert tree_called is True
    assert result.ok is True
    assert result.truncated is False
    assert result.files_removed == 1
    assert not stale_file.exists()
    assert sorted(Path(p).relative_to(raw_dir).as_posix() for p in indexed) == [
        "docs/kept.md",
        "docs/missed_301.md",
    ]


@pytest.mark.asyncio
async def test_sync_marks_truncation_and_warning_when_limits_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, _indexed = _setup_kb(tmp_path, monkeypatch, glob="*")
    monkeypatch.setattr(sync_module, "MAX_FILES_PER_SYNC", 2)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-1"})
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "truncated": True,
                    "tree": [
                        {"path": "a.md", "type": "blob", "sha": "1", "size": 10},
                        {"path": "b.md", "type": "blob", "sha": "2", "size": 10},
                        {"path": "c.md", "type": "blob", "sha": "3", "size": 10},
                    ],
                },
            )
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=b"# doc\n")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    source = manager.get_github_sources("kb")[0]

    result = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)

    assert result.ok is True
    assert result.files_added == 2
    assert result.files_skipped == 1
    assert result.truncated is True
    assert "truncated" in result.warning.lower()
    assert "capped at 2 files" in result.warning

    persisted = manager.get_github_sources("kb")[0]
    assert persisted["last_synced_sha"] == "sha-1"
    assert persisted["last_sync_truncated"] is True
    assert persisted["last_sync_warning"] == result.warning


@pytest.mark.asyncio
async def test_incremental_sync_marks_truncation_when_byte_budget_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, _indexed = _setup_kb(tmp_path, monkeypatch, glob="*")
    monkeypatch.setattr(sync_module, "MAX_TOTAL_SYNC_BYTES", 10)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "sha-2"})
        if "/compare/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "files": [
                        {"filename": "a.md", "status": "added", "sha": "1"},
                        {"filename": "b.md", "status": "added", "sha": "2"},
                    ]
                },
            )
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=b"12345678")
        raise AssertionError(f"Unexpected request: {request.url}")

    client = GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    manager.update_github_source_state(
        "kb", manager.get_github_sources("kb")[0]["id"], last_synced_sha="sha-1"
    )
    source = manager.get_github_sources("kb")[0]

    result = await sync_module.sync_source("kb", source, base_dir=str(tmp_path), client=client)

    assert result.ok is True
    assert result.files_added == 1
    assert result.files_skipped == 1
    assert result.truncated is True
    assert "download budget" in result.warning

    persisted = manager.get_github_sources("kb")[0]
    assert persisted["last_sync_truncated"] is True
    assert persisted["last_sync_warning"] == result.warning


def _repo_client(state: dict) -> GitHubClient:
    """A repository whose head, tree, comparison and downloads the test controls."""

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": state["sha"]})
        if "/git/trees/" in request.url.path:
            tree = [{"path": p, "type": "blob", "sha": p, "size": 8} for p in state["tree"]]
            return httpx.Response(200, json={"tree": tree})
        if "/compare/" in request.url.path:
            return httpx.Response(200, json={"files": state["changes"]})
        if request.url.host == "raw.githubusercontent.com":
            state["downloads"].append(request.url.path.rsplit("/", 1)[-1])
            return httpx.Response(200, content=b"12345678")
        raise AssertionError(f"Unexpected request: {request.url}")

    return GitHubClient(
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [("MAX_FILES_PER_SYNC", 2), ("MAX_TOTAL_SYNC_BYTES", 20)])
@pytest.mark.parametrize("first_sync", [True, False])
async def test_files_over_the_limit_arrive_with_the_next_syncs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: tuple[str, int], first_sync: bool
) -> None:
    manager, indexed = _setup_kb(tmp_path, monkeypatch)
    monkeypatch.setattr(sync_module, *limit)
    names = ["a.md", "b.md", "c.md", "d.md", "e.md"]
    state = {
        "sha": "sha-2",
        "tree": names,
        "changes": [{"filename": n, "status": "added", "sha": n} for n in names],
        "downloads": [],
    }
    client = _repo_client(state)
    if not first_sync:
        manager.update_github_source_state(
            "kb", manager.get_github_sources("kb")[0]["id"], last_synced_sha="sha-1"
        )

    results = [
        await sync_module.sync_source(
            "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
        )
        for _ in range(4)
    ]

    assert [r.files_added for r in results] == [2, 2, 1, 0]
    assert results[3].skipped is True
    # The file that crosses the size limit is requested again by the next sync.
    assert sorted(set(state["downloads"])) == names
    assert [Path(p).name for p in indexed] == names
    saved = manager.get_github_sources("kb")[0]
    assert saved["pending_paths"] == []
    assert saved["last_sync_truncated"] is False
    assert saved["last_sync_warning"] is None


@pytest.mark.asyncio
async def test_leftover_files_deleted_or_renamed_meanwhile_are_not_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, _indexed = _setup_kb(tmp_path, monkeypatch)
    monkeypatch.setattr(sync_module, "MAX_FILES_PER_SYNC", 1)
    state = {
        "sha": "sha-1",
        "tree": ["a.md", "deleted.md", "old.md", "kept.md"],
        "changes": [
            {"filename": "deleted.md", "status": "removed", "sha": "1"},
            {
                "filename": "new.md",
                "previous_filename": "old.md",
                "status": "renamed",
                "sha": "2",
            },
        ],
        "downloads": [],
    }
    client = _repo_client(state)
    for sha, limit in (("sha-1", 1), ("sha-2", 10)):
        state["sha"] = sha
        monkeypatch.setattr(sync_module, "MAX_FILES_PER_SYNC", limit)
        result = await sync_module.sync_source(
            "kb", manager.get_github_sources("kb")[0], base_dir=str(tmp_path), client=client
        )
        assert result.ok is True

    assert state["downloads"] == ["a.md", "kept.md", "new.md"]

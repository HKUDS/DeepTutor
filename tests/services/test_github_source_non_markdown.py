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

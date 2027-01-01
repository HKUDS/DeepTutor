from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import typer
from typer.testing import CliRunner

from deeptutor_cli.kb import _collect_documents


def test_info_rejects_a_missing_knowledge_base(tmp_path: Path, monkeypatch) -> None:
    from deeptutor_cli import kb
    from deeptutor_cli.main import app

    manager = kb.KnowledgeBaseManager(base_dir=tmp_path)
    monkeypatch.setattr(kb, "_get_kb_manager", lambda: manager)

    result = CliRunner().invoke(app, ["kb", "info", "missing"])

    assert result.exit_code == 1, result.output
    assert "Knowledge base 'missing' not found" in result.stderr
    assert result.stdout == ""


def test_info_returns_json_for_a_connected_kb_without_a_local_folder(
    tmp_path: Path, monkeypatch
) -> None:
    from deeptutor_cli import kb
    from deeptutor_cli.main import app

    manager = kb.KnowledgeBaseManager(base_dir=tmp_path)
    manager.register_kiwix_kb("physics", "http://localhost:8080", "physics_en")
    monkeypatch.setattr(kb, "_get_kb_manager", lambda: manager)

    result = CliRunner().invoke(app, ["kb", "info", "physics"])

    assert result.exit_code == 0, result.output
    info = json.loads(result.stdout)
    assert info["name"] == "physics"
    assert info["is_default"] is True
    assert info["metadata"]["zim_name"] == "physics_en"


def test_search_prints_the_retrieved_text_literally(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from typer.testing import CliRunner

    from deeptutor.services.rag import provider_binding
    from deeptutor.tools import rag_tool
    from deeptutor_cli import kb
    from deeptutor_cli.main import app

    answer = "Explain [/INST] and [red]red[/red] :tada:"

    async def search(**kwargs):
        return {"answer": answer, "provider": "llamaindex"}

    manager = SimpleNamespace(base_dir=tmp_path, list_knowledge_bases=lambda: ["kb1"])
    monkeypatch.setattr(kb, "_get_kb_manager", lambda: manager)
    monkeypatch.setattr(provider_binding, "resolve_bound_provider", lambda *_args: "llamaindex")
    monkeypatch.setattr(rag_tool, "rag_search", search)

    result = CliRunner().invoke(app, ["kb", "search", "kb1", "prompt formats"])

    assert result.exit_code == 0, result.output
    assert answer in result.stdout


def test_collect_documents_from_directory_matches_uppercase_extensions(tmp_path: Path) -> None:
    docs_dir = tmp_path / "资料"
    docs_dir.mkdir()
    upper_pdf = docs_dir / "报告.PDF"
    upper_pdf.write_bytes(b"%PDF-1.4")
    nested = docs_dir / "nested"
    nested.mkdir()
    upper_md = nested / "README.MD"
    upper_md.write_text("hello", encoding="utf-8")

    collected = [Path(path).name for path in _collect_documents([], str(docs_dir))]

    assert collected == ["README.MD", "报告.PDF"]


def test_collect_documents_rejects_a_missing_doc_by_name(tmp_path: Path) -> None:
    # A mistyped --doc used to vanish silently, leaving only "Provide at least one
    # supported document" or, next to a valid file, a KB built without it.
    good = tmp_path / "notes.md"
    good.write_text("# Notes\n", encoding="utf-8")
    missing = tmp_path / "typo.md"

    for docs in ([str(missing)], [str(good), str(missing)]):
        with pytest.raises(typer.BadParameter, match=r"does not exist: .*typo\.md"):
            _collect_documents(docs, None)


def test_collect_documents_rejects_a_directory_passed_as_doc(tmp_path: Path) -> None:
    folder = tmp_path / "chapter"
    folder.mkdir()

    with pytest.raises(typer.BadParameter, match="not a file"):
        _collect_documents([str(folder)], None)


@pytest.mark.parametrize(
    "failure", [None, "github", "web", "github_error", "web_error", "zotero", "zotero_error"]
)
def test_sync_reports_failures_after_trying_all_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str | None
) -> None:
    from deeptutor.knowledge import zotero_sync as zotero
    from deeptutor.services.github_source import sync as github
    from deeptutor.services.web_source import sync as web
    from deeptutor_cli import kb
    from deeptutor_cli.main import app

    manager = SimpleNamespace(
        base_dir=tmp_path,
        list_knowledge_bases=lambda: ["notes"],
        get_github_sources=lambda name: [{"repo": "org/repo"}],
        get_web_sources=lambda name: [{"url": "https://example.org"}],
        get_zotero_sources=lambda name: [{"library_id": "123"}],
    )
    monkeypatch.setattr(kb, "_get_kb_manager", lambda: manager)
    message = "sync failed [/INST]"
    github_sync = AsyncMock(
        return_value=github.SyncResult(ok=failure != "github", error=message),
        side_effect=RuntimeError(message) if failure == "github_error" else None,
    )
    web_sync = AsyncMock(
        return_value=web.WebSyncResult(ok=failure != "web", error=message),
        side_effect=RuntimeError(message) if failure == "web_error" else None,
    )
    monkeypatch.setattr(github, "sync_source", github_sync)
    monkeypatch.setattr(web, "sync_source", web_sync)
    zotero_sync = AsyncMock(
        return_value=zotero.ZoteroSyncResult(ok=failure != "zotero", error=message),
        side_effect=RuntimeError(message) if failure == "zotero_error" else None,
    )
    monkeypatch.setattr(zotero, "sync_source", zotero_sync)

    result = CliRunner().invoke(app, ["kb", "sync", "notes"])

    github_sync.assert_awaited_once()
    web_sync.assert_awaited_once()
    zotero_sync.assert_awaited_once()
    assert result.exit_code == (1 if failure else 0), result.output
    if failure:
        label = "Error" if failure.endswith("_error") else "Failed"
        assert f"{label}: {message}" in result.output

from __future__ import annotations

from pathlib import Path

import pytest
import typer

from deeptutor_cli.kb import _collect_documents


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

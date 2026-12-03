"""Collision and rollback rules of ``deeptutor.knowledge.staging``."""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from deeptutor.knowledge import staging


def test_failed_metadata_copy_removes_the_new_file(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "src.md"
    source.write_bytes(b"content")
    dest = tmp_path / "raw" / "src.md"
    dest.parent.mkdir()

    def boom(*_args, **_kwargs):
        raise PermissionError("metadata not permitted")

    monkeypatch.setattr(shutil, "copystat", boom)

    with pytest.raises(PermissionError):
        staging.stage_source(source, dest)

    assert not dest.exists()
    assert list(dest.parent.iterdir()) == []


def test_sibling_name_stays_within_the_255_byte_limit() -> None:
    dest = Path("/kb/raw") / ("y" * 249 + ".pdf")  # 253 bytes
    sibling = staging.sibling_path(dest, 2)
    assert sibling.name.endswith(" (2).pdf")
    assert len(sibling.name.encode("utf-8")) <= 255


def test_taken_basename_is_skipped_even_where_the_path_is_free(tmp_path: Path) -> None:
    source = tmp_path / "src.md"
    source.write_bytes(b"new")
    dest = tmp_path / "raw" / "Week2" / "Notes.md"
    dest.parent.mkdir(parents=True)

    placed, copied = staging.stage_source(source, dest, taken_names={"Notes.md"})

    assert copied
    assert placed.name == "Notes (2).md"
    assert placed.read_bytes() == b"new"
    assert not dest.exists()


def test_basename_keyed_providers_match_the_rag_factory() -> None:
    from deeptutor.services.rag import factory

    assert staging.BASENAME_KEYED_PROVIDERS == {
        factory.LIGHTRAG_PROVIDER,
        factory.PAGEINDEX_PROVIDER,
        factory.PAGEINDEX_OSS_PROVIDER,
    }


def test_incremental_add_keeps_basenames_unique_for_lightrag(tmp_path: Path) -> None:
    from deeptutor.knowledge.add_documents import DocumentAdder

    adder = object.__new__(DocumentAdder)
    adder.kb_name = "kb"
    adder.raw_dir = tmp_path / "raw"
    adder.raw_dir.mkdir()
    adder.rag_provider = "lightrag"
    adder.get_ingested_hashes = lambda: {}
    root = tmp_path / "src"
    (root / "Week1").mkdir(parents=True)
    (root / "Week2").mkdir()
    (root / "Week1" / "Notes.md").write_text("one", encoding="utf-8")
    (root / "Week2" / "Notes.md").write_text("two", encoding="utf-8")

    staged = adder.add_documents(
        [str(root / "Week1" / "Notes.md"), str(root / "Week2" / "Notes.md")],
        source_root=root,
    )

    assert sorted(p.relative_to(adder.raw_dir).as_posix() for p in staged) == [
        "Week1/Notes.md",
        "Week2/Notes (2).md",
    ]

from __future__ import annotations

import json
from pathlib import Path, PureWindowsPath

from deeptutor.services.parsing import cache


def test_source_hash_keys_on_bytes_not_name(tmp_path: Path) -> None:
    a = tmp_path / "a.pdf"
    a.write_bytes(b"hello")
    b = tmp_path / "b.pdf"  # different name, same bytes
    b.write_bytes(b"hello")
    c = tmp_path / "c.pdf"
    c.write_bytes(b"world")
    assert cache.source_hash_from_path(a) == cache.source_hash_from_path(b)
    assert cache.source_hash_from_path(a) != cache.source_hash_from_path(c)


def test_reserve_lookup_manifest_roundtrip(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    assert cache.lookup(root, "h1", "s1") is None

    workdir = cache.reserve(root, "h1", "s1")
    (workdir / "doc.md").write_text("# hi", encoding="utf-8")
    # No manifest yet → still a miss (half-written dir never reads as ready).
    assert cache.lookup(root, "h1", "s1") is None

    cache.write_manifest(workdir, {"engine": "x"})
    assert cache.lookup(root, "h1", "s1") == workdir


def test_reserve_clears_stale_incomplete_dir(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    first = cache.reserve(root, "h", "s")
    (first / "junk.txt").write_text("partial", encoding="utf-8")
    # No manifest → next reserve wipes the incomplete dir.
    second = cache.reserve(root, "h", "s")
    assert second == first
    assert not (second / "junk.txt").exists()
    assert len(list(second.parent.glob(".s.failed-*/junk.txt"))) == 1


def test_truncated_manifest_never_marks_output_ready(tmp_path: Path) -> None:
    target = cache.reserve(tmp_path, "h", "s")
    (target / "manifest.json").write_text('{"created_at":', encoding="utf-8")
    assert cache.lookup(tmp_path, "h", "s") is None


def test_load_ir_reads_markdown_blocks_images(tmp_path: Path) -> None:
    workdir = tmp_path / "wd"
    workdir.mkdir()
    (workdir / "doc.md").write_text("# title", encoding="utf-8")
    (workdir / "doc_content_list.json").write_text(
        json.dumps([{"type": "text", "text": "t"}]), encoding="utf-8"
    )
    (workdir / "images").mkdir()

    markdown, blocks, asset_dir = cache.load_ir(workdir)
    assert markdown == "# title"
    assert blocks == [{"type": "text", "text": "t"}]
    assert asset_dir == workdir / "images"


def test_load_ir_absolutizes_relative_img_paths(tmp_path: Path) -> None:
    workdir = tmp_path / "wd"
    workdir.mkdir()
    (workdir / "doc.md").write_text("# title", encoding="utf-8")
    (workdir / "doc_content_list.json").write_text(
        json.dumps(
            [
                {"type": "image", "img_path": "images/fig1.png"},
                {"type": "table", "img_path": "images/tbl1.png"},
                {"type": "image", "img_path": "/abs/already.png"},
                {"type": "image", "img_path": ""},
                {"type": "image", "img_path": "../../etc/x.png"},
                {"type": "image", "img_path": 42},
                {"type": "text", "text": "t"},
            ]
        ),
        encoding="utf-8",
    )
    (workdir / "images").mkdir()

    _markdown, blocks, _asset_dir = cache.load_ir(workdir)
    assert blocks is not None
    assert blocks[0]["img_path"] == str(workdir / "images" / "fig1.png")
    assert blocks[1]["img_path"] == str(workdir / "images" / "tbl1.png")
    assert blocks[2]["img_path"] == "/abs/already.png"
    assert blocks[3]["img_path"] == ""
    # Traversal paths are never anchored into the cache dir.
    assert blocks[4]["img_path"] == "../../etc/x.png"
    # Non-str entries are skipped instead of exploding the whole list.
    assert blocks[5]["img_path"] == 42
    assert blocks[6] == {"type": "text", "text": "t"}


def test_img_paths_preserve_a_windows_root_without_a_drive(monkeypatch) -> None:
    monkeypatch.setattr(cache, "Path", PureWindowsPath)
    blocks = [{"img_path": "/abs/already.png"}, {"img_path": "images/fig1.png"}]
    cache._absolutize_img_paths(blocks, PureWindowsPath("D:/cache"))
    assert blocks == [{"img_path": "/abs/already.png"}, {"img_path": r"D:\cache\images\fig1.png"}]


def test_load_ir_markdown_only(tmp_path: Path) -> None:
    workdir = tmp_path / "wd"
    workdir.mkdir()
    (workdir / "doc.md").write_text("# only md", encoding="utf-8")
    markdown, blocks, asset_dir = cache.load_ir(workdir)
    assert markdown == "# only md"
    assert blocks is None
    assert asset_dir is None


def test_load_ir_handles_nested_auto_dir(tmp_path: Path) -> None:
    workdir = tmp_path / "wd"
    auto = workdir / "exam" / "auto"
    auto.mkdir(parents=True)
    (auto / "exam.md").write_text("# nested", encoding="utf-8")
    markdown, _blocks, _assets = cache.load_ir(workdir)
    assert markdown == "# nested"

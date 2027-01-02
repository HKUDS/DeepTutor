"""Wiring tests for safe ``.zip`` upload handling in the knowledge router.

The deep security guards live in ``tests/utils/test_archive_extractor.py``;
these check that ``_save_uploaded_files`` routes ``.zip`` uploads through the
safe extractor, registers only supported members, and never persists the
archive itself.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import zipfile

import pytest

pytest.importorskip("fastapi")
from fastapi import HTTPException, UploadFile

from deeptutor.api.routers import knowledge as knowledge_router
from deeptutor.api.routers.knowledge import UploadImportReport, _save_uploaded_files
from deeptutor.utils.document_validator import DocumentValidator

ALLOWED = {".txt", ".md", ".pdf", ".zip"}


@pytest.fixture(autouse=True)
def _disable_pocketbase(monkeypatch):
    monkeypatch.setattr("deeptutor.services.pocketbase_client.is_pocketbase_enabled", lambda: False)


def _zip_upload(filename: str, entries: list[tuple[str, bytes]]) -> UploadFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
    buf.seek(0)
    return UploadFile(filename=filename, file=buf)


def test_zip_upload_extracts_only_supported_members(tmp_path: Path) -> None:
    upload = _zip_upload(
        "bundle.zip",
        [
            ("notes.txt", b"hello"),
            ("paper.md", b"# title"),
            ("malware.exe", b"x"),  # disallowed -> skipped
            ("inner.zip", b"PK\x03\x04"),  # nested archive -> skipped
        ],
    )
    raw = tmp_path / "raw"
    raw.mkdir()

    names, paths = _save_uploaded_files([upload], raw, allowed_extensions=ALLOWED)

    assert sorted(names) == ["notes.txt", "paper.md"]
    assert (raw / "notes.txt").read_bytes() == b"hello"
    # The archive itself is never persisted or registered.
    assert not (raw / "bundle.zip").exists()
    assert all(not p.endswith(".zip") for p in paths)


def test_zip_upload_with_zip_slip_member_stays_in_target(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("../../escape.txt"), b"x")
        zf.writestr(zipfile.ZipInfo("/abs/rooted.txt"), b"z")
        zf.writestr("safe.txt", b"y")
    buf.seek(0)
    upload = UploadFile(filename="evil.zip", file=buf)
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    names, _ = _save_uploaded_files([upload], raw, allowed_extensions=ALLOWED, import_report=report)

    assert sorted(names) == ["abs/rooted.txt", "safe.txt"]
    assert not list(tmp_path.rglob("escape.txt"))  # refused, did not escape
    assert report.rejected == [{"file": "evil.zip/../../escape.txt", "reason": "Unsafe path"}]


def test_invalid_zip_is_rejected(tmp_path: Path) -> None:
    upload = UploadFile(filename="broken.zip", file=io.BytesIO(b"not a zip"))
    raw = tmp_path / "raw"
    raw.mkdir()

    with pytest.raises(HTTPException) as exc_info:
        _save_uploaded_files([upload], raw, allowed_extensions=ALLOWED)
    assert exc_info.value.status_code == 400


def test_zip_with_no_supported_members_is_rejected_with_the_reasons(tmp_path: Path) -> None:
    upload = _zip_upload("only-junk.zip", [("a.exe", b"x"), ("b.sh", b"y")])
    raw = tmp_path / "raw"
    raw.mkdir()

    with pytest.raises(HTTPException) as exc_info:
        _save_uploaded_files([upload], raw, allowed_extensions=ALLOWED)
    assert exc_info.value.status_code == 400
    detail = exc_info.value.detail
    assert "a.exe (Unsupported file type)" in detail
    assert "b.sh (Unsupported file type)" in detail


def test_zip_keeps_member_folders_like_a_folder_upload(tmp_path: Path) -> None:
    upload = _zip_upload(
        "course.zip",
        [
            ("Week1/Slides.pdf", b"w1 slides"),
            ("Week1/Uebung.pdf", b"w1 exercise"),
            ("Week2/Slides.pdf", b"w2 slides"),
            ("Week2\\Loesung.pdf", b"w2 solution"),  # Windows-made archive
        ],
    )
    raw = tmp_path / "raw"
    raw.mkdir()

    names, paths = _save_uploaded_files([upload], raw, allowed_extensions=ALLOWED)

    assert sorted(names) == [
        "Week1/Slides.pdf",
        "Week1/Uebung.pdf",
        "Week2/Loesung.pdf",
        "Week2/Slides.pdf",
    ]
    assert (raw / "Week2" / "Slides.pdf").read_bytes() == b"w2 slides"
    assert sorted(paths) == sorted(str(raw / name) for name in names)


def test_zip_inside_a_folder_lands_under_that_folder(tmp_path: Path) -> None:
    upload = _zip_upload("course.zip", [("Week1/Slides.pdf", b"s")])
    raw = tmp_path / "raw"
    raw.mkdir()

    names, _ = _save_uploaded_files(
        [upload],
        raw,
        allowed_extensions=ALLOWED,
        rel_paths=["Downloads/course.zip"],
        dest_subdir="Semester",
    )

    assert names == ["Semester/Downloads/Week1/Slides.pdf"]


def _course_zip() -> list[tuple[str, bytes]]:
    return [
        ("Week1/Slides.pdf", b"w1 slides"),
        ("Week2/Slides.pdf", b"w2 slides"),
        ("__MACOSX/Week1/._Slides.pdf", b"fork"),
        ("Week1/.DS_Store", b"ds"),
    ]


def test_reimporting_the_same_zip_skips_identical_files(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    _save_uploaded_files(
        [_zip_upload("course.zip", _course_zip())], raw, allowed_extensions=ALLOWED
    )
    before = {p: p.stat().st_mtime_ns for p in raw.rglob("*") if p.is_file()}
    report = UploadImportReport()

    names, paths = _save_uploaded_files(
        [_zip_upload("course.zip", _course_zip())],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert names == []  # nothing new was stored
    assert report.duplicates == ["Week1/Slides.pdf", "Week2/Slides.pdf"]
    assert report.renamed == [] and report.rejected == []  # OS junk is not reported
    # Identical files are still handed to indexing, which skips what it holds
    # by content hash and retries a copy whose earlier indexing failed.
    assert sorted(paths) == sorted(str(raw / name) for name in report.duplicates)
    assert {p: p.stat().st_mtime_ns for p in raw.rglob("*") if p.is_file()} == before


def test_changed_file_at_an_existing_path_is_kept_beside_the_original(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "Week1").mkdir(parents=True)
    (raw / "Week1" / "Slides.pdf").write_bytes(b"v1")
    report = UploadImportReport()
    entries = [("Week1/Slides.pdf", b"v2"), ("Week1/Uebung.pdf", b"new")]

    names, _ = _save_uploaded_files(
        [_zip_upload("course.zip", entries)],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    # Same rule as every other KB staging path: never replace a different
    # document; the newcomer takes a free sibling name and both are indexed.
    assert (raw / "Week1" / "Slides.pdf").read_bytes() == b"v1"
    assert (raw / "Week1" / "Slides (2).pdf").read_bytes() == b"v2"
    assert sorted(names) == ["Week1/Slides (2).pdf", "Week1/Uebung.pdf"]
    assert report.renamed == [
        {"path": "Week1/Slides (2).pdf", "conflicts_with": "Week1/Slides.pdf"}
    ]

    # Importing the same download again is a no-op, sibling included.
    again = UploadImportReport()
    names, _ = _save_uploaded_files(
        [_zip_upload("course.zip", entries)],
        raw,
        allowed_extensions=ALLOWED,
        import_report=again,
    )
    assert names == []
    assert again.duplicates == ["Week1/Slides (2).pdf", "Week1/Uebung.pdf"]
    assert again.renamed == []
    assert not (raw / "Week1" / "Slides (3).pdf").exists()


def test_unsupported_members_are_reported_not_silently_dropped(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    _save_uploaded_files(
        [_zip_upload("course.zip", [("Week1/Slides.pdf", b"s"), ("tools/setup.exe", b"x")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert report.rejected == [
        {"file": "course.zip/tools/setup.exe", "reason": "Unsupported file type"}
    ]


def test_failed_batch_removes_zip_members_but_keeps_existing_files(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "Week1").mkdir(parents=True)
    (raw / "Week1" / "Slides.pdf").write_bytes(b"v1")
    archive = _zip_upload("course.zip", [("Week1/Slides.pdf", b"v1"), ("Week2/new.pdf", b"n")])
    bad = UploadFile(filename="notes.exe", file=io.BytesIO(b"x"))

    with pytest.raises(HTTPException):
        _save_uploaded_files([archive, bad], raw, allowed_extensions=ALLOWED)

    assert (raw / "Week1" / "Slides.pdf").read_bytes() == b"v1"
    assert not (raw / "Week2" / "new.pdf").exists()


def test_oversize_archive_suggests_uploading_the_folder(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(DocumentValidator, "MAX_FILE_SIZE", 64)
    raw = tmp_path / "raw"
    raw.mkdir()
    upload = _zip_upload("course.zip", [("Week1/Slides.pdf", b"x" * 200)])

    with pytest.raises(HTTPException) as exc_info:
        _save_uploaded_files([upload], raw, allowed_extensions=ALLOWED)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail.count("upload the folder instead") == 1


def test_member_clashing_with_an_existing_file_is_reported_not_fatal(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "notes.md").write_bytes(b"a file, not a folder")
    report = UploadImportReport()

    names, _ = _save_uploaded_files(
        [_zip_upload("bundle.zip", [("notes.md/c.md", b"c"), ("Week1/ok.md", b"ok")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert names == ["Week1/ok.md"]
    assert [item["file"] for item in report.rejected] == ["bundle.zip/notes.md/c.md"]
    assert str(tmp_path) not in report.rejected[0]["reason"]
    assert (raw / "notes.md").read_bytes() == b"a file, not a folder"


def test_failed_batch_removes_folders_the_archive_created(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "Week1").mkdir(parents=True)
    archive = _zip_upload("course.zip", [("Week1/a.pdf", b"a"), ("Week2/Sub/b.pdf", b"b")])
    bad = UploadFile(filename="notes.exe", file=io.BytesIO(b"x"))

    with pytest.raises(HTTPException):
        _save_uploaded_files([archive, bad], raw, allowed_extensions=ALLOWED)

    assert sorted(p.relative_to(raw).as_posix() for p in raw.rglob("*")) == ["Week1"]


def test_member_under_a_symlinked_folder_never_leaves_the_kb(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "Week1").symlink_to(outside, target_is_directory=True)
    report = UploadImportReport()

    names, _ = _save_uploaded_files(
        [_zip_upload("course.zip", [("Week1/Slides.pdf", b"s"), ("Week2/ok.pdf", b"o")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert names == ["Week2/ok.pdf"]
    assert list(outside.iterdir()) == []
    assert report.rejected == [{"file": "course.zip/Week1/Slides.pdf", "reason": "Unsafe path"}]


def test_same_member_in_two_archives_of_one_batch_is_stored_once(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    names, paths = _save_uploaded_files(
        [
            _zip_upload("part1.zip", [("Week1/Slides.pdf", b"s")]),
            _zip_upload("part2.zip", [("Week1/Slides.pdf", b"s")]),
        ],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert names == ["Week1/Slides.pdf"]
    assert paths == [str(raw / "Week1" / "Slides.pdf")]
    assert report.duplicates == []  # not "already present": this upload wrote it


def test_rejected_reason_is_short(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    _save_uploaded_files(
        [_zip_upload("course.zip", [("ok.pdf", b"s"), ("setup.exe", b"x")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert report.rejected == [{"file": "course.zip/setup.exe", "reason": "Unsupported file type"}]


@pytest.mark.parametrize(
    "order",
    [["a.pdf", "a.pdf/x.pdf"], ["a.pdf/x.pdf", "a.pdf"]],
    ids=["file-first", "folder-first"],
)
def test_file_and_folder_with_one_name_reject_only_that_member(
    tmp_path: Path, order: list[str]
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    names, _ = _save_uploaded_files(
        [_zip_upload("course.zip", [(name, b"x") for name in order] + [("ok.md", b"ok")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert sorted(names) == sorted([order[0], "ok.md"])
    assert report.rejected == [
        {"file": f"course.zip/{order[1]}", "reason": "A file and a folder have the same name"}
    ]


def test_unexpected_os_error_never_leaks_the_server_path(monkeypatch, tmp_path: Path) -> None:
    def _fail(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied", "/srv/secret/tmpdir/a.pdf")

    monkeypatch.setattr("deeptutor.utils.archive_extractor.safe_extract_zip", _fail)
    raw = tmp_path / "raw"
    raw.mkdir()

    with pytest.raises(HTTPException) as exc_info:
        _save_uploaded_files(
            [_zip_upload("course.zip", [("a.pdf", b"a")])], raw, allowed_extensions=ALLOWED
        )

    assert exc_info.value.status_code == 400
    assert "/srv/secret" not in exc_info.value.detail
    assert "course.zip" in exc_info.value.detail


def test_a_member_that_cannot_be_stored_leaves_no_empty_folder(monkeypatch, tmp_path: Path) -> None:
    real_stage = knowledge_router.stage_source

    def _stage(source, dest, *args, **kwargs):
        if dest.name == "broken.pdf":
            raise OSError(28, "No space left on device", str(dest))
        return real_stage(source, dest, *args, **kwargs)

    monkeypatch.setattr(knowledge_router, "stage_source", _stage)
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    names, _ = _save_uploaded_files(
        [_zip_upload("course.zip", [("Week9/Sub/broken.pdf", b"b"), ("ok.md", b"ok")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert names == ["ok.md"]
    assert report.rejected == [
        {"file": "course.zip/Week9/Sub/broken.pdf", "reason": "Could not be stored"}
    ]
    assert not (raw / "Week9").exists()


def _direct(filename: str, data: bytes) -> UploadFile:
    return UploadFile(filename=filename, file=io.BytesIO(data))


def test_zip_member_then_direct_file_at_one_path_keeps_both(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    names, paths = _save_uploaded_files(
        [
            _zip_upload("course.zip", [("Week1/Notes.md", b"zipped")]),
            _direct("Notes.md", b"direct"),
        ],
        raw,
        allowed_extensions=ALLOWED,
        rel_paths=["", "Week1/Notes.md"],
        import_report=report,
    )

    assert sorted(names) == ["Week1/Notes (2).md", "Week1/Notes.md"]
    assert sorted(paths) == sorted(
        [str(raw / "Week1" / "Notes.md"), str(raw / "Week1" / "Notes (2).md")]
    )
    assert (raw / "Week1" / "Notes.md").read_bytes() == b"zipped"
    assert (raw / "Week1" / "Notes (2).md").read_bytes() == b"direct"
    assert report.renamed == [{"path": "Week1/Notes (2).md", "conflicts_with": "Week1/Notes.md"}]


def test_direct_file_then_zip_member_at_one_path_keeps_both(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    names, _ = _save_uploaded_files(
        [
            _direct("Notes.md", b"direct"),
            _zip_upload("course.zip", [("Week1/Notes.md", b"zipped")]),
        ],
        raw,
        allowed_extensions=ALLOWED,
        rel_paths=["Week1/Notes.md", ""],
        import_report=report,
    )

    assert sorted(names) == ["Week1/Notes (2).md", "Week1/Notes.md"]
    assert (raw / "Week1" / "Notes.md").read_bytes() == b"direct"
    assert (raw / "Week1" / "Notes (2).md").read_bytes() == b"zipped"
    assert report.renamed == [{"path": "Week1/Notes (2).md", "conflicts_with": "Week1/Notes.md"}]


def test_identical_file_already_stored_is_reported_once_across_archives(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "Week1").mkdir(parents=True)
    (raw / "Week1" / "Notes.md").write_bytes(b"same")
    report = UploadImportReport()

    names, paths = _save_uploaded_files(
        [
            _zip_upload("a.zip", [("Week1/Notes.md", b"same")]),
            _zip_upload("b.zip", [("Week1/Notes.md", b"same")]),
        ],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert names == []
    assert paths == [str(raw / "Week1" / "Notes.md")]
    assert report.duplicates == ["Week1/Notes.md"]
    assert report.rejected == []
    assert (raw / "Week1" / "Notes.md").read_bytes() == b"same"


def test_reimport_of_updated_253_byte_pdf_keeps_both_within_name_limit(tmp_path: Path) -> None:
    name = "x" * 249 + ".pdf"  # 253 bytes: a suffix of " (2)" would exceed 255
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / name).write_bytes(b"old version")
    report = UploadImportReport()

    names, _ = _save_uploaded_files(
        [_zip_upload("update.zip", [(name, b"new version")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert len(names) == 1
    stored = names[0]
    assert len(stored.encode("utf-8")) <= 255
    assert stored.endswith(" (2).pdf")
    assert (raw / name).read_bytes() == b"old version"
    assert (raw / stored).read_bytes() == b"new version"
    assert report.rejected == []


def test_direct_reimport_of_long_name_keeps_both_within_name_limit(tmp_path: Path) -> None:
    name = "x" * 249 + ".pdf"
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / name).write_bytes(b"old version")

    names, _ = _save_uploaded_files(
        [_direct(name, b"new version")], raw, allowed_extensions=ALLOWED
    )

    assert len(names) == 1
    assert len(names[0].encode("utf-8")) <= 255
    assert (raw / name).read_bytes() == b"old version"
    assert (raw / names[0]).read_bytes() == b"new version"


def test_zip_destination_lookup_failure_rejects_only_that_member(
    tmp_path: Path, monkeypatch
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    exists = Path.exists

    def checked_exists(path):
        if path == raw / "bad.md":
            raise OSError(f"Cannot access {path}")
        return exists(path)

    monkeypatch.setattr(Path, "exists", checked_exists)
    report = UploadImportReport()
    names, _ = _save_uploaded_files(
        [_zip_upload("course.zip", [("ok.md", b"ok"), ("bad.md", b"bad")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )
    assert names == ["ok.md"]
    assert (raw / "ok.md").read_bytes() == b"ok"
    assert report.rejected == [{"file": "course.zip/bad.md", "reason": "Could not be stored"}]


def test_zip_member_copy_failure_leaves_no_file_and_keeps_siblings(
    tmp_path: Path, monkeypatch
) -> None:
    import shutil as _shutil

    real_copystat = _shutil.copystat

    def failing_copystat(src, dst, *args, **kwargs):
        if Path(dst).name == "bad.md":
            raise PermissionError("cannot copy metadata")
        return real_copystat(src, dst, *args, **kwargs)

    monkeypatch.setattr("deeptutor.knowledge.staging.shutil.copystat", failing_copystat)
    raw = tmp_path / "raw"
    raw.mkdir()
    report = UploadImportReport()

    names, _ = _save_uploaded_files(
        [_zip_upload("course.zip", [("Week1/bad.md", b"x"), ("Week1/ok.md", b"ok")])],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )

    assert names == ["Week1/ok.md"]
    assert not (raw / "Week1" / "bad.md").exists()
    assert report.rejected == [{"file": "course.zip/Week1/bad.md", "reason": "Could not be stored"}]


def test_archive_and_direct_upload_report_the_same_stored_name(tmp_path: Path) -> None:
    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    (raw / "Notes.md").write_bytes(b"data")
    report = UploadImportReport()
    _, paths = _save_uploaded_files(
        [_zip_upload("course.zip", [("notes.md", b"data")]), _direct("notes.md", b"data")],
        raw,
        allowed_extensions=ALLOWED,
        import_report=report,
    )
    stored = sorted(p.name for p in raw.iterdir())
    assert [Path(p).name for p in paths] == [stored[-1]]
    assert report.duplicates == (["Notes.md"] if len(stored) == 1 else [])


@pytest.mark.parametrize("archive_first", [True, False])
def test_archive_and_direct_upload_share_collision_suffix(
    tmp_path: Path, archive_first: bool
) -> None:
    raw = tmp_path / "raw"
    (raw / "B").mkdir(parents=True)
    (raw / "Notes.md").write_bytes(b"old")
    (raw / "B/Notes (2).md").write_bytes(b"other")
    alias = (raw / "notes.md").exists()
    files = [_zip_upload("course.zip", [("notes.md", b"new")]), _direct("notes.md", b"new")]
    if not archive_first:
        files.reverse()

    names, paths = _save_uploaded_files(
        files, raw, allowed_extensions=ALLOWED, basename_unique=True
    )

    expected = "notes (3).md" if alias else "notes.md"
    assert names == [expected]
    assert paths == [str(raw / expected)]
    assert (raw / expected).read_bytes() == b"new"
    assert (raw / "Notes.md").read_bytes() == b"old"
    assert (raw / "B/Notes (2).md").read_bytes() == b"other"


def test_reimport_checks_existing_suffix_before_creating_normalized_copy(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "A").mkdir(parents=True)
    (raw / "B").mkdir()
    (raw / "A/U\u0308.md").write_bytes(b"old")
    (raw / "B/Ü.md").write_bytes(b"other")
    previous = raw / "A/Ü (2).md"
    previous.write_bytes(b"new")

    names, paths = _save_uploaded_files(
        [_direct("Ü.md", b"new")],
        raw,
        allowed_extensions=ALLOWED,
        dest_subdir="A",
        basename_unique=True,
    )
    assert names == []
    assert paths == [str(previous)]


def test_reimport_reuses_long_collision_name_from_previous_upload(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    requested = "Ü" + "x" * 247 + ".md"
    (raw / ("U\u0308" + "x" * 247 + ".md")).write_bytes(b"old")
    if not (raw / requested).exists():
        pytest.skip("Requires native Unicode aliases")
    previous = "Ü" + "x" * 246 + " (2).md"
    (raw / previous).write_bytes(b"new")

    names, paths = _save_uploaded_files(
        [_direct(requested, b"new"), _zip_upload("docs.zip", [(requested, b"new")])],
        raw,
        allowed_extensions=ALLOWED,
    )
    assert names == []
    assert paths == [str(raw / previous)]


@pytest.mark.parametrize("existing", [b"old", b"new"])
def test_collision_keeps_validated_extension(tmp_path: Path, existing: bytes) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "data.cſv").write_bytes(existing)
    alias = (raw / "data.csv").exists()
    names, paths = _save_uploaded_files(
        [_zip_upload("docs.zip", [("data.csv", b"new")]), _direct("data.csv", b"new")],
        raw,
        allowed_extensions={".csv", ".zip"},
    )
    expected = "data (2).csv" if alias else "data.csv"
    assert names == [expected]
    assert paths == [str(raw / expected)]


def test_reimport_distinct_unicode_aliases_scans_directory_once(
    tmp_path: Path, monkeypatch
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    stored = [f"U\u0308bung{i}.md" for i in range(20)]
    for name in stored:
        (raw / name).write_bytes(b"data")
    listdir = knowledge_router.os.listdir
    scans = 0

    def counted(path="."):
        nonlocal scans
        if path == raw:
            scans += 1
        return listdir(path)

    monkeypatch.setattr(knowledge_router.os, "listdir", counted)
    files = [_direct(f"Übung{i}.md", b"data") for i in range(len(stored))]
    names, paths = _save_uploaded_files(files, raw, allowed_extensions=ALLOWED)

    assert names == []
    assert paths == [str(raw / name) for name in stored]
    assert scans == 1


@pytest.fixture
def decomposing_raw(tmp_path: Path, monkeypatch) -> Path:
    import unicodedata

    from deeptutor.knowledge import staging

    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "U\u0308").mkdir()
    if not (raw / "Ü").exists():
        pytest.skip("Requires native Unicode aliases")

    mkdir = Path.mkdir
    copy_new = staging._copy_new

    def decomposing_mkdir(path, *args, **kwargs):
        return mkdir(path.with_name(unicodedata.normalize("NFD", path.name)), *args, **kwargs)

    def decomposing_copy(source, dest):
        copy_new(source, dest.with_name(unicodedata.normalize("NFD", dest.name)))

    monkeypatch.setattr(Path, "mkdir", decomposing_mkdir)
    monkeypatch.setattr(staging, "_copy_new", decomposing_copy)
    return raw


def test_created_paths_use_stored_spelling_on_decomposing_volume(decomposing_raw: Path) -> None:
    raw = decomposing_raw
    report = UploadImportReport()
    names, paths = _save_uploaded_files(
        [_direct("Übung.md", b"new"), _direct("Übung.md", b"new")],
        raw,
        allowed_extensions=ALLOWED,
        rel_paths=["Lösung/Übung.md"] * 2,
        import_report=report,
    )
    stored = "Lo\u0308sung/U\u0308bung.md"
    assert names == [stored]
    assert paths == [str(raw / stored)]
    assert report.renamed == []
    assert knowledge_router._resolve_raw_file_or_404(raw, stored, exact=True).is_file()


def test_decomposed_basenames_remain_unique_across_folders(decomposing_raw: Path) -> None:
    names, _ = _save_uploaded_files(
        [_direct("Übung.md", b"a"), _direct("Übung.md", b"b")],
        decomposing_raw,
        allowed_extensions=ALLOWED,
        rel_paths=["A/Übung.md", "B/Übung.md"],
        basename_unique=True,
    )
    assert names == ["A/U\u0308bung.md", "B/U\u0308bung (2).md"]


def test_move_into_new_decomposed_folder_returns_exact_path(decomposing_raw: Path) -> None:
    raw = decomposing_raw
    (raw / "doc.md").write_bytes(b"data")
    metadata = raw.parent / "metadata.json"
    metadata.write_text(json.dumps({"file_hashes": {"doc.md": "digest"}}), encoding="utf-8")
    result = knowledge_router._move_indexed_kb_file(
        raw.parent, knowledge_router.MoveFilePayload(source="doc.md", dest_folder="Lösung")
    )
    assert result["path"] == "Lo\u0308sung/doc.md"
    assert json.loads(metadata.read_text(encoding="utf-8"))["file_hashes"] == {
        result["path"]: "digest"
    }
    assert knowledge_router._resolve_raw_file_or_404(raw, result["path"], exact=True).is_file()


def test_batch_tracks_new_folder_and_file_case(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    names, paths = _save_uploaded_files(
        [_zip_upload("course.zip", [("Notes/A.md", b"data")]), _direct("a.md", b"data")],
        raw,
        allowed_extensions=ALLOWED,
        rel_paths=["", "notes/a.md"],
    )
    expected = ["Notes/A.md"]
    if not (raw / "notes").samefile(raw / "Notes"):
        expected.append("notes/a.md")
    assert names == expected
    assert paths == [str(raw / name) for name in expected]


@pytest.mark.parametrize("existing_alias", [False, True])
def test_folder_upload_reuses_directory_lookup(
    tmp_path: Path, monkeypatch, existing_alias: bool
) -> None:
    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    requested = "\u00dcbung" if existing_alias else "new"
    stored = "U\u0308bung" if existing_alias else "new"
    if existing_alias:
        (raw / stored).mkdir()
        if not (raw / requested).exists():
            pytest.skip("Requires a volume that resolves NFC and NFD as aliases")
    listdir = knowledge_router.os.listdir
    scans = 0

    def counted(path="."):
        nonlocal scans
        if path == raw:
            scans += 1
        return listdir(path)

    monkeypatch.setattr(knowledge_router.os, "listdir", counted)
    names = [f"doc{i}.md" for i in range(10)]
    _save_uploaded_files(
        [_direct(name, b"data") for name in names],
        raw,
        allowed_extensions=ALLOWED,
        rel_paths=[f"{requested}/{name}" for name in names],
    )
    assert scans == 1
    assert sorted(p.name for p in (raw / stored).iterdir()) == names


@pytest.fixture
def distinct_unicode_names(tmp_path: Path) -> bool:
    """Probe the test volume, since a mounted volume can differ from the host."""
    probe = tmp_path / "unicode-probe"
    probe.mkdir()
    (probe / "U\u0308bung").mkdir()
    return not (probe / "\u00dcbung").exists()


@pytest.fixture
def unicode_twins(distinct_unicode_names: bool) -> None:
    if not distinct_unicode_names:
        pytest.skip("Requires separate NFC and NFD directory entries")


def test_nfd_folder_on_disk_is_reused_for_nfc_upload_paths(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    nfd_folder = "U\u0308bung"  # "Übung" stored decomposed, as macOS writes it
    (raw / nfd_folder).mkdir(parents=True)
    (raw / nfd_folder / "old.md").write_bytes(b"old")
    nfc_folder = "\u00dcbung"

    _save_uploaded_files(
        [_zip_upload("course.zip", [(f"{nfc_folder}/new.md", b"new")])],
        raw,
        allowed_extensions=ALLOWED,
    )
    _save_uploaded_files(
        [_direct("again.md", b"again")],
        raw,
        allowed_extensions=ALLOWED,
        rel_paths=[f"{nfc_folder}/again.md"],
    )

    assert sorted(p.name for p in raw.iterdir()) == [nfd_folder]
    assert (raw / nfd_folder / "new.md").read_bytes() == b"new"
    assert (raw / nfd_folder / "again.md").read_bytes() == b"again"


def test_move_into_nfd_folder_named_in_nfc(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    nfd_folder = "U\u0308bung"
    (raw / nfd_folder).mkdir(parents=True)
    (raw / "old.md").write_bytes(b"old")

    result = knowledge_router._move_indexed_kb_file(
        kb_dir,
        knowledge_router.MoveFilePayload(source="old.md", dest_folder="\u00dcbung"),
    )

    assert result["status"] == "ok"
    assert (raw / nfd_folder / "old.md").read_bytes() == b"old"
    assert sorted(p.name for p in raw.iterdir()) == [nfd_folder]
    assert (raw / result["path"]).samefile(raw / nfd_folder / "old.md")
    assert result["path"] == f"{nfd_folder}/old.md"


def test_native_alias_wins_over_a_different_normalized_sibling(tmp_path: Path, monkeypatch) -> None:
    # Simulate case-insensitive, normalization-sensitive lookup on every platform.
    native, sibling, requested = "ÜBUNG", "U\u0308bung", "Übung"
    (tmp_path / requested).mkdir()
    monkeypatch.setattr(knowledge_router.os, "listdir", lambda _: [native, sibling])
    monkeypatch.setattr(Path, "samefile", lambda self, other: self.name == native)
    assert knowledge_router._existing_rel_path(tmp_path, requested) == native
    batch = knowledge_router._UploadBatch()
    assert knowledge_router._existing_rel_path(tmp_path, requested, batch=batch) == native


@pytest.mark.parametrize(
    ("stored", "requested"), [("Folder", "folder"), ("\u0390", "\u03aa\u0301")]
)
def test_move_destination_follows_volume_case_rules(
    tmp_path: Path, stored: str, requested: str
) -> None:
    raw = tmp_path / "raw"
    (raw / stored).mkdir(parents=True)
    (raw / "doc.md").write_bytes(b"data")
    expected = stored if (raw / requested).exists() else requested
    moved = knowledge_router._move_indexed_kb_file(
        tmp_path, knowledge_router.MoveFilePayload(source="doc.md", dest_folder=requested)
    )
    assert moved["path"] == f"{expected}/doc.md"
    assert knowledge_router._resolve_raw_file_or_404(raw, moved["path"], exact=True).is_file()


def test_resume_preexisting_move_with_alias_source(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "U\u0308bung.md").write_bytes(b"data")
    alias = "\u00dcbung.md"
    if not (raw / alias).exists():
        pytest.skip("An older client could only start this move on a volume accepting aliases")
    request = {"source": alias, "dest_folder": "dest"}
    journal = tmp_path / ".pending-raw-move.json"
    journal.write_text(
        json.dumps({"source": alias, "destination": f"dest/{alias}", "request": request}),
        encoding="utf-8",
    )
    result = knowledge_router._move_indexed_kb_file(
        tmp_path, knowledge_router.MoveFilePayload(**request)
    )
    assert (raw / result["path"]).read_bytes() == b"data"
    assert not journal.exists()


def test_move_source_must_be_spelled_exactly(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    nfd_folder = "U\u0308bung"
    (raw / nfd_folder).mkdir(parents=True)
    (raw / nfd_folder / "old.md").write_bytes(b"old")

    with pytest.raises(HTTPException) as exc:
        knowledge_router._move_indexed_kb_file(
            kb_dir,
            knowledge_router.MoveFilePayload(source="\u00dcbung/old.md", dest_folder=""),
        )

    assert exc.value.status_code == 404
    assert (raw / nfd_folder / "old.md").read_bytes() == b"old"


@pytest.mark.usefixtures("unicode_twins")
def test_upload_prefers_exact_unicode_destination(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    nfd, nfc = "U\u0308bung", "\u00dcbung"
    for folder in (nfd, nfc):
        (raw / folder).mkdir(parents=True)
    _save_uploaded_files(
        [_direct("doc.md", b"data")], raw, allowed_extensions=ALLOWED, dest_subdir=nfd
    )
    assert (raw / nfd / "doc.md").read_bytes() == b"data"
    assert not (raw / nfc / "doc.md").exists()


@pytest.mark.usefixtures("unicode_twins")
def test_create_folder_prefers_exact_unicode_parent(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    raw = tmp_path / "kb" / "raw"
    nfd, nfc = "U\u0308bung", "\u00dcbung"
    for folder in (nfd, nfc):
        (raw / folder).mkdir(parents=True)

    class Manager:
        def get_knowledge_base_path(self, _name):
            return raw.parent

    monkeypatch.setattr(knowledge_router, "_writable_kb", lambda name: (Manager(), name, tmp_path))
    monkeypatch.setattr(knowledge_router, "_load_kb_entry_or_404", lambda *_: {})
    monkeypatch.setattr(knowledge_router, "_assert_kb_writable_or_409", lambda *_: None)
    result = asyncio.run(
        knowledge_router.create_kb_folder(
            "kb", knowledge_router.CreateFolderPayload(path=f"{nfd}/new")
        )
    )
    assert result["path"] == f"{nfd}/new"
    assert (raw / nfd / "new").is_dir()
    assert not (raw / nfc / "new").exists()


@pytest.mark.usefixtures("unicode_twins")
def test_move_prefers_exact_unicode_source_and_destination(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    nfd = "U\u0308bung"
    nfc = "\u00dcbung"
    for folder, contents in ((nfd, b"nfd"), (nfc, b"nfc")):
        (raw / folder).mkdir(parents=True)
        (raw / folder / "old.md").write_bytes(contents)
        (raw / folder / "dest").mkdir()

    knowledge_router._move_indexed_kb_file(
        kb_dir, knowledge_router.MoveFilePayload(source=f"{nfd}/old.md", dest_folder=f"{nfd}/dest")
    )

    assert (raw / nfd / "dest" / "old.md").read_bytes() == b"nfd"
    assert (raw / nfc / "old.md").read_bytes() == b"nfc"


@pytest.mark.usefixtures("unicode_twins")
def test_resume_move_uses_recorded_exact_unicode_paths(tmp_path: Path, monkeypatch) -> None:
    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    nfd, nfc = "U\u0308bung", "\u00dcbung"
    for folder in (nfd, nfc):
        (raw / folder).mkdir(parents=True)
    (raw / nfd / "old.md").write_bytes(b"nfd")
    (raw / nfc / "old.md").write_bytes(b"nfc")
    original = knowledge_router.relocate_raw_document_metadata
    monkeypatch.setattr(
        knowledge_router,
        "relocate_raw_document_metadata",
        lambda *_: (_ for _ in ()).throw(RuntimeError("interrupted")),
    )
    payload = knowledge_router.MoveFilePayload(source=nfd, dest_folder="dest")
    with pytest.raises(RuntimeError, match="interrupted"):
        knowledge_router._move_indexed_kb_file(kb_dir, payload)
    monkeypatch.setattr(knowledge_router, "relocate_raw_document_metadata", original)
    knowledge_router._move_indexed_kb_file(kb_dir, payload)
    assert (raw / "dest" / nfd / "old.md").read_bytes() == b"nfd"
    assert (raw / nfc / "old.md").read_bytes() == b"nfc"


def _race_upload_worker(raw, first, staged, release, started, done, results):
    try:
        if first:
            original = knowledge_router._save_zip_archive

            def pause_after_first(*args, **kwargs):
                result = original(*args, **kwargs)
                staged.set()
                if not release.wait(15):
                    raise RuntimeError("timed out waiting for release")
                return result

            knowledge_router._save_zip_archive = pause_after_first
            files = [
                _zip_upload("valid.zip", [("one/doc.md", b"data")]),
                _direct("bad.zip", b"invalid"),
            ]
        else:
            files = [_zip_upload("valid.zip", [("one/doc.md", b"data")])]
        started.set()
        _, paths = _save_uploaded_files(files, Path(raw), allowed_extensions=ALLOWED)
        results.put((first, "ok", paths))
    except Exception as exc:
        results.put((first, type(exc).__name__, []))
    finally:
        done.set()


def test_resume_move_with_normalized_fallback_uses_journal_paths(
    tmp_path: Path, monkeypatch, distinct_unicode_names: bool
) -> None:
    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    nfd, nfc = "U\u0308bung", "\u00dcbung"
    (raw / nfd).mkdir(parents=True)
    (raw / "doc.md").write_bytes(b"data")
    original = knowledge_router.relocate_raw_document_metadata

    def fail(*_args):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(knowledge_router, "relocate_raw_document_metadata", fail)
    payload = knowledge_router.MoveFilePayload(source="doc.md", dest_folder=nfc)
    with pytest.raises(RuntimeError, match="interrupted"):
        knowledge_router._move_indexed_kb_file(kb_dir, payload)
    journal = kb_dir / ".pending-raw-move.json"
    recorded = json.loads(journal.read_text(encoding="utf-8"))["destination"]
    if distinct_unicode_names:
        (raw / nfc).mkdir()
    monkeypatch.setattr(knowledge_router, "relocate_raw_document_metadata", original)
    result = knowledge_router._move_indexed_kb_file(kb_dir, payload)
    assert result["path"] == recorded
    assert not journal.exists()
    assert (raw / recorded).samefile(raw / nfd / "doc.md")
    assert (raw / nfd / "doc.md").read_bytes() == b"data"
    assert recorded == f"{nfd}/doc.md"
    if distinct_unicode_names:
        assert not any((raw / nfc).iterdir())


def test_read_lookup_prefers_exact_then_unique_unicode_fallback(
    tmp_path: Path, distinct_unicode_names: bool
) -> None:
    raw = tmp_path / "raw"
    nfd, nfc = "U\u0308bung", "\u00dcbung"
    (raw / nfd).mkdir(parents=True)
    (raw / nfd / "doc.md").write_bytes(b"nfd")
    assert knowledge_router._resolve_raw_file_or_404(raw, f"{nfc}/doc.md").read_bytes() == b"nfd"
    with pytest.raises(HTTPException) as exc:
        knowledge_router._resolve_raw_file_or_404(raw, f"{nfc}/doc.md", exact=True)
    assert exc.value.status_code == 404
    if not distinct_unicode_names:
        exact = knowledge_router._resolve_raw_file_or_404(raw, f"{nfd}/doc.md", exact=True)
        assert exact.samefile(raw / nfc / "doc.md")
        return
    (raw / nfc).mkdir()
    (raw / nfc / "doc.md").write_bytes(b"nfc")
    assert knowledge_router._resolve_raw_file_or_404(raw, f"{nfd}/doc.md").read_bytes() == b"nfd"
    assert knowledge_router._resolve_raw_file_or_404(raw, f"{nfc}/doc.md").read_bytes() == b"nfc"


def _unicode_twin_client(tmp_path: Path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    kb_dir = tmp_path / "course"

    class Manager:
        base_dir = tmp_path

        def get_knowledge_base_path(self, _name):
            return kb_dir

    monkeypatch.setattr(knowledge_router, "_writable_kb", lambda name: (Manager(), name, tmp_path))
    monkeypatch.setattr(knowledge_router, "_load_kb_entry_or_404", lambda *_: {})
    monkeypatch.setattr(knowledge_router, "_assert_kb_writable_or_409", lambda *_: None)
    app = FastAPI()
    app.include_router(knowledge_router.router, prefix="/api")
    return TestClient(app), kb_dir / "raw"


@pytest.mark.parametrize("operation", ["move", "delete"])
def test_unicode_alias_mutation_keeps_hashes_in_sync(
    tmp_path: Path, monkeypatch, operation: str
) -> None:
    client, raw = _unicode_twin_client(tmp_path, monkeypatch)
    nfd, nfc = "U\u0308bung.md", "\u00dcbung.md"
    raw.mkdir(parents=True)
    (raw / nfd).write_bytes(b"data")
    metadata = raw.parent / "metadata.json"
    original = {nfd: "digest"}
    metadata.write_text(json.dumps({"file_hashes": original}), encoding="utf-8")

    url = "/api/knowledge-bases/course/files"
    if operation == "move":
        response = client.post(f"{url}/move", json={"source": nfc, "dest_folder": "dest"})
    else:
        response = client.delete(f"{url}/{nfc}")

    hashes = json.loads(metadata.read_text(encoding="utf-8"))["file_hashes"]
    assert response.status_code == 404
    assert (raw / nfd).read_bytes() == b"data"
    assert hashes == original


def test_delete_requires_exact_path_case(tmp_path: Path, monkeypatch) -> None:
    client, raw = _unicode_twin_client(tmp_path, monkeypatch)
    stored = raw / "Notes" / "a.pdf"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"data")
    metadata = raw.parent / "metadata.json"
    hashes = {"Notes/a.pdf": "digest"}
    metadata.write_text(json.dumps({"file_hashes": hashes}), encoding="utf-8")

    url = "/api/knowledge-bases/course/files"
    for alias in ("notes/a.pdf", "Notes/A.pdf"):
        assert client.delete(f"{url}/{alias}").status_code == 404
        assert stored.read_bytes() == b"data"
        assert json.loads(metadata.read_text(encoding="utf-8"))["file_hashes"] == hashes

    assert client.delete(f"{url}/Notes/a.pdf").status_code == 200
    assert not stored.exists()
    assert json.loads(metadata.read_text(encoding="utf-8"))["file_hashes"] == {}


def test_move_then_delete_uses_stored_unicode_path(tmp_path: Path, monkeypatch) -> None:
    client, raw = _unicode_twin_client(tmp_path, monkeypatch)
    nfd, nfc = "U\u0308bung", "\u00dcbung"
    (raw / nfd).mkdir(parents=True)
    (raw / "doc.md").write_bytes(b"data")
    metadata = raw.parent / "metadata.json"
    metadata.write_text(json.dumps({"file_hashes": {"doc.md": "digest"}}), encoding="utf-8")
    url = "/api/knowledge-bases/course/files"
    moved = client.post(f"{url}/move", json={"source": "doc.md", "dest_folder": nfc})
    assert moved.status_code == 200
    stored = next(raw.rglob("doc.md")).relative_to(raw).as_posix()
    assert moved.json()["path"] == stored == f"{nfd}/doc.md"
    assert json.loads(metadata.read_text(encoding="utf-8"))["file_hashes"] == {stored: "digest"}

    deleted = client.delete(f"{url}/{stored}")
    assert deleted.status_code == 200
    assert deleted.json()["was_indexed"] is True
    assert not (raw / stored).exists()
    assert json.loads(metadata.read_text(encoding="utf-8"))["file_hashes"] == {}


def test_repeated_delete_preserves_sibling(
    tmp_path: Path, monkeypatch, distinct_unicode_names: bool
) -> None:
    client, raw = _unicode_twin_client(tmp_path, monkeypatch)
    nfd, nfc = "U\u0308bung.md", "\u00dcbung.md"
    raw.mkdir(parents=True)
    (raw / nfd).write_bytes(b"nfd")
    # Use the canonical twin as the bystander whenever the volume permits it.
    other = raw / (nfc if distinct_unicode_names else "other.md")
    other.write_bytes(b"other")

    first = client.delete("/api/knowledge-bases/course/files/U%CC%88bung.md")
    retry = client.delete("/api/knowledge-bases/course/files/U%CC%88bung.md")

    assert first.status_code == 200
    assert retry.status_code == 404
    assert not (raw / nfd).exists()
    assert other.read_bytes() == b"other"


@pytest.mark.parametrize("kind", ["file", "folder"])
def test_repeated_move_preserves_sibling(
    tmp_path: Path, monkeypatch, kind: str, distinct_unicode_names: bool
) -> None:
    client, raw = _unicode_twin_client(tmp_path, monkeypatch)
    nfd, nfc = "U\u0308bung", "\u00dcbung"
    (raw / "dest").mkdir(parents=True)
    sibling = nfc if distinct_unicode_names else "other"
    for name, data in ((nfd, b"nfd"), (sibling, b"other")):
        if kind == "file":
            (raw / f"{name}.md").write_bytes(data)
        else:
            (raw / name).mkdir()
            (raw / name / "doc.md").write_bytes(data)
    source = f"{nfd}.md" if kind == "file" else nfd
    other = raw / (f"{sibling}.md" if kind == "file" else f"{sibling}/doc.md")
    body = {"source": source, "dest_folder": "dest"}

    first = client.post("/api/knowledge-bases/course/files/move", json=body)
    retry = client.post("/api/knowledge-bases/course/files/move", json=body)

    assert first.status_code == 200
    assert first.json()["path"] == f"dest/{source}"
    assert retry.status_code == 404
    moved = raw / "dest" / (source if kind == "file" else f"{source}/doc.md")
    assert moved.read_bytes() == b"nfd"
    assert other.read_bytes() == b"other"
    assert sorted(p.name for p in (raw / "dest").iterdir()) == [source]


def test_move_preserves_leading_space_filename_and_sibling(tmp_path: Path, monkeypatch) -> None:
    client, raw = _unicode_twin_client(tmp_path, monkeypatch)
    raw.mkdir(parents=True)
    uploaded_names, _ = _save_uploaded_files(
        [_direct("a.md", b"alpha ordinary"), _direct(" a.md", b"beta leading space")],
        raw,
        allowed_extensions=ALLOWED,
    )
    assert uploaded_names == ["a.md", " a.md"]

    metadata = raw.parent / "metadata.json"
    metadata.write_text(
        json.dumps({"file_hashes": {"a.md": "hash-a", " a.md": "hash-space-a"}}),
        encoding="utf-8",
    )

    first = client.post(
        "/api/knowledge-bases/course/files/move",
        json={"source": " a.md", "dest_folder": "dest"},
    )
    assert first.status_code == 200
    assert first.json()["path"] == "dest/ a.md"
    assert (raw / "a.md").read_bytes() == b"alpha ordinary"
    assert not (raw / " a.md").exists()
    assert (raw / "dest" / " a.md").read_bytes() == b"beta leading space"
    assert not (raw / "dest" / "a.md").exists()
    assert json.loads(metadata.read_text(encoding="utf-8"))["file_hashes"] == {
        "a.md": "hash-a",
        "dest/ a.md": "hash-space-a",
    }

    # Repeating the move after " a.md" is gone must fail rather than move "a.md".
    retry = client.post(
        "/api/knowledge-bases/course/files/move",
        json={"source": " a.md", "dest_folder": "dest"},
    )
    assert retry.status_code == 404
    assert (raw / "a.md").read_bytes() == b"alpha ordinary"
    assert not (raw / "dest" / "a.md").exists()


@pytest.mark.parametrize("source", [" a.md", "a" * 253 + ".md"], ids=["leading-space", "overlong"])
def test_move_missing_exact_source_does_not_move_sibling(
    tmp_path: Path, monkeypatch, source: str
) -> None:
    client, raw = _unicode_twin_client(tmp_path, monkeypatch)
    raw.mkdir(parents=True)
    (raw / "a.md").write_bytes(b"alpha ordinary")

    response = client.post(
        "/api/knowledge-bases/course/files/move",
        json={"source": source, "dest_folder": "dest"},
    )

    assert response.status_code == 404
    assert (raw / "a.md").read_bytes() == b"alpha ordinary"
    assert not (raw / "dest").exists()


def test_move_nested_leading_space_and_resume_preserves_sibling(
    tmp_path: Path, monkeypatch
) -> None:
    kb_dir = tmp_path / "kb"
    raw = kb_dir / "raw"
    (raw / "sub").mkdir(parents=True)
    (raw / "sub" / "a.md").write_bytes(b"alpha ordinary")
    (raw / "sub" / " a.md").write_bytes(b"beta leading space")
    metadata = kb_dir / "metadata.json"
    metadata.write_text(
        json.dumps({"file_hashes": {"sub/a.md": "hash-a", "sub/ a.md": "hash-space-a"}}),
        encoding="utf-8",
    )

    original = knowledge_router.relocate_raw_document_metadata
    monkeypatch.setattr(
        knowledge_router,
        "relocate_raw_document_metadata",
        lambda *_: (_ for _ in ()).throw(RuntimeError("interrupted")),
    )
    payload = knowledge_router.MoveFilePayload(source="sub/ a.md", dest_folder="dest")
    with pytest.raises(RuntimeError, match="interrupted"):
        knowledge_router._move_indexed_kb_file(kb_dir, payload)

    assert (raw / "dest" / " a.md").read_bytes() == b"beta leading space"
    assert (raw / "sub" / "a.md").read_bytes() == b"alpha ordinary"

    # A move of the trimmed sibling must not hijack the pending move journal.
    monkeypatch.setattr(knowledge_router, "relocate_raw_document_metadata", original)
    with pytest.raises(HTTPException) as conflict:
        knowledge_router._move_indexed_kb_file(
            kb_dir,
            knowledge_router.MoveFilePayload(source="sub/a.md", dest_folder="dest"),
        )
    assert conflict.value.status_code == 409

    resumed = knowledge_router._move_indexed_kb_file(kb_dir, payload)
    assert resumed == {"status": "ok", "path": "dest/ a.md"}
    assert not (kb_dir / ".pending-raw-move.json").exists()
    assert (raw / "sub" / "a.md").read_bytes() == b"alpha ordinary"
    assert (raw / "dest" / " a.md").read_bytes() == b"beta leading space"
    assert json.loads(metadata.read_text(encoding="utf-8"))["file_hashes"] == {
        "sub/a.md": "hash-a",
        "dest/ a.md": "hash-space-a",
    }


@pytest.mark.parametrize(
    "bad_source",
    ["", "   ", "/", ".", "../a.md", "sub/../ a.md", " .. ", "sub/   /a.md", "a\x00.md"],
)
def test_move_rejects_unsafe_or_empty_source_paths(
    tmp_path: Path, monkeypatch, bad_source: str
) -> None:
    client, raw = _unicode_twin_client(tmp_path, monkeypatch)
    raw.mkdir(parents=True)
    (raw / "a.md").write_bytes(b"alpha")

    response = client.post(
        "/api/knowledge-bases/course/files/move",
        json={"source": bad_source, "dest_folder": "dest"},
    )

    assert response.status_code == 400
    assert (raw / "a.md").read_bytes() == b"alpha"


def test_rollback_does_not_remove_other_process_upload(tmp_path: Path) -> None:
    import multiprocessing

    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("requires fork to coordinate the test upload hooks")
    ctx = multiprocessing.get_context("fork")
    staged, release, started_a, started_b, done_a, done_b = [ctx.Event() for _ in range(6)]
    results = ctx.Queue()
    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    a = ctx.Process(
        target=_race_upload_worker, args=(raw, True, staged, release, started_a, done_a, results)
    )
    b = ctx.Process(
        target=_race_upload_worker, args=(raw, False, staged, release, started_b, done_b, results)
    )
    try:
        a.start()
        assert staged.wait(15)
        assert (raw / "one" / "doc.md").is_file()
        b.start()
        assert started_b.wait(15)
        assert not done_b.wait(1), "second process adopted an uncommitted file"
    finally:
        release.set()
        a.join(20)
        if b.pid:
            b.join(20)
        for process in (a, b):
            if process.is_alive():
                process.terminate()
                process.join()
    assert done_a.is_set() and done_b.is_set()
    outcome = {entry[0]: entry for entry in (results.get(timeout=5), results.get(timeout=5))}
    assert outcome[True][1] == "HTTPException"
    assert outcome[False][1] == "ok"
    assert len(outcome[False][2]) == 1
    assert Path(outcome[False][2][0]).read_bytes() == b"data"


def test_initial_copy_waits_for_raw_staging_lock(tmp_path: Path) -> None:
    import threading

    from deeptutor.knowledge.initializer import KnowledgeBaseInitializer

    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    source = tmp_path / "source.md"
    source.write_bytes(b"data")
    initializer = KnowledgeBaseInitializer.__new__(KnowledgeBaseInitializer)
    initializer.raw_dir = raw
    done = threading.Event()
    result = []

    def copy():
        result.extend(initializer.copy_documents([str(source)]))
        done.set()

    with knowledge_router._kb_upload_lock(raw):
        worker = threading.Thread(target=copy)
        worker.start()
        assert not done.wait(0.5)
    worker.join(timeout=10)
    assert done.is_set()
    assert Path(result[0]).read_bytes() == b"data"


def test_folder_sync_waits_for_raw_staging_lock(tmp_path: Path) -> None:
    import threading

    from deeptutor.knowledge.add_documents import DocumentAdder

    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    source = tmp_path / "source.md"
    source.write_bytes(b"data")
    adder = DocumentAdder.__new__(DocumentAdder)
    adder.raw_dir = raw
    adder.metadata_file = tmp_path / "kb" / "metadata.json"
    adder.kb_name = "kb"
    adder.rag_provider = "lightrag"
    done = threading.Event()
    result = []

    def sync():
        result.extend(adder.add_documents([str(source)]))
        done.set()

    with knowledge_router._kb_upload_lock(raw):
        worker = threading.Thread(target=sync)
        worker.start()
        assert not done.wait(0.5)
    worker.join(timeout=10)
    assert done.is_set()
    assert result[0].read_bytes() == b"data"


def test_forked_process_does_not_inherit_reentrant_lock_ownership(tmp_path: Path) -> None:
    import multiprocessing

    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("fork is unavailable")
    ctx = multiprocessing.get_context("fork")
    acquired = ctx.Event()
    raw = tmp_path / "kb" / "raw"

    def acquire():
        with knowledge_router._kb_upload_lock(raw):
            acquired.set()

    with knowledge_router._kb_upload_lock(raw):
        child = ctx.Process(target=acquire)
        child.start()
        assert not acquired.wait(0.5)
    child.join(10)
    if child.is_alive():
        child.terminate()
        child.join()
        pytest.fail("child failed to acquire released lock")
    assert child.exitcode == 0 and acquired.is_set()


def test_nested_raw_staging_lock_does_not_deadlock(tmp_path: Path) -> None:
    import multiprocessing

    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("fork is unavailable")
    ctx = multiprocessing.get_context("fork")

    def nested():
        with knowledge_router._kb_upload_lock(tmp_path / "raw"):
            with knowledge_router._kb_upload_lock(tmp_path / "raw"):
                pass

    process = ctx.Process(target=nested)
    process.start()
    process.join(3)
    if process.is_alive():
        process.terminate()
        process.join()
        pytest.fail("nested lock deadlocked")
    assert process.exitcode == 0


def test_move_waits_for_upload_rollback(tmp_path: Path, monkeypatch) -> None:
    import threading

    raw = tmp_path / "kb" / "raw"
    (raw / "src").mkdir(parents=True)
    (raw / "dst").mkdir()
    (raw / "src" / "doc.md").write_bytes(b"committed")
    staged, release, done = threading.Event(), threading.Event(), threading.Event()
    original = knowledge_router._save_zip_archive

    def pause(*args, **kwargs):
        result = original(*args, **kwargs)
        staged.set()
        assert release.wait(10)
        return result

    monkeypatch.setattr(knowledge_router, "_save_zip_archive", pause)

    def upload():
        with pytest.raises(HTTPException):
            _save_uploaded_files(
                [
                    _zip_upload("valid.zip", [("dst/doc.md", b"pending")]),
                    _direct("bad.zip", b"bad"),
                ],
                raw,
                allowed_extensions=ALLOWED,
            )

    result = []

    def move():
        try:
            result.append(
                knowledge_router._move_kb_file_with_ownership(
                    raw.parent,
                    knowledge_router.MoveFilePayload(source="src/doc.md", dest_folder="dst"),
                )
            )
        except Exception as exc:
            result.append(exc)
        finally:
            done.set()

    a = threading.Thread(target=upload)
    b = threading.Thread(target=move)
    a.start()
    try:
        assert staged.wait(10)
        b.start()
        assert not done.wait(0.5)
    finally:
        release.set()
        a.join(10)
        if b.ident:
            b.join(10)
    assert done.is_set() and isinstance(result[0], dict), result
    assert (raw / "dst" / "doc.md").read_bytes() == b"committed"


def test_delete_waits_for_upload_rollback(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    import threading

    raw = tmp_path / "kb" / "raw"
    raw.mkdir(parents=True)
    staged, release, done = threading.Event(), threading.Event(), threading.Event()
    original = knowledge_router._save_zip_archive

    def pause(*args, **kwargs):
        result = original(*args, **kwargs)
        staged.set()
        assert release.wait(10)
        return result

    monkeypatch.setattr(knowledge_router, "_save_zip_archive", pause)

    class Manager:
        base_dir = tmp_path

        def get_knowledge_base_path(self, _):
            return raw.parent

    monkeypatch.setattr(knowledge_router, "_writable_kb", lambda name: (Manager(), name, tmp_path))
    monkeypatch.setattr(knowledge_router, "_load_kb_entry_or_404", lambda *_: {})
    monkeypatch.setattr(knowledge_router, "_assert_kb_writable_or_409", lambda *_: None)

    def upload():
        with pytest.raises(HTTPException):
            _save_uploaded_files(
                [
                    _zip_upload("valid.zip", [("dst/doc.md", b"pending")]),
                    _direct("bad.zip", b"bad"),
                ],
                raw,
                allowed_extensions=ALLOWED,
            )

    result = []

    def delete():
        try:
            result.append(asyncio.run(knowledge_router.delete_kb_file("kb", "dst/doc.md")))
        except Exception as exc:
            result.append(exc)
        finally:
            done.set()

    a, b = threading.Thread(target=upload), threading.Thread(target=delete)
    a.start()
    try:
        assert staged.wait(10)
        b.start()
        assert not done.wait(0.5)
    finally:
        release.set()
        a.join(10)
        if b.ident:
            b.join(10)
    assert done.is_set() and isinstance(result[0], HTTPException)
    assert result[0].status_code == 404


def test_upload_lock_blocks_a_second_batch_until_the_first_commits(tmp_path: Path) -> None:
    import threading

    raw = tmp_path / "raw"
    raw.mkdir()
    done = threading.Event()

    def second_batch() -> None:
        _save_uploaded_files([_direct("b.md", b"b")], raw, allowed_extensions=ALLOWED)
        done.set()

    with knowledge_router._kb_upload_lock(raw):
        worker = threading.Thread(target=second_batch)
        worker.start()
        assert not done.wait(0.3)  # still waiting: the first batch holds the KB
        assert not (raw / "b.md").exists()
    worker.join(timeout=10)
    assert done.is_set()
    assert (raw / "b.md").read_bytes() == b"b"


@pytest.mark.parametrize("second", ["Notes.md", "notes.md"])
def test_basename_keyed_engine_gets_unique_basenames_and_lightrag_stages_both(
    tmp_path: Path, monkeypatch, second: str
) -> None:
    from deeptutor.services.parsing.types import ParsedDocument
    from deeptutor.services.rag.pipelines.lightrag import config
    from deeptutor.services.rag.pipelines.lightrag.pipeline import LightRagPipeline

    class ParseService:
        def parse(self, path):
            return ParsedDocument(
                markdown=Path(path).read_text(encoding="utf-8"),
                engine="text_only",
                source_hash="h",
                parser_signature="s",
            )

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", ParseService)
    monkeypatch.setattr(config, "vision_model_available", lambda: False)

    raw = tmp_path / "raw"
    raw.mkdir()
    _, paths = _save_uploaded_files(
        [
            _zip_upload(
                "course.zip",
                [("Week1/Notes.md", b"first week"), (f"Week2/{second}", b"second week")],
            )
        ],
        raw,
        allowed_extensions=ALLOWED,
        basename_unique=True,
    )

    basenames = [Path(p).name for p in paths]
    assert len(set(basenames)) == 2
    pipeline = LightRagPipeline(kb_base_dir=str(tmp_path / "kb"))
    staged, failures = pipeline._stage_documents(
        tmp_path / "version", paths, vision_available=False
    )
    assert failures == {}
    assert len(staged) == 2


def test_long_collision_names_reach_real_lightrag_staging(tmp_path: Path, monkeypatch) -> None:
    from deeptutor.services.parsing.types import ParsedDocument
    from deeptutor.services.rag.pipelines.lightrag import config
    from deeptutor.services.rag.pipelines.lightrag.pipeline import LightRagPipeline

    class ParseService:
        def parse(self, path):
            return ParsedDocument(
                markdown=Path(path).read_text(),
                engine="text_only",
                source_hash="h",
                parser_signature="s",
            )

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", ParseService)
    monkeypatch.setattr(config, "vision_model_available", lambda: False)
    basename = "a" * 211 + ".md"
    raw = tmp_path / "raw"
    raw.mkdir()
    _, paths = _save_uploaded_files(
        [_zip_upload("docs.zip", [(f"one/{basename}", b"one"), (f"two/{basename}", b"two")])],
        raw,
        allowed_extensions=ALLOWED,
        basename_unique=True,
    )
    pipeline = LightRagPipeline(kb_base_dir=str(tmp_path / "kb"))
    staged, failures = pipeline._stage_documents(
        tmp_path / "version", paths, vision_available=False
    )
    assert failures == {}
    assert len(staged) == 2


def test_maximum_stored_names_stage_and_enumerate_in_lightrag(tmp_path: Path, monkeypatch) -> None:
    from deeptutor.services.parsing.types import ParsedDocument
    from deeptutor.services.rag.pipelines.lightrag import config, ingress, storage
    from deeptutor.services.rag.pipelines.lightrag.pipeline import LightRagPipeline

    class ParseService:
        def parse(self, path):
            return ParsedDocument(
                markdown=Path(path).read_text(),
                engine="text_only",
                source_hash="h",
                parser_signature="s",
            )

    monkeypatch.setattr("deeptutor.services.parsing.get_parse_service", ParseService)
    monkeypatch.setattr(config, "vision_model_available", lambda: False)
    basename = "a" * 252 + ".md"
    raw = tmp_path / "raw"
    raw.mkdir()
    _, paths = _save_uploaded_files(
        [_zip_upload("docs.zip", [(f"one/{basename}", b"one"), (f"two/{basename}", b"two")])],
        raw,
        allowed_extensions=ALLOWED,
        basename_unique=True,
    )
    assert len(paths) == 2
    assert all(len(Path(path).name.encode()) == 255 for path in paths)
    version = tmp_path / "version"
    pipeline = LightRagPipeline(kb_base_dir=str(tmp_path / "kb"))
    staged, failures = pipeline._stage_documents(version, paths, vision_available=False)
    assert failures == {}
    assert len(staged) == 2
    for item in staged:
        assert len(item.bundle_dir.name.encode()) <= 255
        manifest, _ = ingress.load_verified_bundle(version, item.canonical_name)
        assert manifest["canonical_filename"] == item.canonical_name
    assert storage._parser_inputs(version) == [{"engine": "text_only", "parser_signature": "s"}]


def test_without_basename_keying_folders_keep_their_notes(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()

    names, _ = _save_uploaded_files(
        [
            _zip_upload(
                "course.zip",
                [("Week1/Notes.md", b"first week"), ("Week2/Notes.md", b"second week")],
            )
        ],
        raw,
        allowed_extensions=ALLOWED,
    )

    assert sorted(names) == ["Week1/Notes.md", "Week2/Notes.md"]

"""ZIP member names written without the UTF-8 flag.

Windows' built-in "Compressed (zipped) folder" stores names in the system ANSI
code page (GBK on Chinese Windows) and leaves the UTF-8 flag clear, so
``zipfile`` reads them as CP437 mojibake. A knowledge-base upload of such an
archive used to save ``第一章 导数.md`` as ``╡┌╥╗╒┬ ╡╝╩².md``.

A clear flag is also what a correct CP437 archive looks like, so the cases here
cover both: names that have to be decoded again, and names that must not be.
"""

from __future__ import annotations

import os
from pathlib import Path
import struct
import unicodedata
import zipfile
import zlib

import pytest

from deeptutor.utils.archive_extractor import ZipExtractionResult, safe_extract_zip

DOC_EXTS = {".md", ".txt", ".pdf"}


class _UnflaggedName(zipfile.ZipInfo):
    """Stores ``raw_name`` verbatim and never sets the UTF-8 flag."""

    raw_name = b""

    def _encodeFilenameFlags(self):
        return self.raw_name, self.flag_bits & ~0x800


def _unicode_path_field(raw_name: bytes, name: str, *, version: int = 1, crc: int | None = None):
    """A Unicode Path (0x7075) extra field giving the member ``name``."""
    crc = zlib.crc32(raw_name) if crc is None else crc
    data = struct.pack("<BL", version, crc) + name.encode("utf-8")
    return struct.pack("<HH", 0x7075, len(data)) + data


def _build_zip(path: Path, entries: list[tuple]) -> Path:
    """Write ``(name, data[, extra])`` entries.

    A ``bytes`` name is stored as it is, without the UTF-8 flag; a ``str`` name
    is stored the way ``zipfile`` does.
    """
    with zipfile.ZipFile(path, "w") as archive:
        for name, data, *extra in entries:
            if isinstance(name, str):
                archive.writestr(name, data)
                continue
            info = _UnflaggedName(f"entry-{len(archive.infolist())}")
            info.raw_name = name
            info.extra = extra[0] if extra else b""
            archive.writestr(info, data)
    return path


def _extract(tmp_path: Path, entries: list[tuple]) -> tuple[dict[str, bytes], ZipExtractionResult]:
    """The files ``safe_extract_zip`` leaves on disk, and its result."""
    src = _build_zip(tmp_path / "upload.zip", entries)
    out = tmp_path / "out"
    result = safe_extract_zip(src, out, allowed_extensions=DOC_EXTS)
    return {path.name: path.read_bytes() for path in out.iterdir()}, result


def test_gbk_names_from_windows_compressed_folder_are_extracted_readably(tmp_path) -> None:
    files, result = _extract(
        tmp_path,
        [
            ("课程/第一章 导数.md".encode("gbk"), b"# derivative"),
            ("课程/讲义.txt".encode("gbk"), b"notes"),
        ],
    )

    assert files == {"第一章 导数.md": b"# derivative", "讲义.txt": b"notes"}
    assert sorted(p.name for p in result.extracted) == sorted(files)


@pytest.mark.parametrize(
    "name",
    [
        "讲义.md",
        "第1章（上）·导数——习题.md",
        "C语言入门.md",
        # A character outside GB2312 among others that are in it.
        "朱镕基.md",
        "朱镕.md",
        # The first and the last of the ideographs CP437 reads as box-drawing
        # characters, and one whose UTF-8 reading is an Arabic letter.
        "啊.md",
        bytes([0xDF, 0xE0]).decode("gbk") + ".md",
        "亍.md",
        # GBK bytes that are valid UTF-8 too (¾ á â æ é ¿ and Сѧ, ѧУ).
        "戮.md",
        "谩.md",
        "芒.md",
        "忙.md",
        "茅.md",
        "驴.md",
        "小学.md",
        "学校.md",
        "小学校.md",
        "小校学.md",
        "Python小学.md",
        "Word目录.md",
        "PDF目录.md",
        "DNA酶.md",
        "PDF膜.md",
        "Python学.md",
        # A letter and a combining mark (ạ̈̄) when read as UTF-8.
        "恰蹋.md",
        # An ASCII word next to it says nothing about the other letters.
        "谩.txt",
        # Fullwidth forms are GB2312 as well.
        "１.md",
    ],
)
def test_gbk_names_are_recovered(tmp_path, name: str) -> None:
    assert _extract(tmp_path, [(name.encode("gbk"), b"x")])[0] == {name: b"x"}


@pytest.mark.parametrize(
    "name",
    [
        "讲义.md",
        # No byte of this one is a box-drawing character in CP437.
        "我.md",
        # Two-byte sequences that are GB2312 ideographs as well (茅, 泻薪懈谐邪).
        "Café.md",
        "книга.md",
        "¿Qué.md",
        "col·lecció.md",
        "«Café».md",
        # A combining mark that is one (蹋), as macOS writes the name.
        unicodedata.normalize("NFD", "học.md"),
        # Longer sequences that are (浜轰汉, 猡粹ご).
        "人人.md",
        "⤴⤴.md",
        # Two-byte sequences that are not, one of them next to one that is (盲).
        "Übung.md",
        "Ü ä.md",
        "Привет.md",
    ],
)
def test_utf8_names_without_the_flag_are_recovered(tmp_path, name: str) -> None:
    # The knowledge base stores names in NFC.
    expected = {unicodedata.normalize("NFC", name): b"x"}
    assert _extract(tmp_path, [(name.encode("utf-8"), b"x")])[0] == expected


@pytest.mark.parametrize(
    "name",
    [
        "Café.md",
        "François.md",
        "Müller.md",
        "Straße.md",
        "Übung.md",
        "¿Qué año.md",
        # GB2312 bytes (噌), but nothing in the CP437 reading is off.
        "αß.md",
        "plain.md",
    ],
)
def test_names_that_really_are_cp437_are_left_alone(tmp_path, name: str) -> None:
    assert _extract(tmp_path, [(name.encode("cp437"), b"x")])[0] == {name: b"x"}


@pytest.mark.parametrize(
    ("name", "encoding"),
    [
        ("Grüße.md", "cp1252"),
        ("Informação.md", "cp850"),
        ("ひらがな.md", "cp932"),
        # Valid GBK, but mostly outside the part Chinese is written in.
        ("嚻嚻中.md", "gbk"),
        ("嚻嚻嚻中中.md", "gbk"),
        # Legacy bytes that are valid UTF-8, but for a control character.
        ("┬à.md", "cp437"),
    ],
)
def test_other_code_pages_are_not_turned_into_chinese(tmp_path, name: str, encoding: str) -> None:
    raw = name.encode(encoding)
    assert _extract(tmp_path, [(raw, b"x")])[0] == {raw.decode("cp437"): b"x"}


def test_flagged_utf8_names_are_left_alone(tmp_path) -> None:
    from deeptutor.utils.zip_names import zip_member_name

    # The second one is what an unflagged ``讲义.md`` reads as.
    mojibake = "讲义.md".encode("gbk").decode("cp437")
    src = _build_zip(tmp_path / "modern.zip", [("第一章.md", b"x"), (mojibake, b"x")])
    with zipfile.ZipFile(src) as archive:
        members = archive.infolist()

    assert all(info.flag_bits & 0x800 for info in members)
    assert [zip_member_name(info) for info in members] == ["第一章.md", mojibake]


def test_a_name_ends_at_its_first_nul(tmp_path) -> None:
    """The hidden ``.md`` must not carry the ``.exe`` past the whitelist."""
    files, result = _extract(
        tmp_path,
        [
            ("你好.exe\0.md".encode("gbk"), b"payload"),
            ("讲义.md\0.exe".encode("gbk"), b"notes"),
        ],
    )

    assert files == {"讲义.md": b"notes"}
    assert [name for name, _ in result.skipped] == ["你好.exe"]


def test_unicode_path_field_names_the_member(tmp_path) -> None:
    gbk = "第一章.md".encode("gbk")
    files, result = _extract(
        tmp_path,
        [
            (b"intro.md", b"chapter 2", _unicode_path_field(b"intro.md", "第二章.md")),
            ("intro.md", b"intro"),
            # The field wins over a legacy name that is readable by itself.
            (gbk, b"chapter 1", _unicode_path_field(gbk, "Kapitel 1.md")),
        ],
    )

    assert files == {"第二章.md": b"chapter 2", "intro.md": b"intro", "Kapitel 1.md": b"chapter 1"}
    assert result.skipped == []


@pytest.mark.parametrize(
    "field",
    [
        _unicode_path_field("讲义.md".encode("gbk"), "other.md", crc=0),
        _unicode_path_field("讲义.md".encode("gbk"), "other.md", version=2),
        # Another field that happens to hold the same data.
        b"\x99\x99" + _unicode_path_field("讲义.md".encode("gbk"), "other.md")[2:],
    ],
    ids=["stale crc", "unknown version", "other field"],
)
def test_a_field_that_does_not_apply_is_ignored(tmp_path, field: bytes) -> None:
    assert _extract(tmp_path, [("讲义.md".encode("gbk"), b"x", field)])[0] == {"讲义.md": b"x"}


def test_unicode_path_field_is_read_where_zipfile_does_not(tmp_path) -> None:
    """Python 3.11 leaves the field in ``extra`` without applying it."""
    from deeptutor.utils.zip_names import zip_member_name

    info = zipfile.ZipInfo("intro.md")
    other = struct.pack("<HH", 0x9999, 4) + b"data"
    info.extra = other + _unicode_path_field(b"intro.md", "第一章.exe\0.md") + b"\x75"

    assert zip_member_name(info) == "第一章.exe"

    # The last field wins, as it does for zipfile.
    info.extra = b"".join(_unicode_path_field(b"intro.md", name) for name in ("一.md", "二.md"))
    assert zip_member_name(info) == "二.md"

    # The checksum covers the stored bytes, including what follows a NUL.
    info = zipfile.ZipInfo("intro.md\0.txt")
    info.extra = _unicode_path_field(b"intro.md\0.txt", "第一章.md")
    assert zip_member_name(info) == "第一章.md"

    info = zipfile.ZipInfo("intro.md")
    crc = zlib.crc32(b"intro.md")
    for unusable in (
        struct.pack("<HHBL", 0x7075, 7, 1, crc) + b"\xff\xfe",
        struct.pack("<HHBL", 0x7075, 5, 1, crc),
        struct.pack("<HHBB", 0x7075, 2, 1, 0),
    ):
        info.extra = unusable
        assert zip_member_name(info) == "intro.md"


def test_names_already_decoded_are_returned_unchanged(tmp_path) -> None:
    from deeptutor.utils.zip_names import zip_member_name

    assert zip_member_name(zipfile.ZipInfo("第一章.md")) == "第一章.md"

    src = _build_zip(tmp_path / "gbk.zip", [("第一章.md".encode("gbk"), b"x")])
    with zipfile.ZipFile(src, metadata_encoding="gbk") as archive:
        (info,) = archive.infolist()
    assert zip_member_name(info) == "第一章.md"


@pytest.mark.parametrize("reverse", [False, True])
def test_members_that_decode_to_one_name_are_all_kept(tmp_path, reverse: bool) -> None:
    """They keep the names ``zipfile`` gives, whichever comes first."""
    entries = [
        ("第一章.md", b"flagged"),
        ("第一章.md".encode("gbk"), b"gbk"),
        ("讲义.md".encode("gbk"), b"notes, gbk"),
        ("讲义.md".encode("utf-8"), b"notes, utf-8"),
        ("小学.md".encode("gbk"), b"no collision"),
    ]
    files, result = _extract(tmp_path, entries[::-1] if reverse else entries)

    assert files == {
        "第一章.md": b"flagged",
        "╡┌╥╗╒┬.md": b"gbk",
        "讲义.md".encode("gbk").decode("cp437"): b"notes, gbk",
        "讲义.md".encode("utf-8").decode("cp437"): b"notes, utf-8",
        "小学.md": b"no collision",
    }
    assert result.skipped == []


def test_collisions_are_judged_by_the_name_that_is_written(tmp_path) -> None:
    """Folders are dropped, and ``?`` and ``*`` are both replaced by ``_``."""
    files, result = _extract(
        tmp_path,
        [
            ("a/第?章.md".encode("gbk"), b"gbk"),
            ("b/第*章.md", b"flagged"),
            # Same folder-less name in the same encoding: a duplicate before
            # and after decoding, so the name stays readable.
            ("a/讲义.md".encode("gbk"), b"first"),
            ("b/讲义.md".encode("gbk"), b"second"),
        ],
    )

    assert files == {
        "第_章.md": b"flagged",
        "第_章.md".encode("gbk").decode("cp437"): b"gbk",
        "讲义.md": b"first",
    }
    assert result.skipped == [("b/讲义.md", "duplicate name after flattening")]


def _unflagged(raw: bytes) -> zipfile.ZipInfo:
    return zipfile.ZipInfo(raw.decode("cp437"))


def _flagged(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.flag_bits |= 0x800
    return info


def test_a_folder_is_spelled_the_same_for_all_of_its_members() -> None:
    from deeptutor.utils.zip_names import zip_member_names

    folder = "數學".encode("gbk")  # Not GB2312, so not recognized by itself.
    members = [_unflagged(folder + b"/SKILL.md"), _unflagged(folder + "/讲义练习.md".encode("gbk"))]

    assert list(zip_member_names(members)) == [
        folder.decode("cp437") + "/SKILL.md",
        folder.decode("cp437") + "/讲义练习.md",
    ]


def test_a_clashing_member_stays_in_its_folder() -> None:
    from deeptutor.utils.zip_names import zip_member_names

    folder, gbk = "课程/".encode("gbk"), "讲义.md".encode("gbk")
    members = [_unflagged(folder + b"SKILL.md"), _flagged("课程/讲义.md"), _unflagged(folder + gbk)]

    assert list(zip_member_names(members)) == [
        "课程/SKILL.md",
        "课程/讲义.md",
        "课程/" + gbk.decode("cp437"),
    ]


def test_a_member_whose_file_name_is_ascii_falls_back_to_the_whole_path() -> None:
    from deeptutor.utils.zip_names import zip_member_names

    raw = "课程/a.md".encode("gbk")

    assert list(zip_member_names([_flagged("课程/a.md"), _unflagged(raw)])) == [
        "课程/a.md",
        raw.decode("cp437"),
    ]


def test_respelling_a_name_can_make_another_one_clash() -> None:
    from deeptutor.utils.zip_names import zip_member_names

    reverted = _unflagged("讲义.md".encode("gbk"))
    # Decodes to the name ``reverted`` has to fall back to.
    chained = _unflagged(reverted.filename.encode("utf-8"))

    assert list(zip_member_names([chained])) == [reverted.filename]
    assert list(zip_member_names([chained, reverted, _flagged("讲义.md")])) == [
        chained.filename,
        reverted.filename,
        "讲义.md",
    ]


@pytest.mark.parametrize(
    ("flagged", "unflagged"),
    [
        ("A讲义.md", "a讲义.md"),
        (unicodedata.normalize("NFD", "é讲义.md"), "é讲义.md"),
        ("课程/讲义.md", "课程\\讲义.md"),
    ],
    ids=["case", "normalization", "separator"],
)
def test_names_that_are_one_path_on_some_systems_clash(flagged: str, unflagged: str) -> None:
    from deeptutor.utils.zip_names import zip_member_names

    # Only the file name changes; the folder is the same in both.
    folder, separator, file_name = unflagged.replace("\\", "/").rpartition("/")
    respelled = folder + separator + file_name.encode("gbk").decode("cp437")

    assert list(zip_member_names([_flagged(flagged), _unflagged(unflagged.encode("gbk"))])) == [
        flagged,
        respelled,
    ]


@pytest.mark.parametrize(
    ("raw_names", "expected"),
    [
        # ``Python酶`` in GBK is ``Pythonø`` in UTF-8: only its neighbours tell.
        (["Python酶.md".encode("gbk"), "讲义.md".encode("gbk")], ["Python酶.md", "讲义.md"]),
        (["né.md".encode(), "讲义.md".encode()], ["né.md", "讲义.md"]),
        # Neighbours in both encodings tell nothing, so the name itself decides.
        (
            [
                "小学.md".encode("gbk"),
                "Café.md".encode(),
                "讲义.md".encode("gbk"),
                "章.md".encode(),
            ],
            ["小学.md", "Café.md", "讲义.md", "章.md"],
        ),
    ],
    ids=["gbk", "utf-8", "mixed"],
)
def test_ambiguous_names_follow_the_rest_of_the_archive(
    tmp_path, raw_names: list[bytes], expected: list[str]
) -> None:
    files, _ = _extract(tmp_path, [(raw, b"x") for raw in raw_names])

    assert sorted(files) == sorted(expected)


def test_names_given_by_a_unicode_path_field_say_nothing_about_the_others(tmp_path) -> None:
    gbk = "讲义.md".encode("gbk")
    files, _ = _extract(
        tmp_path,
        [("Café.md".encode(), b"x"), (gbk, b"x", _unicode_path_field(gbk, "notes.md"))],
    )

    assert sorted(files) == ["Café.md", "notes.md"]


@pytest.mark.parametrize("separator", ["/", "\\"])
def test_a_folder_is_spelled_the_same_with_either_separator(separator: str) -> None:
    from deeptutor.utils.zip_names import zip_member_names

    # ``數學`` alone is not recognized, whatever the file next to it is called.
    names = [f"數學{separator}SKILL.md", f"數學{separator}讲义练习.md"]
    members = [_unflagged(name.encode("gbk")) for name in names]

    folder = "數學".encode("gbk").decode("cp437")
    assert [name.replace("\\", "/") for name in zip_member_names(members)] == [
        f"{folder}/SKILL.md",
        f"{folder}/讲义练习.md",
    ]


# 0x5C is the Windows separator and the second byte of ``乗`` in GBK.
def test_a_gbk_character_that_contains_the_separator_byte_is_kept_whole(tmp_path) -> None:
    names = ["课程/讲义.md", "课程/乗一章.md"]

    assert sorted(_extract(tmp_path, [(name.encode("gbk"), b"x") for name in names])[0]) == [
        "乗一章.md",
        "讲义.md",
    ]


@pytest.mark.parametrize(
    "raw_names",
    [
        # 0x5C and the byte before it would be a GBK character here.
        ["Книга\\intro.md".encode("cp1251"), "Книга\\.hidden.md".encode("cp1251")],
        # The same with a name that reads as GBK, but no ``/`` anywhere.
        [
            "Книга\\intro.md".encode("cp1251"),
            "Книга\\.hidden.md".encode("cp1251"),
            "课程.txt".encode("gbk"),
        ],
        # The same with a ``/``, but no name that reads as GBK.
        [
            "Книга\\intro.md".encode("cp1251"),
            "Книга\\.hidden.md".encode("cp1251"),
            b"a/b.txt",
        ],
        ["ﾃｽﾄ\\intro.md".encode("cp932"), "ﾃｽﾄ\\.hidden.md".encode("cp932")],
        ["Café\\intro.md".encode("cp437"), "Café\\.hidden.md".encode("cp437")],
    ],
)
def test_a_separator_is_not_taken_for_half_a_character(tmp_path, raw_names: list[bytes]) -> None:
    files, result = _extract(tmp_path, [(raw, b"x") for raw in raw_names])

    assert set(files) - {"课程.txt", "b.txt"} == {"intro.md"}
    assert [reason for _, reason in result.skipped] == ["system file or dotfile"]


def test_decoded_names_use_the_separator_zipfile_uses(monkeypatch) -> None:
    from deeptutor.utils.zip_names import zip_member_name

    legacy = _unflagged("课程\\讲义.md".encode("gbk"))
    field = zipfile.ZipInfo("x.md")
    field.extra = _unicode_path_field(b"x.md", "课程\\讲义.md")

    monkeypatch.setattr("deeptutor.utils.zip_names.os.sep", "\\")
    assert [zip_member_name(info) for info in (legacy, field)] == ["课程/讲义.md"] * 2

    monkeypatch.setattr("deeptutor.utils.zip_names.os.sep", "/")
    assert [zip_member_name(info) for info in (legacy, field)] == ["课程\\讲义.md"] * 2


def test_decoded_names_do_not_get_past_the_system_file_check(tmp_path) -> None:
    files, result = _extract(
        tmp_path,
        [
            ("__MACOSX/第一章.md".encode("gbk"), b"junk"),
            (f"__MACOSX{os.sep}第二章.md".encode("gbk"), b"junk"),
            (b"x.md", b"junk", _unicode_path_field(b"x.md", f"__MACOSX{os.sep}第三章.md")),
            ("第一章.md".encode("gbk"), b"1"),
            ("第二章.md".encode("gbk"), b"2"),
            ("第三章.md".encode("gbk"), b"3"),
            ("目录/.隐藏.md".encode("gbk"), b"dotfile"),
        ],
    )

    assert sorted(files.values()) == [b"1", b"2", b"3"]
    assert [reason for _, reason in result.skipped] == ["system file or dotfile"] * 4


def test_names_that_differ_in_trailing_dots_and_spaces_clash() -> None:
    from deeptutor.utils.zip_names import zip_member_names

    for unflagged in ("d/讲义.md ", "d/讲义.md.", "d./讲义.md"):
        raw = unflagged.encode("gbk")
        _, name = zip_member_names([_flagged("d/讲义.md"), _unflagged(raw)])
        assert name == raw.decode("cp437")


def test_overlong_names_are_left_alone() -> None:
    from deeptutor.utils.zip_names import zip_member_name

    fits, too_long = ("讲".encode("gbk") * 2048, "讲".encode("gbk") * 2048 + b"x")

    assert zip_member_name(_unflagged(fits)) == "讲" * 2048
    assert zip_member_name(_unflagged(too_long)) == too_long.decode("cp437")


def _install(kind: str, src: Path, out: Path) -> dict[str, bytes]:
    """The files a package import leaves on disk, by path inside the package."""
    from deeptutor.services.skill.hub import _extract_skill_zip
    from deeptutor.visualizers.store import VisualizerStore

    if kind == "skill":
        _extract_skill_zip(src, out)
    else:
        VisualizerStore._extract_archive(src, out)
    return {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}


def test_skill_package_keeps_the_reference_names_its_skill_md_links(tmp_path) -> None:
    entries = [
        ("数学辅导/SKILL.md", b"---\nname: math\n---\nRead references/"),
        ("数学辅导/references/讲义.md", b"notes"),
    ]
    src = _build_zip(tmp_path / "skill.zip", [(n.encode("gbk"), data) for n, data in entries])

    assert _install("skill", src, tmp_path / "out") == dict(entries)


def test_visualizer_package_keeps_its_asset_names(tmp_path) -> None:
    entries = [("函数图像/visualizer.json", b"{}"), ("函数图像/坐标轴.svg", b"<svg/>")]
    src = _build_zip(tmp_path / "viz.zip", [(n.encode("gbk"), data) for n, data in entries])

    assert _install("visualizer", src, tmp_path / "out") == dict(entries)


@pytest.mark.parametrize("kind", ["skill", "visualizer"])
def test_package_keeps_names_that_need_no_decoding(tmp_path, kind: str) -> None:
    src = _build_zip(
        tmp_path / "package.zip",
        [
            ("demo/François.svg".encode("cp437"), b"cp437"),
            ("demo/á.svg", b"flagged"),
            (b"demo/x.svg", b"field", _unicode_path_field(b"demo/x.svg", "demo/坐标轴.svg")),
        ],
    )

    assert _install(kind, src, tmp_path / "out") == {
        "demo/François.svg": b"cp437",
        "demo/á.svg": b"flagged",
        "demo/坐标轴.svg": b"field",
    }


@pytest.mark.parametrize("kind", ["skill", "visualizer"])
@pytest.mark.parametrize("reverse", [False, True])
def test_package_members_that_decode_to_one_path_are_all_kept(
    tmp_path, kind: str, reverse: bool
) -> None:
    entries = [
        ("demo/第一章.svg", b"flagged"),
        ("demo/第一章.svg".encode("gbk"), b"gbk"),
        # The same name in another folder is another file.
        ("demo/more/第一章.svg".encode("gbk"), b"more"),
    ]
    src = _build_zip(tmp_path / "package.zip", entries[::-1] if reverse else entries)

    assert _install(kind, src, tmp_path / "out") == {
        "demo/第一章.svg": b"flagged",
        "demo/╡┌╥╗╒┬.svg": b"gbk",
        "demo/more/第一章.svg": b"more",
    }


@pytest.mark.parametrize("kind", ["skill", "visualizer"])
def test_package_name_ends_at_its_first_nul(tmp_path, kind: str) -> None:
    raw = "demo/第一章.svg".encode("gbk") + bytes(1) + b"/hidden.svg"
    src = _build_zip(tmp_path / "package.zip", [(raw, b"x")])

    assert _install(kind, src, tmp_path / "out") == {"demo/第一章.svg": b"x"}


def test_visualizer_whose_entry_is_named_by_a_unicode_path_field_installs(tmp_path) -> None:
    import json

    from deeptutor.visualizers.store import VisualizerStore

    manifest = {
        "id": "demo",
        "display_name": "Demo",
        "description": "Demo",
        "payload_format": "demo",
        "prompt": "Demo",
        "render_target": "iframe",
        "renderer_entry": "第一章.html",
    }
    src = _build_zip(
        tmp_path / "viz.zip",
        [
            ("visualizer.json", json.dumps(manifest)),
            (b"notes.html", b"<p>x</p>", _unicode_path_field(b"notes.html", "第一章.html")),
        ],
    )
    store = VisualizerStore(root=tmp_path / "store", state_file=tmp_path / "state.json")

    store.install_archive(src)

    assert store.asset_path("demo", "第一章.html").read_bytes() == b"<p>x</p>"


@pytest.mark.parametrize("kind", ["skill", "visualizer"])
def test_package_guards_see_the_decoded_name(tmp_path, kind: str) -> None:
    src = _build_zip(
        tmp_path / "package.zip",
        [
            ("__MACOSX/第一章.svg".encode("gbk"), b"junk"),
            ("课程/.隐藏.svg".encode("gbk"), b"dotfile"),
            ("课程/第一章.svg".encode("gbk"), b"1"),
        ],
    )

    assert _install(kind, src, tmp_path / "out") == {"课程/第一章.svg": b"1"}


@pytest.mark.parametrize("kind", ["skill", "visualizer"])
@pytest.mark.parametrize("name", ["课程/../../讲义.svg", "课程\\..\\..\\讲义.svg", "/讲义.svg"])
def test_package_rejects_a_decoded_path_that_escapes(tmp_path, kind: str, name: str) -> None:
    from deeptutor.services.skill.service import SkillImportError
    from deeptutor.visualizers.store import VisualizerStoreError

    src = _build_zip(tmp_path / "package.zip", [(name.encode("gbk"), b"x")])

    with pytest.raises((SkillImportError, VisualizerStoreError)):
        _install(kind, src, tmp_path / "out")


def test_visualizer_suffix_check_sees_the_decoded_name(tmp_path) -> None:
    from deeptutor.visualizers.store import VisualizerStoreError

    raw = "x.svg".encode()
    src = _build_zip(tmp_path / "viz.zip", [(raw, b"x", _unicode_path_field(raw, "第一章.exe"))])

    with pytest.raises(VisualizerStoreError, match="unsupported package file type"):
        _install("visualizer", src, tmp_path / "out")

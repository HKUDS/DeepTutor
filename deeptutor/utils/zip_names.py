"""Member names of ZIP archives written without the UTF-8 name flag.

The ZIP format stores a name as CP437 unless bit 11 (the UTF-8 flag) is set,
and :mod:`zipfile` decodes it that way. Windows' built-in "Compressed (zipped)
folder" ignores the rule and writes the system ANSI code page (GBK on Chinese
Windows) without the flag, and some other tools write UTF-8 without it, so
``ZipInfo.filename`` comes out as mojibake (``第一章.md`` → ``╡┌╥╗╒┬.md``).
CP437 maps every byte, so the original bytes can be recovered and decoded again.

An archive does not record which of these happened, so a name is only decoded
again when its bytes show that CP437 was not what the writer meant. That keeps
names that :mod:`zipfile` reads correctly, such as ``François.md``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from functools import cache, lru_cache
from itertools import groupby
import os
from pathlib import PurePosixPath
import re
import struct
from typing import NamedTuple
import unicodedata
import zipfile
import zlib

_UTF8_NAME_FLAG = 0x800
_UNICODE_PATH_FIELD = 0x7075
# CP437 puts its box-drawing and block characters here. File names hardly
# use them, while every level-1 GB2312 ideograph begins with a byte in the range.
_BOX_DRAWING = range(0xB0, 0xE0)
_MIN_WORD_LETTERS = 3
# Longer names are left alone, so that a crafted archive cannot make decoding
# them expensive.
_MAX_DECODED_BYTES = 4096
# A path's separators and the parts between them.
_PATH_TOKENS = re.compile(rb"[/\\]|[^/\\]+")
# The same where 0x5C can be the second byte of a GBK character.
_GBK_PATH_TOKENS = re.compile(rb"[/\\]|(?:[\x81-\xfe][\x40-\x7e\x80-\xfe]|[^/\\])+")


class _Archive(NamedTuple):
    """What the other names of an archive tell about one of them."""

    # The one encoding its unambiguous names are in, if any.
    encoding: str | None = None
    # Whether any of them is written with ``/``.
    has_slashes: bool = False


def _unicode_path(info: zipfile.ZipInfo, raw: bytes) -> str | None:
    """The name a valid Unicode Path (0x7075) extra field gives the member.

    ``zipfile`` applies the field from Python 3.12 on; reading it here gives
    Python 3.11 the same names for members without the UTF-8 flag.
    """
    extra, offset = info.extra, 0
    name = None
    while len(extra) - offset >= 4:
        field, size = struct.unpack_from("<HH", extra, offset)
        data = extra[offset + 4 : offset + 4 + size]
        offset += 4 + size
        if field != _UNICODE_PATH_FIELD or len(data) <= 5:
            continue
        version, crc = struct.unpack("<BL", data[:5])
        if version == 1 and crc == zlib.crc32(raw):
            try:
                name = data[5:].decode("utf-8")
            except UnicodeDecodeError:
                continue
    return name


def _decode(raw: bytes, encoding: str) -> str | None:
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        return None
    return None if any(unicodedata.category(ch) == "Cc" for ch in text) else text


def _gb2312_share(text: str) -> float:
    """How much of the non-ASCII part of ``text`` is in GB2312, from 0 to 1.

    Judged by the GBK bytes rather than the ``gb2312`` codec, which maps the
    common ``·`` and ``—`` to other characters than ``gbk`` does.
    """
    codes = [ch.encode("gbk") for ch in text if not ch.isascii()]
    common = [lead for lead, trail in codes if 0xA1 <= lead <= 0xF7 and trail >= 0xA1]
    return len(common) / len(codes)


def _has_foreign_word(text: str) -> bool:
    """Whether ``text`` holds a word that uses non-ASCII letters of one script.

    ``Café`` and ``книга`` do. What GBK names read as in UTF-8 does not: ``á``
    (``谩``) is too short, ``Pythonѧ`` (``Python学``) is not one script, and
    ``СѧУ`` (``小学校``) and ``PDFĿ`` (``PDF目``) have a capital in the middle.
    """
    for is_word, chars in groupby(text, key=lambda ch: unicodedata.category(ch)[0] in "LM"):
        word = "".join(chars)
        letters = [ch for ch in word if unicodedata.category(ch)[0] != "M"]
        if not is_word or word.isascii() or len(letters) < _MIN_WORD_LETTERS:
            continue
        scripts = {unicodedata.name(ch, "").split(" ")[0] for ch in letters}
        if len(scripts) == 1 and not any(ch.isupper() for ch in letters[1:]):
            return True
    return False


@lru_cache(maxsize=1024)
def _readings(raw: bytes) -> list[tuple[str, str]]:
    """The ``(encoding, text)`` pairs ``raw`` can be, instead of CP437.

    Two of them mean that the bytes alone do not tell UTF-8 from GBK.
    """
    if raw.isascii():
        return []
    utf8 = _decode(raw, "utf-8")
    gbk = _decode(raw, "gbk")
    share = _gb2312_share(gbk) if gbk else 0.0

    if utf8 is not None:
        # GB2312 ideographs can pass for two-byte UTF-8 sequences. Longer
        # sequences, or bytes that are not GB2312 text, leave only UTF-8.
        if gbk is not None and share == 1 and all(ch < "\u0800" for ch in utf8):
            return [("utf-8", utf8), ("gbk", gbk)]
        return [("utf-8", utf8)]
    # GBK accepts almost any pair of bytes. Text from another code page rarely
    # lands in GB2312, the part of GBK that everyday Chinese is written in.
    if gbk is not None and share >= 0.5 and any(byte in _BOX_DRAWING for byte in raw):
        return [("gbk", gbk)]
    return []


def _raw_name(info: zipfile.ZipInfo) -> bytes | None:
    """The stored bytes of a name that may have to be decoded again."""
    if info.flag_bits & _UTF8_NAME_FLAG or len(info.orig_filename) > _MAX_DECODED_BYTES:
        return None
    try:
        return info.orig_filename.encode("cp437")
    except UnicodeEncodeError:
        # Not a CP437 reading: the caller passed ``metadata_encoding`` or built
        # the ZipInfo from text, so the name is decoded already.
        return None


def _path_tokens(raw: bytes, archive: _Archive = _Archive()) -> list[bytes]:
    # A writer that uses ``/`` does not separate with 0x5C. Without one, or
    # without a sign that the names are GBK, 0x5C is taken for a separator.
    gbk = archive.encoding == "gbk" and archive.has_slashes
    pattern = _GBK_PATH_TOKENS if gbk else _PATH_TOKENS
    return pattern.findall(raw.split(b"\0", 1)[0])


def _inspect(members: Iterable[zipfile.ZipInfo]) -> _Archive:
    encodings = set()
    has_slashes = False
    for info in members:
        raw = _raw_name(info)
        if raw is None or _unicode_path(info, raw) is not None:
            continue
        has_slashes = has_slashes or b"/" in raw
        for token in _path_tokens(raw):
            readings = _readings(token)
            if len(readings) == 1:
                encodings.add(readings[0][0])
    return _Archive(encodings.pop() if len(encodings) == 1 else None, has_slashes)


def zip_member_name(info: zipfile.ZipInfo, archive: _Archive = _Archive()) -> str:
    """The member's name as the archiving tool meant it.

    Flagged UTF-8 names are returned unchanged, and a valid Unicode Path extra
    field wins over the stored name. Otherwise the raw bytes are recovered from
    ``orig_filename`` (``filename`` has already had ``os.sep`` rewritten, which
    would corrupt a GBK byte 0x5C) and decoded as UTF-8 or GBK when they read
    as such; failing that, the name ``zipfile`` gives is kept. Bytes that read
    as both follow the rest of the archive, or else whether the UTF-8 is a word.

    Like ``zipfile``, this ends a name at its first NUL and turns ``os.sep``
    into a slash.
    """
    raw = _raw_name(info)
    if raw is None:
        return info.filename
    name = _unicode_path(info, raw)
    if name is not None:
        return name.split("\0", 1)[0].replace(os.sep, "/")

    # Part by part, so that a folder is spelled the same for all of its members.
    decoded = []
    for token in _path_tokens(raw, archive):
        readings = dict(_readings(token))
        if len(readings) > 1:
            by_text = "utf-8" if _has_foreign_word(readings["utf-8"]) else "gbk"
            decoded.append(readings[archive.encoding or by_text])
        else:
            decoded.append(next(iter(readings.values()), token.decode("cp437")))
    return "".join(decoded).replace(os.sep, "/")


def _path_target(name: str) -> str:
    return str(PurePosixPath(name.replace("\\", "/")))


def zip_member_names(
    members: Iterable[zipfile.ZipInfo], *, target: Callable[[str], str] = _path_target
) -> Sequence[str]:
    """:func:`zip_member_name` of every member, without merging any of them.

    Two names stored in different encodings can be the same text. Members that
    ``zipfile`` would have kept apart must not overwrite or hide each other, so
    they fall back to the file name ``zipfile`` gives, or to its whole path.
    ``target`` maps a name to the path the caller writes; paths differing only
    in case, Unicode normalization or trailing dots and spaces count as the
    same one, as they are on Windows or macOS.
    """

    @cache
    def key(name: str) -> str:
        path = unicodedata.normalize("NFC", target(name)).casefold()
        return "/".join(part.rstrip(". ") for part in path.split("/"))

    members = list(members)
    archive = _inspect(members)
    # What to call each member, most wanted first, down to zipfile's own name.
    spellings: list[list[str]] = []
    for info in members:
        name = zip_member_name(info, archive)
        options = [name]
        if name != info.filename:
            folder, separator, _ = name.replace("\\", "/").rpartition("/")
            file_name = info.filename.replace("\\", "/").rpartition("/")[2]
            options += [folder + separator + file_name, info.filename]
        spellings.append(list(dict.fromkeys(options)))

    while True:
        claims: dict[str, set[str]] = defaultdict(set)
        for options in spellings:
            claims[key(options[0])].add(key(options[-1]))
        clashing = [
            options
            for options in spellings
            if len(options) > 1 and len(claims[key(options[0])]) > 1
        ]
        if not clashing:
            return [options[0] for options in spellings]
        # A respelled name can in turn meet another member's, hence the loop.
        for options in clashing:
            del options[0]


__all__ = ["zip_member_name", "zip_member_names"]

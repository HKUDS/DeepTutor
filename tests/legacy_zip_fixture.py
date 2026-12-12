"""ZIP archives whose member names are raw bytes, as legacy tools write them.

``zipfile`` always writes a non-ASCII name as UTF-8 and sets the UTF-8 flag,
so it cannot produce the archives a Windows Chinese system or an old tool
leaves behind. These helpers write the given bytes with the flag clear.
"""

from __future__ import annotations

import io
import struct
import zipfile
import zlib


class _RawNameInfo(zipfile.ZipInfo):
    def __init__(self, raw_name: bytes, extra: bytes = b"") -> None:
        super().__init__(raw_name.decode("cp437"))
        self.raw_name = raw_name
        self.extra = extra

    def _encodeFilenameFlags(self):  # noqa: N802 - zipfile's own hook
        return self.raw_name, self.flag_bits & ~0x800


def unicode_path_field(raw_name: bytes, name: str) -> bytes:
    """An Info-ZIP Unicode Path extra field (0x7075) naming ``raw_name`` as ``name``."""
    data = struct.pack("<BL", 1, zlib.crc32(raw_name)) + name.encode("utf-8")
    return struct.pack("<HH", 0x7075, len(data)) + data


def legacy_zip_bytes(
    members: list[tuple[bytes | str, bytes]], extras: dict[bytes, bytes] | None = None
) -> bytes:
    """Build a ZIP in memory.

    A ``bytes`` name is written as is without the UTF-8 flag; a ``str`` name
    goes through ``zipfile`` normally. ``extras`` maps a raw name to the extra
    field stored with it.
    """
    extras = extras or {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members:
            if isinstance(name, bytes):
                zf.writestr(_RawNameInfo(name, extras.get(name, b"")), data)
            else:
                zf.writestr(name, data)
    return buf.getvalue()

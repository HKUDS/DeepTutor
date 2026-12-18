"""Portable filename normalization for stored user attachments.

A single path component holds at most 255 bytes on ext4 (the filesystem
behind the official Docker deployment): a longer name makes ``open`` or
``mkdir`` fail with ``[Errno 36] File name too long``. ``fit_filename_bytes``
is the one owner of that limit.
"""

import mimetypes
from pathlib import PurePath
import re

_UNSAFE_CHARS = re.compile(r'[<>:"/\\|?*]')
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

NAME_MAX_BYTES = 255

# Windows may lack the Office associations or register EPUB as application/epub.
# Keep the type stable from discovery through publication and reading.
_DOCUMENT_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".epub": "application/epub+zip",
}


def file_mime_type(filename: str) -> str:
    """Return the display type for a filename, without changing the OS MIME table."""
    known = _DOCUMENT_TYPES.get(PurePath(filename).suffix.lower())
    return known or mimetypes.guess_type(filename)[0] or "application/octet-stream"


def safe_filename(name: str) -> str:
    """Replace unsafe path / control characters; ``.`` / ``..`` become empty."""
    cleaned = _CONTROL_CHARS.sub("", _UNSAFE_CHARS.sub("_", name or "")).strip().strip(".")
    return cleaned


def fit_filename_bytes(name: str, *, max_bytes: int = NAME_MAX_BYTES, suffix: str = "") -> str:
    """Trim the stem of *name* so it fits in *max_bytes* UTF-8 bytes.

    *suffix* (the extension the caller already matched, e.g. ``.docling.json``)
    is preserved verbatim and in full; only the stem is cut, and never in the
    middle of a multi-byte character. Names already within the limit come
    back unchanged.
    """
    if len(name.encode("utf-8")) <= max_bytes:
        return name
    stem = name[: len(name) - len(suffix)] if suffix else name
    room = max_bytes - len(suffix.encode("utf-8"))
    return stem.encode("utf-8")[: max(room, 0)].decode("utf-8", errors="ignore") + suffix

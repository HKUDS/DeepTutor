"""How a skill travels from the app to EduHub: inside a GitHub issue.

The app (:mod:`deeptutor.services.skill.share`) writes the issue under the
sharer's own name, so GitHub vouches for who shared it. The repository workflow
(``scripts/receive_skill_share.py``) reads it back and opens the pull request.

The workflow loads this file by path, so it imports only the standard library.
"""

from __future__ import annotations

import base64
import binascii
import json
from pathlib import PurePosixPath
import re
from typing import Any, Literal, get_args
import zlib

# GitHub refuses a longer issue.
ISSUE_MAX_CHARS = 65_536

# The catalog's own lists, which `scripts/validate_eduhub.py` enforces.
Track = Literal["academics", "skills-interests", "educators", "companions"]
TRACKS: tuple[str, ...] = get_args(Track)
CARD_FILE = "eduhub.json"
SUMMARY_LOCALES = ("zh", "zh-cn", "zh-tw", "ja", "es", "fr", "ar", "ru", "hi", "pt", "th", "pl")

_OPEN = "<!-- deeptutor-skill-share v1 "
_PACKAGE = re.compile(re.escape(_OPEN) + r"([A-Za-z0-9+/=]+) -->\s*\Z")
_MAX_UNPACKED_BYTES = 24_000_000
# Characters some system or Markdown reader would not take as part of a name.
_UNSAFE = re.compile(r'[\x00-\x1f\x7f\\:*?"<>|`]')


class ShareFormatError(ValueError):
    """The issue does not carry a readable skill."""


def is_safe_path(path: str) -> bool:
    """Whether a file at *path* stays in the skill folder, apart from the catalog card."""
    parts = path.split("/")
    return (
        len(path) <= 200
        and parts[0].lower() != CARD_FILE
        and not _UNSAFE.search(path)
        and all(
            part and not part.startswith(".") and part == part.strip() and not part.endswith(".")
            for part in parts
        )
    )


def attach(text: str, *, name: str, card: dict[str, Any], files: dict[str, str]) -> str:
    """The issue body: *text* for people, then the skill where GitHub does not show it."""
    package = json.dumps({"name": name, "card": card, "files": files}, ensure_ascii=False)
    data = base64.b64encode(zlib.compress(package.encode("utf-8"), 9)).decode("ascii")
    return f"{text.rstrip()}\n\n{_OPEN}{data} -->"


def detach(body: str) -> str | None:
    """*body* without the skill, or ``None`` when it carries none."""
    match = _PACKAGE.search(body)
    return body[: match.start()].rstrip() if match else None


def read(body: str) -> tuple[str, dict[str, Any], dict[str, str]]:
    """The ``(name, card, files)`` of a shared skill. Anyone can write an issue."""
    match = _PACKAGE.search(body)
    if match is None:
        raise ShareFormatError("The issue carries no skill.")
    try:
        inflate = zlib.decompressobj()
        raw = inflate.decompress(base64.b64decode(match[1], validate=True), _MAX_UNPACKED_BYTES)
        if not inflate.eof:
            raise ShareFormatError("The skill is larger than EduHub accepts.")
        package = json.loads(raw)
        # JSON can spell characters that no file can hold.
        json.dumps(package, ensure_ascii=False).encode("utf-8")
    except (binascii.Error, zlib.error, UnicodeError, json.JSONDecodeError) as exc:
        raise ShareFormatError("The skill in this issue is damaged.") from exc

    name, card, files = (
        (package.get("name"), package.get("card"), package.get("files"))
        if isinstance(package, dict)
        else (None, None, None)
    )
    if not (
        isinstance(name, str)
        and isinstance(card, dict)
        and isinstance(files, dict)
        and all(isinstance(text, str) for text in files.values())
    ):
        raise ShareFormatError("The skill in this issue is damaged.")
    for path in files:
        if not is_safe_path(path):
            raise ShareFormatError(f"File name not allowed: {json.dumps(path)}")
    folders = {str(parent).lower() for path in files for parent in PurePosixPath(path).parents}
    lowered = [path.lower() for path in files]
    if len(set(lowered)) != len(lowered) or folders.intersection(lowered):
        raise ShareFormatError("Two files have the same name.")
    return name, card, files


__all__ = [
    "CARD_FILE",
    "ISSUE_MAX_CHARS",
    "SUMMARY_LOCALES",
    "TRACKS",
    "ShareFormatError",
    "Track",
    "attach",
    "detach",
    "is_safe_path",
    "read",
]

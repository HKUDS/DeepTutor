"""Input formats supported by the current MinerU CLI and hosted API."""

from __future__ import annotations

import re

from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version

MIN_MINERU_VERSION = "3.4.5"
MINERU_VERSION_RANGE = f">={MIN_MINERU_VERSION},<4"
MINERU_INSTALL_COMMAND = f'uv pip install -U "mineru[all]{MINERU_VERSION_RANGE}"'
_SUPPORTED_MINERU_VERSIONS = SpecifierSet(MINERU_VERSION_RANGE)

# Keep this list aligned with ``mineru/cli/common.py`` in the official MinerU
# project. DeepTutor uses dotted, lower-case suffixes throughout its parser
# protocol.
MINERU_PDF_FORMATS = frozenset({".pdf"})
MINERU_IMAGE_FORMATS = frozenset(
    {
        ".bmp",
        ".gif",
        ".jp2",
        ".jpeg",
        ".jpg",
        ".png",
        ".tiff",
        ".webp",
    }
)
MINERU_OFFICE_FORMATS = frozenset({".docx", ".pptx", ".xlsx"})
MINERU_SUPPORTED_FORMATS = frozenset(
    MINERU_PDF_FORMATS | MINERU_IMAGE_FORMATS | MINERU_OFFICE_FORMATS
)


def mineru_version_is_current(version_text: str) -> bool:
    """Whether a MinerU CLI ``--version`` result is in the supported range."""
    text = str(version_text or "")
    match = re.search(r"\d+(?:\.\d+)+", text)
    if not match:
        return False
    try:
        suffix = re.match(r"[a-zA-Z0-9.+-]+", text[match.end() :])
        version = Version(match.group(0) + (suffix.group(0) if suffix else ""))
    except InvalidVersion:
        return False
    return version in _SUPPORTED_MINERU_VERSIONS


def unsupported_mineru_version_message(version: str) -> str:
    return (
        f"Local MinerU CLI reported {version or 'an unknown version'}. "
        f"MinerU {MINERU_VERSION_RANGE} is recommended for all local backends; "
        "this version may only support legacy parsing options. "
        f"To upgrade in a Python 3.10–3.13 environment, run `{MINERU_INSTALL_COMMAND}`."
    )


__all__ = [
    "MIN_MINERU_VERSION",
    "MINERU_INSTALL_COMMAND",
    "MINERU_IMAGE_FORMATS",
    "MINERU_OFFICE_FORMATS",
    "MINERU_PDF_FORMATS",
    "MINERU_SUPPORTED_FORMATS",
    "MINERU_VERSION_RANGE",
    "mineru_version_is_current",
    "unsupported_mineru_version_message",
]
